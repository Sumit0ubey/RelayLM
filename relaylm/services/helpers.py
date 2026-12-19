import hashlib
import json
import re
import uuid
from typing import Any, Dict, List, Optional, Set

from relaylm.schemas.knowledge import KnowledgeBucket


def payload_checksum(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()

async def knowledge_cache_put(store: Any, *, bucket: KnowledgeBucket, key: str, payload: Any, ttl_sec: int) -> dict[str, Any]:
    digest = payload_checksum(payload)
    existing = await store.get_meta(bucket=bucket, key=key)
    if existing and existing.get("checksum_sha256") == digest and not existing.get("expired"):
        return {"status": "unchanged", "checksum_sha256": digest, "key": key}
    return await store.put_knowledge(
        bucket=bucket,
        key=key,
        value=payload,
        checksum_sha256=digest,
        ttl_sec=ttl_sec,
    )

def _normalize_tool_calls(raw_tool_calls: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    if not raw_tool_calls:
        return []
    normalized: List[Dict[str, Any]] = []
    for _, tc in enumerate(raw_tool_calls):
        fn = tc.get("function") or {}
        args = fn.get("arguments", "{}")
        if not isinstance(args, str):
            args = json.dumps(args, default=str)
        normalized.append({
            "id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
            "type": tc.get("type") or "function",
            "function": {
                "name": fn.get("name", ""),
                "arguments": args,
            },
        })
    return normalized

def _extract_inline_tool_call(content: str, valid_tool_names: Set[str]) -> Optional[Dict[str, Any]]:
    text = (content or "").strip()
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE).strip()
    if not (cleaned.startswith("{") and cleaned.endswith("}")):
        return None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    fn_name = parsed.get("name")
    if fn_name not in valid_tool_names:
        return None
    raw_args = parsed.get("parameters", parsed.get("arguments", {}))
    if not isinstance(raw_args, str):
        raw_args = json.dumps(raw_args)
    return {
        "id": f"call_{uuid.uuid4().hex[:12]}",
        "type": "function",
        "function": {
            "name": fn_name,
            "arguments": raw_args,
        },
    }

