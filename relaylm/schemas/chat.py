from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class OpenAIChatRequest(BaseModel):
    model: Optional[str] = "auto-router"
    messages: List[Dict[str, Any]]
    stream: bool = False
    temperature: float = 0.2
    max_tokens: Optional[int] = None
    session_id: Optional[str] = None
    tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[Any] = None


class AgentChatRequest(BaseModel):
    session_id: str = Field(default="default-session", min_length=1)
    model: Optional[str] = "auto-router"
    messages: List[Dict[str, Any]]
    temperature: float = 0.2


class AgentChatResponse(BaseModel):
    session_id: str
    model_used: str
    escalated_to_cloud: bool
    reply: str


class KnowledgeUpsertRequest(BaseModel):
    key: str = Field(..., min_length=1)
    value: Any
    source: str = "manual"
    ttl_sec: Optional[int] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
