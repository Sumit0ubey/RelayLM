import json
import time
import uuid
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from relaylm.schemas.chat import OpenAIChatRequest
from relaylm.services.llm_router import llm_router

router = APIRouter(prefix="/v1", tags=["openai-compat"])


@router.get("/models")
async def openai_models():
    models = await llm_router.list_models()
    now = int(time.time())
    return {
        "object": "list",
        "data": [{
                "id": m["id"], 
                "object": "model", 
                "created": now, 
                "owned_by": m["owned_by"]
            } for m in models
        ],
    }


@router.post("/chat/completions")
async def openai_chat_completions(req: OpenAIChatRequest):
    session_id = req.session_id or "continue-vscode"
    try:
        content, model_label, _ = await llm_router.run_chat(session_id=session_id, messages=req.messages, requested_model=req.model, temperature=req.temperature)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    created = int(time.time())

    if not req.stream:
        return {
            "id": cid,
            "object": "chat.completion",
            "created": created,
            "model": model_label,
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
        }

    async def sse():
        for i in range(0, len(content), 64):
            chunk = {
                "id": cid,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_label,
                "choices": [{
                    "index": 0, 
                    "delta": {
                        "content": content[i : i + 64]
                    }, 
                    "finish_reason": None
                }],
            }
            yield f"data: {json.dumps(chunk)}\n\n"
        done = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model_label,
            "choices": [{
                "index": 0, 
                "delta": {}, 
                "finish_reason": "stop"
            }],
        }
        yield f"data: {json.dumps(done)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream")
