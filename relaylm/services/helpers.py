import hashlib
import json
from typing import Any, Dict, List, Optional
import uuid

from relaylm.schemas.knowledge import KnowledgeBucket

def payload_checksum(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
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
    for idx, tc in enumerate(raw_tool_calls):
        fn = tc.get("function") or {}
        args = fn.get("arguments", "{}")
        if not isinstance(args, str):
            args = json.dumps(args)
        normalized.append({
            "id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
            "type": tc.get("type") or "function",
            "function": {
                "name": fn.get("name", ""),
                "arguments": args,
            },
        })
    return normalized


