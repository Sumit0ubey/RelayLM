from typing import Optional
from fastapi import APIRouter, HTTPException

from relaylm.schemas.chat import KnowledgeUpsertRequest
from relaylm.services.async_queue import persistence_queue
from relaylm.services.memory_store import memory_store

router = APIRouter(prefix="/api/v1", tags=["relaylm-memory"])


@router.get("/sessions/{session_id}")
async def get_session(session_id: str):
    session = await memory_store.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.get("/knowledge/{data_type}")
async def get_knowledge(data_type: str, key: Optional[str] = None):
    items = await memory_store.get_valid_knowledge(data_type=data_type, key=key)
    return {"data_type": data_type, "items": items}


@router.post("/knowledge/{data_type}")
async def upsert_knowledge(data_type: str, req: KnowledgeUpsertRequest):
    persistence_queue.enqueue_knowledge(
        data_type=data_type,
        key=req.key,
        value=req.value,
        source=req.source,
        ttl_sec=req.ttl_sec,
        metadata=req.metadata,
    )
    return {"queued": True, "data_type": data_type, "key": req.key}


@router.get("/registry")
async def registry():
    return memory_store.registry_snapshot()
