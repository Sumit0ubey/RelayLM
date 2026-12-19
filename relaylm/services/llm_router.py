import json
from typing import Any, Dict, List, Optional, Tuple
import httpx
from openai import AsyncOpenAI

from relaylm.config import settings
from relaylm.schemas.memory import ChatTurnRecord
from relaylm.services.async_queue import persistence_queue
from relaylm.services.tools import TOOL_DEFINITIONS, execute_tool


class LLMRouter:
    def __init__(self) -> None:
        self.local_client = AsyncOpenAI(
            base_url=f"{settings.ollama_base_url.rstrip('/')}/v1",
            api_key="ollama",
            timeout=settings.ollama_timeout_sec,
        )
        self.cloud_client = (
            AsyncOpenAI(
                base_url=settings.cloud_base_url,
                api_key=settings.cloud_api_key,
                timeout=90.0,
            )
            if settings.cloud_enabled and settings.cloud_api_key else None
        )

    async def list_models(self) -> List[Dict[str, Any]]:
        models: List[Dict[str, Any]] = [{
            "id": "auto-router", 
            "provider": "relaylm", 
            "owned_by": "relaylm"
        }]
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
                resp.raise_for_status()
                for m in resp.json().get("models", []):
                    models.append({
                        "id": m["name"], 
                        "provider": "ollama", 
                        "owned_by": "local"
                    })
        except Exception:
            pass

        if self.cloud_client:
            models.append({
                "id": settings.cloud_model, 
                "provider": "cloud-fallback", 
                "owned_by": "cloud"
            })
        return models

    async def run_chat(self, session_id: str, messages: List[Dict[str, Any]], requested_model: Optional[str] = None, temperature: float = 0.2) -> Tuple[str, str, bool]:
        working_messages = list(messages)
        tool_calls_log: List[Dict[str, Any]] = []
        tool_outputs_log: List[Dict[str, Any]] = []
        escalated = False

        target_model = settings.ollama_default_model if not requested_model or requested_model == "auto-router" else requested_model
        use_cloud_directly = bool(self.cloud_client and requested_model == settings.cloud_model)

        if not use_cloud_directly:
            for _ in range(settings.max_tool_rounds):
                try:
                    resp = await self.local_client.chat.completions.create(model=target_model, messages=working_messages, tools=TOOL_DEFINITIONS, tool_choice="auto", temperature=temperature)
                    msg = resp.choices[0].message
                    if not msg.tool_calls:
                        content = msg.content or ""
                        persistence_queue.enqueue_chat_turn(
                            session_id,
                            ChatTurnRecord(
                                model_used=target_model,
                                request_messages=messages,
                                tool_calls=tool_calls_log,
                                tool_outputs=tool_outputs_log,
                                response_content=content,
                                escalated_to_cloud=False,
                            ),
                        )
                        return content, f"ollama:{target_model}", False

                    serialized_calls = [{
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        } for tc in msg.tool_calls
                    ]
                    working_messages.append({
                        "role": "assistant",
                        "content": msg.content or "",
                        "tool_calls": serialized_calls,
                    })

                    for tc in msg.tool_calls:
                        args = json.loads(tc.function.arguments or "{}")
                        tool_calls_log.append({
                            "name": tc.function.name, 
                            "arguments": args
                        })

                        if tc.function.name == "escalate_to_cloud":
                            escalated = True
                            break

                        out = await execute_tool(tc.function.name, args)
                        tool_outputs_log.append({
                            "tool_call_id": tc.id, 
                            "output": out
                        })
                        working_messages.append({
                            "role": "tool", 
                            "tool_call_id": tc.id, 
                            "content": out
                        })

                    if escalated:
                        break
                except Exception:
                    escalated = True
                    break

        if use_cloud_directly or escalated:
            if not self.cloud_client:
                raise RuntimeError("Cloud escalation required, but CLOUD_API_KEY is not set.")
            cloud_resp = await self.cloud_client.chat.completions.create(model=settings.cloud_model, messages=working_messages, temperature=temperature)
            content = cloud_resp.choices[0].message.content or ""
            persistence_queue.enqueue_chat_turn(
                session_id,
                ChatTurnRecord(
                    model_used=settings.cloud_model,
                    request_messages=messages,
                    tool_calls=tool_calls_log,
                    tool_outputs=tool_outputs_log,
                    response_content=content,
                    escalated_to_cloud=True,
                ),
            )
            return content, f"cloud:{settings.cloud_model}", True

        return "", f"ollama:{target_model}", False


llm_router = LLMRouter()
