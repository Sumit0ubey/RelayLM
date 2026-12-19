from typing import Optional
from fastapi import APIRouter, HTTPException

from relaylm.config import settings
from relaylm.schemas.chat import KnowledgeUpsertRequest
from relaylm.services.async_queue import persistence_queue
from relaylm.services.memory_store import memory_store

router = APIRouter(prefix="/api/v1", tags=["relaylm-memory"])

ALLOWED_BUCKETS = {"general_data", "docs_cache", "routing_rules", "session_notes"}


def _validate_bucket(data_type: str) -> str:
    bucket = data_type.strip()
    if bucket not in ALLOWED_BUCKETS: raise HTTPException(status_code=400, detail=f"Unsupported knowledge bucket '{data_type}'. Allowed: {sorted(ALLOWED_BUCKETS)}")
    return bucket


@router.get("/sessions/{session_id}")
async def get_session(session_id: str):
    session = await memory_store.get_session(session_id)
    if not session: raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.get("/knowledge/{data_type}")
async def get_knowledge(data_type: str, key: Optional[str] = None):
    bucket = _validate_bucket(data_type)
    items = await memory_store.get_valid_knowledge(data_type=bucket, key=key)
    return {"data_type": bucket, "items": items}


@router.post("/knowledge/{data_type}")
async def upsert_knowledge(data_type: str, req: KnowledgeUpsertRequest):
    bucket = _validate_bucket(data_type)
    ttl_sec = req.ttl_sec if req.ttl_sec is not None else settings.bucket_ttl_sec(bucket)
    queued = persistence_queue.enqueue_knowledge(data_type=bucket, key=req.key, value=req.value, source=req.source, ttl_sec=ttl_sec, metadata=req.metadata)
    return {
        "queued": queued,
        "data_type": bucket,
        "key": req.key,
        "ttl_sec": ttl_sec,
    }


@router.get("/registry")
async def registry():
    return memory_store.registry_snapshot()


@router.post("/registry/sync")
async def sync_registry_to_azure():
    summary = await memory_store.sync_pending_to_azure()
    snapshot = memory_store.registry_snapshot()
    return {
        "azure_ready": snapshot.get("azure_ready", False),
        "sync": summary,
    }
