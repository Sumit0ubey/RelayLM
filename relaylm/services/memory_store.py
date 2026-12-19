import asyncio
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import aiofiles
from azure.storage.blob.aio import BlobServiceClient

from relaylm.config import settings
from relaylm.schemas.memory import ChatTurnRecord, RegistryEntry, SessionHistoryFile, StorageBackend, TypedKnowledgeFile, TypedKnowledgeItem


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class MemoryStore:
    """Two-layer persistence: Azure Blob Container (primary) -> Local storage_data (fallback)."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._manifest: Dict[str, Dict[str, Any]] = {}
        self._azure_client: Optional[BlobServiceClient] = None
        self._azure_ready = False

    async def initialize(self) -> None:
        settings.chats_dir.mkdir(parents=True, exist_ok=True)
        settings.general_data_dir.mkdir(parents=True, exist_ok=True)
        settings.registry_dir.mkdir(parents=True, exist_ok=True)

        if settings.manifest_path.exists():
            async with aiofiles.open(settings.manifest_path, "r", encoding="utf-8") as f:
                raw = await f.read()
                self._manifest = json.loads(raw or "{}")

        if settings.azure_storage_enabled and settings.azure_storage_connection_string:
            try:
                self._azure_client = BlobServiceClient.from_connection_string(settings.azure_storage_connection_string)
                container = self._azure_client.get_container_client(settings.azure_storage_container)
                if not await container.exists():
                    await container.create_container()
                self._azure_ready = True
            except Exception:
                self._azure_ready = False

    async def close(self) -> None:
        if self._azure_client:
            await self._azure_client.close()

    def _local_path(self, category: str, key: str) -> Path:
        safe = key.replace("/", "_").replace("..", "_")
        folder = settings.chats_dir if category == "chat" else settings.general_data_dir
        return folder / f"{safe}.json"

    def _blob_name(self, category: str, key: str) -> str:
        safe = key.replace("..", "_")
        folder = "chats" if category == "chat" else "general_data"
        return f"{settings.azure_blob_prefix.strip('/')}/{folder}/{safe}.json"

    async def _save_manifest(self) -> None:
        tmp = settings.manifest_path.with_suffix(".json.tmp")
        payload = json.dumps(self._manifest, indent=2)
        async with aiofiles.open(tmp, "w", encoding="utf-8") as f:
            await f.write(payload)
        tmp.replace(settings.manifest_path)

    async def _write_local(self, path: Path, raw: str) -> None:
        tmp = path.with_suffix(".json.tmp")
        async with aiofiles.open(tmp, "w", encoding="utf-8") as f:
            await f.write(raw)
        tmp.replace(path)

    async def _write_layer(self, category: str, logical_key: str, raw: str) -> tuple[StorageBackend, str]:
        local_path = self._local_path(category, logical_key)
        blob_name = self._blob_name(category, logical_key)

        if self._azure_ready and self._azure_client:
            try:
                blob = self._azure_client.get_blob_client(container=settings.azure_storage_container, blob=blob_name)
                await blob.upload_blob(raw.encode("utf-8"), overwrite=True)
                return "azure", f"az://{settings.azure_storage_container}/{blob_name}"
            except Exception:
                self._azure_ready = False

        await self._write_local(local_path, raw)
        return "local", str(local_path)

    async def _read_raw(self, category: str, logical_key: str) -> Optional[str]:
        entry = self._manifest.get(f"{category}:{logical_key}")
        local_path = self._local_path(category, logical_key)

        if entry and entry.get("backend") == "azure" and self._azure_client:
            try:
                blob_name = entry["location"].split(f"{settings.azure_storage_container}/", 1)[-1]
                blob = self._azure_client.get_blob_client(container=settings.azure_storage_container, blob=blob_name)
                stream = await blob.download_blob()
                return (await stream.readall()).decode("utf-8")
            except Exception:
                pass

        if local_path.exists():
            async with aiofiles.open(local_path, "r", encoding="utf-8") as f:
                return await f.read()
        return None

    async def append_chat_turn(self, session_id: str, turn: ChatTurnRecord) -> None:
        raw_existing = await self._read_raw("chat", session_id)
        now = _utc_now_iso()
        if raw_existing:
            session = SessionHistoryFile.model_validate_json(raw_existing)
            session.turns.append(turn)
            session.updated_at = now
        else:
            session = SessionHistoryFile(
                session_id=session_id,
                created_at=now,
                updated_at=now,
                turns=[turn],
            )
        raw = session.model_dump_json(indent=2)
        async with self._lock:
            backend, location = await self._write_layer("chat", session_id, raw)
            self._manifest[f"chat:{session_id}"] = RegistryEntry(
                logical_key=session_id,
                category="chat",
                backend=backend,
                location=location,
                updated_at=now,
                checksum_sha256=_sha256_text(raw),
            ).model_dump()
            await self._save_manifest()

    async def get_session(self, session_id: str) -> Optional[SessionHistoryFile]:
        raw = await self._read_raw("chat", session_id)
        return SessionHistoryFile.model_validate_json(raw) if raw else None

    async def upsert_typed_knowledge(self, data_type: str, key: str, value: Any, source: str, ttl_sec: Optional[int] = None, metadata: Optional[Dict[str, Any]] = None) -> None:
        now_dt = datetime.now(timezone.utc)
        ttl = ttl_sec if ttl_sec is not None else settings.default_knowledge_ttl_sec
        expires_dt = now_dt + timedelta(seconds=ttl)

        raw_existing = await self._read_raw("general_data", data_type)
        if raw_existing:
            doc = TypedKnowledgeFile.model_validate_json(raw_existing)
        else:
            doc = TypedKnowledgeFile(data_type=data_type, updated_at=now_dt.isoformat())

        doc.items[key] = TypedKnowledgeItem(
            key=key,
            value=value,
            source=source,
            fetched_at=now_dt.isoformat(),
            expires_at=expires_dt.isoformat(),
            metadata=metadata or {},
        )
        doc.updated_at = now_dt.isoformat()
        raw = doc.model_dump_json(indent=2)

        async with self._lock:
            backend, location = await self._write_layer("general_data", data_type, raw)
            self._manifest[f"general_data:{data_type}"] = RegistryEntry(
                logical_key=data_type,
                category="general_data",
                backend=backend,
                location=location,
                updated_at=doc.updated_at,
                checksum_sha256=_sha256_text(raw),
            ).model_dump()
            await self._save_manifest()

    async def get_valid_knowledge(self, data_type: str, key: Optional[str] = None) -> Dict[str, Any]:
        raw = await self._read_raw("general_data", data_type)
        if not raw: return {}
        doc = TypedKnowledgeFile.model_validate_json(raw)
        now_dt = datetime.now(timezone.utc)
        valid: Dict[str, Any] = {}
        for k, item in doc.items.items():
            if key and k != key:
                continue
            if datetime.fromisoformat(item.expires_at) > now_dt:
                valid[k] = item.model_dump()
        return valid

    def registry_snapshot(self) -> Dict[str, Any]:
        return {
            "azure_configured": settings.azure_storage_enabled,
            "azure_ready": self._azure_ready,
            "storage_root": str(settings.storage_root.resolve()),
            "entries": self._manifest,
        }


memory_store = MemoryStore()
