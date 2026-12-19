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
                    "data_type": {"type": "string", "default": "docs_search"},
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
]


def _search_with_key_failover(query: str, max_results: int = 5) -> Dict[str, Any]:
    global _current_tavily_idx

    keys = settings.tavily_api_keys
    if not keys: raise RuntimeError("TAVILY_API_KEY is not configured.")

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


async def execute_tool(name: str, args: Dict[str, Any]) -> str:
    if name != "web_search": return json.dumps({"error": f"Unknown tool: {name}"})

    query = (args.get("query") or "").strip()
    data_type = args.get("data_type") or "docs_search"
    ttl_sec = int(args.get("ttl_sec") or settings.default_knowledge_ttl_sec)
    key = hashlib.sha256(query.lower().encode("utf-8")).hexdigest()[:16]

    cached = await memory_store.get_valid_knowledge(data_type=data_type, key=key)
    if key in cached: return json.dumps({"cache_hit": True, "data_type": data_type, "data": cached[key]["value"]})

    if not settings.tavily_api_keys: return json.dumps({"cache_hit": False, "error": "TAVILY_API_KEY not configured"})

    try: resp = _search_with_key_failover(query=query, max_results=5)
    except Exception as exc: return json.dumps({"cache_hit": False, "error": str(exc)})

    summary = [{
            "title": r.get("title"),
            "url": r.get("url"),
            "content": (r.get("content") or "")[:600],
        } for r in resp.get("results", [])
    ]

    persistence_queue.enqueue_knowledge(
        data_type=data_type,
        key=key,
        value={"query": query, "results": summary},
        source="tavily",
        ttl_sec=ttl_sec,
    )
    return json.dumps({"cache_hit": False, "data_type": data_type, "results": summary})
