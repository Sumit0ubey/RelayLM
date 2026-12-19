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
        self.cloud_client = AsyncOpenAI(
            base_url=settings.cloud_base_url, 
            api_key=settings.cloud_api_key, timeout=90.0
        ) if settings.cloud_enabled and settings.cloud_api_key else None

    async def list_models(self) -> List[Dict[str, Any]]:
        models: List[Dict[str, Any]] = [{
            "id": "auto-router",
            "provider": "relaylm",
            "owned_by": "relaylm",
        }]
        try:
            async with httpx.AsyncClient(timeout=min(5.0, settings.ollama_timeout_sec)) as client:
                resp = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
                resp.raise_for_status()
                for m in resp.json().get("models", []):
                    models.append({
                        "id": m["name"],
                        "provider": "ollama",
                        "owned_by": "local",
                    })
        except Exception:
            pass

        if self.cloud_client:
            models.append({
                "id": settings.cloud_model,
                "provider": "cloud-fallback",
                "owned_by": "cloud",
            })
        return models

    @staticmethod
    def _merge_tools(client_tools: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        merged: Dict[str, Dict[str, Any]] = {}
        for tool in TOOL_DEFINITIONS:
            name = (tool.get("function") or {}).get("name")
            if name:
                merged[name] = tool
        for tool in client_tools or []:
            name = (tool.get("function") or {}).get("name")
            if name and name not in merged:
                merged[name] = tool
        return list(merged.values())

    async def run_chat(self, session_id: str, messages: List[Dict[str, Any]], requested_model: Optional[str] = None, temperature: float = 0.2, tools: Optional[List[Dict[str, Any]]] = None, tool_choice: Optional[Any] = None) -> Tuple[str, str, Dict[str, Any]]:
        working_messages = list(messages)
        tool_calls_log: List[Dict[str, Any]] = []
        tool_outputs_log: List[Dict[str, Any]] = []
        escalated = False
        local_error: Optional[str] = None

        target_model = settings.ollama_default_model if not requested_model or requested_model == "auto-router" else requested_model
        use_cloud_directly = bool(self.cloud_client and requested_model == settings.cloud_model)
        effective_tools = self._merge_tools(tools)
        effective_choice = tool_choice if tool_choice is not None else "auto"

        if not use_cloud_directly:
            for _ in range(settings.max_tool_rounds):
                try:
                    resp = await self.local_client.chat.completions.create(
                        model=target_model,
                        messages=working_messages,
                        tools=effective_tools,
                        tool_choice=effective_choice,
                        temperature=temperature,
                    )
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
                        return content, f"ollama:{target_model}", {"escalated": False, "tool_calls": []}

                    serialized_calls: List[Dict[str, Any]] = []
                    client_passthrough_calls: List[Dict[str, Any]] = []
                    server_tool_calls = 0

                    for tc in msg.tool_calls:
                        fn_name = tc.function.name
                        raw_args = tc.function.arguments or "{}"
                        call_entry = {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": fn_name,
                                "arguments": raw_args,
                            },
                        }
                        serialized_calls.append(call_entry)

                        try:
                            args = json.loads(raw_args)
                        except json.JSONDecodeError:
                            args = {}

                        tool_calls_log.append({"name": fn_name, "arguments": args})

                        if fn_name == "escalate_to_cloud":
                            escalated = True
                            break

                        if fn_name in {"web_search", "get_knowledge", "list_registry"}:
                            server_tool_calls += 1
                            out = await execute_tool(fn_name, args)
                            tool_outputs_log.append({"tool_call_id": tc.id, "output": out})
                            working_messages.append({
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": out,
                            })
                        else:
                            client_passthrough_calls.append(call_entry)

                    if escalated: break

                    if client_passthrough_calls and server_tool_calls == 0:
                        return (
                            msg.content or "",
                            f"ollama:{target_model}",
                            {"escalated": False, "tool_calls": client_passthrough_calls},
                        )

                    working_messages.append({
                        "role": "assistant",
                        "content": msg.content or "",
                        "tool_calls": serialized_calls,
                    })
                except Exception as exc:
                    local_error = str(exc)
                    escalated = self.cloud_client is not None
                    break

        if use_cloud_directly or escalated:
            if not self.cloud_client:
                fallback = f"Local model ({target_model}) is unavailable offline: {local_error}" if local_error else "Local model unavailable offline and cloud fallback is disabled."
                return fallback, f"ollama:{target_model}", {"escalated": False, "tool_calls": []}

            cloud_kwargs: Dict[str, Any] = {
                "model": settings.cloud_model,
                "messages": working_messages,
                "temperature": temperature,
            }
            if tools:
                cloud_kwargs["tools"] = tools
                if tool_choice is not None:
                    cloud_kwargs["tool_choice"] = tool_choice

            cloud_resp = await self.cloud_client.chat.completions.create(**cloud_kwargs)
            cloud_msg = cloud_resp.choices[0].message
            content = cloud_msg.content or ""
            cloud_tool_calls = [{
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                } for tc in (cloud_msg.tool_calls or [])
            ]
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
            return content, f"cloud:{settings.cloud_model}", {
                "escalated": True,
                "tool_calls": cloud_tool_calls,
            }

        fallback = f"Local model ({target_model}) hit an error: {local_error}" if local_error else "No response generated within tool-call budget."
        return fallback, f"ollama:{target_model}", {"escalated": False, "tool_calls": []}


llm_router = LLMRouter()
