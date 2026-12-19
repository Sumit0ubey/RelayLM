from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    relaylm_host: str = "127.0.0.1"
    relaylm_port: int = 8000
    relaylm_api_key: str = ""

    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_default_model: str = "qwen3.5:latest"
    ollama_timeout_sec: float = 30.0

    cloud_enabled: bool = True
    cloud_base_url: str = "https://api.openai.com/v1"
    cloud_api_key: str = ""
    cloud_model: str = "gpt-4o-mini"

    tavily_api_key: str = ""
    max_tool_rounds: int = 3

    storage_root: Path = Path("./storage_data")
    default_knowledge_ttl_sec: int = 86400

    ttl_general_data_sec: int = 3600
    ttl_docs_cache_sec: int = 86400
    ttl_routing_rules_sec: int = 86400
    ttl_session_notes_sec: int = 14400

    azure_storage_enabled: bool = False
    azure_storage_connection_string: str = ""
    azure_storage_container: str = "relaylm-memory"
    azure_blob_prefix: str = "relaylm/"

    azure_io_timeout_sec: float = 3.0
    azure_retry_cooldown_sec: float = 30.0
    azure_sync_interval_sec: float = 60.0

    @property
    def tavily_api_keys(self) -> list[str]:
        seen: set[str] = set()
        keys: list[str] = []
        for raw in self.tavily_api_key.split(","):
            key = raw.strip()
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
        return keys

    @property
    def chats_dir(self) -> Path:
        return self.storage_root / "chats"

    @property
    def general_data_dir(self) -> Path:
        return self.storage_root / "general_data"

    @property
    def registry_dir(self) -> Path:
        return self.storage_root / "registry"

    @property
    def manifest_path(self) -> Path:
        return self.registry_dir / "manifest.json"

    def bucket_ttl_sec(self, bucket: str) -> int:
        mapping = {
            "general_data": self.ttl_general_data_sec,
            "docs_cache": self.ttl_docs_cache_sec,
            "routing_rules": self.ttl_routing_rules_sec,
            "session_notes": self.ttl_session_notes_sec,
        }
        return mapping.get(bucket, self.default_knowledge_ttl_sec)


settings = Settings()
