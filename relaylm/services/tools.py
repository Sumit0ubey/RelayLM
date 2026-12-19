import asyncio
import hashlib
import json
import logging
from typing import Any, Dict, List

from tavily import TavilyClient

from relaylm.config import settings
from relaylm.services.async_queue import persistence_queue
from relaylm.services.memory_store import memory_store

logger = logging.getLogger("relaylm.tools")

_current_tavily_idx = 0
ALLOWED_BUCKETS = {"general_data", "docs_cache", "routing_rules", "session_notes"}

TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search current documentation/releases. Checks valid typed JSON cache before calling Tavily.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "data_type": {"type": "string", "default": "general_data"},
                    "ttl_sec": {"type": "integer", "default": 86400},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "escalate_to_cloud",
            "description": "Escalate to cloud LLM when multi-file reasoning or reliability exceeds local model limits.",
            "parameters": {
                "type": "object",
                "properties": {"reason": {"type": "string"}},
                "required": ["reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_knowledge",
            "description": "Read a TTL-backed knowledge entry from RelayLM before calling Tavily or escalating to cloud models.",
            "parameters": {
                "type": "object",
                "properties": {
                    "bucket": {
                        "type": "string",
                        "enum": ["general_data", "docs_cache", "routing_rules", "session_notes"],
                    },
                    "key": {"type": "string"},
                    "include_expired": {"type": "boolean", "default": False},
                },
                "required": ["bucket", "key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_registry",
            "description": "Inspect RelayLM manifest entries, checksums, and active storage backends.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prefix": {"type": "string"},
                    "backend": {"type": "string", "enum": ["azure", "local", "all"], "default": "all"},
                    "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 200},
                },
            },
        },
    },
]


def _canonical_digest(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()

def _search_with_key_failover_sync(query: str, max_results: int = 5) -> Dict[str, Any]:
    global _current_tavily_idx

    keys = settings.tavily_api_keys
    if not keys:
        raise RuntimeError("TAVILY_API_KEY is not configured.")

    total = len(keys)
    start_idx = _current_tavily_idx % total
    errors: List[str] = []

    for offset in range(total):
        idx = (start_idx + offset) % total
        api_key = keys[idx]
        try:
            client = TavilyClient(api_key=api_key)
            resp = client.search(query=query, max_results=max_results)
            _current_tavily_idx = idx
            return resp
        except Exception as exc:
            key_hint = f"...{api_key[-4:]}" if len(api_key) >= 4 else "short"
            logger.warning("Tavily key #%d (%s) failed: %s — trying next key", idx + 1, key_hint, exc)
            errors.append(f"key#{idx + 1}({key_hint}): {exc}")

    raise RuntimeError(f"All {total} Tavily API key(s) failed: {' | '.join(errors)}")

async def _handle_get_knowledge(args: Dict[str, Any]) -> Dict[str, Any]:
    bucket = (args.get("bucket") or "general_data").strip()
    key = (args.get("key") or "").strip()
    include_expired = bool(args.get("include_expired", False))

    if bucket not in ALLOWED_BUCKETS:
        return {"error": f"Bucket '{bucket}' is not allowlisted."}
    if not key:
        return {"error": "Missing required 'key'."}

    if hasattr(memory_store, "get_knowledge_entry"):
        return await memory_store.get_knowledge_entry(bucket=bucket, key=key, include_expired=include_expired)

    valid = await memory_store.get_valid_knowledge(data_type=bucket, key=key)
    if key in valid:
        return {"bucket": bucket, "key": key, "found": True, "expired": False, "item": valid[key]}
    return {"bucket": bucket, "key": key, "found": False, "expired": False}

def _handle_list_registry(args: Dict[str, Any]) -> Dict[str, Any]:
    prefix = args.get("prefix")
    backend = args.get("backend", "all")
    limit = max(1, min(int(args.get("limit", 50)), 200))

    snapshot = memory_store.registry_snapshot()
    if hasattr(memory_store, "list_registry_entries"):
        items = memory_store.list_registry_entries(prefix=prefix, backend=backend, limit=limit)
    else:
        entries = snapshot.get("entries", {})
        items = []
        for manifest_key, entry in entries.items():
            if prefix and not manifest_key.startswith(prefix) and not entry.get("logical_key", "").startswith(prefix):
                continue
            if backend != "all" and entry.get("backend") != backend:
                continue
            items.append({
                "key": manifest_key,
                "backend": entry.get("backend", "local"),
                "checksum_sha256": entry.get("checksum_sha256", ""),
                "updated_at": entry.get("updated_at", ""),
                "synced_to_azure": bool(entry.get("synced_to_azure", False)),
            })
            if len(items) >= limit:
                break

    return {"azure_ready": bool(snapshot.get("azure_ready", False)), "items": items}

async def execute_tool(name: str, args: Dict[str, Any]) -> str:
    if name == "get_knowledge":
        return json.dumps(await _handle_get_knowledge(args))

    if name == "list_registry":
        return json.dumps(_handle_list_registry(args))

    if name == "escalate_to_cloud":
        reason = (args.get("reason") or "Local model escalation requested.").strip()
        cloud_enabled = bool(getattr(settings, "cloud_enabled", False))
        return json.dumps({
            "escalated": False,
            "cloud_enabled": cloud_enabled,
            "reason": reason,
            "message": "Cloud escalation is disabled or handled at the router layer; continue with local context.",
        })

    if name != "web_search":
        return json.dumps({"error": f"Unknown tool: {name}"})

    query = (args.get("query") or "").strip()
    if not query:
        return json.dumps({"cache_hit": False, "error": "Missing required 'query'."})

    requested_bucket = (args.get("data_type") or "general_data").strip()
    bucket = requested_bucket if requested_bucket in ALLOWED_BUCKETS else "general_data"
    ttl_sec = int(args.get("ttl_sec") or settings.default_knowledge_ttl_sec)
    key = f"docs_search:{hashlib.sha256(query.lower().encode('utf-8')).hexdigest()[:16]}"

    if hasattr(memory_store, "get_knowledge_entry"):
        entry = await memory_store.get_knowledge_entry(bucket=bucket, key=key, include_expired=False)
        if entry.get("found"):
            return json.dumps({
                "cache_hit": True,
                "bucket": bucket,
                "key": key,
                "checksum_sha256": entry.get("checksum_sha256"),
                "data": entry.get("value"),
            })
    else:
        cached = await memory_store.get_valid_knowledge(data_type=bucket, key=key)
        if key in cached:
            return json.dumps({"cache_hit": True, "bucket": bucket, "key": key, "data": cached[key]["value"]})

    if not settings.tavily_api_keys:
        return json.dumps({"cache_hit": False, "error": "TAVILY_API_KEY not configured"})

    try:
        resp = await asyncio.to_thread(_search_with_key_failover_sync, query=query, max_results=5)
    except Exception as exc:
        return json.dumps({"cache_hit": False, "error": str(exc)})

    summary = [{
            "title": r.get("title"),
            "url": r.get("url"),
            "content": (r.get("content") or "")[:600],
        } for r in resp.get("results", [])
    ]

    payload = {"query": query, "results": summary}
    digest = _canonical_digest(payload)

    if summary:
        persistence_queue.enqueue_knowledge(data_type=bucket, key=key, value=payload, source="tavily", ttl_sec=ttl_sec)

    return json.dumps({
        "cache_hit": False,
        "bucket": bucket,
        "key": key,
        "checksum_sha256": digest,
        "results": summary,
    })
