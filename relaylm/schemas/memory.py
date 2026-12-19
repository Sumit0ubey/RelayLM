from datetime import datetime, timezone
from typing import Any, Dict, List, Literal
from pydantic import BaseModel, Field

StorageBackend = Literal["azure", "local"]


class RegistryEntry(BaseModel):
    logical_key: str
    category: Literal["chat", "general_data"]
    backend: StorageBackend
    location: str
    updated_at: str
    checksum_sha256: str


class ChatTurnRecord(BaseModel):
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    model_used: str
    request_messages: List[Dict[str, Any]]
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    tool_outputs: List[Dict[str, Any]] = Field(default_factory=list)
    response_content: str
    escalated_to_cloud: bool = False


class SessionHistoryFile(BaseModel):
    session_id: str
    created_at: str
    updated_at: str
    turns: List[ChatTurnRecord] = Field(default_factory=list)
    cached_facts: Dict[str, Any] = Field(default_factory=dict)


class TypedKnowledgeItem(BaseModel):
    key: str
    value: Any
    source: str
    fetched_at: str
    expires_at: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class TypedKnowledgeFile(BaseModel):
    data_type: str
    updated_at: str
    items: Dict[str, TypedKnowledgeItem] = Field(default_factory=dict)
