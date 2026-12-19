from datetime import datetime
from typing import Any, Literal
from pydantic import BaseModel, Field

KnowledgeBucket = Literal[
    "general_data",
    "docs_cache",
    "routing_rules",
    "session_notes",
]

class GetKnowledgeInput(BaseModel):
    bucket: KnowledgeBucket = Field(description="Allowlisted knowledge bucket")
    key: str = Field(min_length=1, max_length=256, description="Logical key inside the bucket")
    include_expired: bool = Field(default=False, description="Return stale entries with expired=true")

class KnowledgeEntry(BaseModel):
    bucket: KnowledgeBucket
    key: str
    value: dict[str, Any] | list[Any] | str | None = None
    found: bool
    expired: bool = False
    backend: Literal["azure", "local", "none"] = "none"
    checksum_sha256: str | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None

class ListRegistryInput(BaseModel):
    prefix: str | None = Field(default=None, description="Optional logical key prefix filter")
    backend: Literal["azure", "local", "all"] = Field(default="all")
    limit: int = Field(default=50, ge=1, le=200)

class RegistryRecord(BaseModel):
    key: str
    backend: Literal["azure", "local"]
    checksum_sha256: str
    updated_at: datetime
    ttl_sec: int | None = None
    synced_to_azure: bool = False

class ListRegistryOutput(BaseModel):
    azure_ready: bool
    items: list[RegistryRecord]
