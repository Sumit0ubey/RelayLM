import json
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from relaylm.schemas.chat import OpenAIChatRequest
from relaylm.services.llm_router import llm_router
from relaylm.services.helpers import _normalize_tool_calls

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
                "owned_by": m["owned_by"],
            } for m in models
        ],
    }


@router.post("/chat/completions")
async def openai_chat_completions(req: OpenAIChatRequest):
    session_id = req.session_id or "continue-vscode"
    tools = getattr(req, "tools", None)
    tool_choice = getattr(req, "tool_choice", None)

    try:
        result = await llm_router.run_chat(
            session_id=session_id,
            messages=req.messages,
            requested_model=req.model,
            temperature=req.temperature,
            tools=tools,
            tool_choice=tool_choice,
        )
    except TypeError:
        try:
            result = await llm_router.run_chat(
                session_id=session_id,
                messages=req.messages,
                requested_model=req.model,
                temperature=req.temperature,
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    tool_calls: List[Dict[str, Any]] = []
    if len(result) == 4:
        content, model_label, _, raw_tool_calls = result
        tool_calls = _normalize_tool_calls(raw_tool_calls)
    else:
        content, model_label, meta = result
        if isinstance(meta, dict):
            tool_calls = _normalize_tool_calls(meta.get("tool_calls"))

    content = content or ""
    cid = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    created = int(time.time())
    finish_reason = "tool_calls" if tool_calls else "stop"

    if not req.stream:
        message: Dict[str, Any] = {
            "role": "assistant",
            "content": content if (content or not tool_calls) else None,
        }
        if tool_calls:
            message["tool_calls"] = tool_calls

        return {
            "id": cid,
            "object": "chat.completion",
            "created": created,
            "model": model_label,
            "choices": [{
                "index": 0,
                "message": message,
                "finish_reason": finish_reason,
            }],
        }

    async def sse():
        if content:
            for i in range(0, len(content), 64):
                chunk = {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model_label,
                    "choices": [{
                        "index": 0,
                        "delta": {"role": "assistant", "content": content[i : i + 64]}
                        if i == 0
                        else {"content": content[i : i + 64]},
                        "finish_reason": None,
                    }],
                }
                yield f"data: {json.dumps(chunk)}\n\n"

        if tool_calls:
            for idx, tc in enumerate(tool_calls):
                tc_chunk = {
                    "id": cid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model_label,
                    "choices": [{
                        "index": 0,
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [{
                                "index": idx,
                                "id": tc["id"],
                                "type": "function",
                                "function": tc["function"],
                            }],
                        },
                        "finish_reason": None,
                    }],
                }
                yield f"data: {json.dumps(tc_chunk)}\n\n"

        done = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model_label,
            "choices": [{
                "index": 0,
                "delta": {},
                "finish_reason": finish_reason,
            }],
        }
        yield f"data: {json.dumps(done)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream")
