import json
from typing import Any, Dict

from fastapi import APIRouter, HTTPException

from relaylm.schemas.chat import AgentChatRequest, AgentChatResponse
from relaylm.services.llm_router import llm_router
from relaylm.services.tools import execute_tool

router = APIRouter(prefix="/api/v1", tags=["relaylm-agent"])


def _extract_escalated(meta: Any) -> bool:
    if isinstance(meta, dict): return bool(meta.get("escalated", False))
    return bool(meta)


@router.get("/models")
async def list_models():
    return {"models": await llm_router.list_models()}


@router.post("/chat", response_model=AgentChatResponse)
async def chat(req: AgentChatRequest):
    try:
        reply, model_used, meta = await llm_router.run_chat(
            session_id=req.session_id,
            messages=req.messages,
            requested_model=req.model,
            temperature=req.temperature,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return AgentChatResponse(
        session_id=req.session_id,
        model_used=model_used,
        escalated_to_cloud=_extract_escalated(meta),
        reply=reply,
    )


@router.post("/tools/search")
async def search_tool(query: str, data_type: str = "docs_search", ttl_sec: int = 86400):
    raw = await execute_tool("web_search",{
        "query": query, 
        "data_type": data_type, 
        "ttl_sec": ttl_sec
    })
    try: parsed: Dict[str, Any] = json.loads(raw)
    except Exception: parsed = {"raw": raw}
    return {"result": raw, "data": parsed}
