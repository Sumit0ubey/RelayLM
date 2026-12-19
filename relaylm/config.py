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

    azure_storage_enabled: bool = False
    azure_storage_connection_string: str = ""
    azure_storage_container: str = "relaylm-memory"
    azure_blob_prefix: str = "relaylm/"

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


settings = Settings()
