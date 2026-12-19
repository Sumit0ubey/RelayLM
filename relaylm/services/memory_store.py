import asyncio
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiofiles
from azure.storage.blob.aio import BlobServiceClient

from relaylm.config import settings
from relaylm.schemas.memory import ChatTurnRecord, RegistryEntry, SessionHistoryFile, StorageBackend, TypedKnowledgeFile, TypedKnowledgeItem

AZURE_IO_TIMEOUT_SEC = float(getattr(settings, "azure_io_timeout_sec", 3.0))
AZURE_RETRY_COOLDOWN_SEC = float(getattr(settings, "azure_retry_cooldown_sec", 30.0))


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value: return None
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError: return None


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_sha256(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class MemoryStore:
    """Two-layer persistence: Azure Blob Container (primary) -> Local storage_data (fallback)."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._manifest: Dict[str, Dict[str, Any]] = {}
        self._azure_client: Optional[BlobServiceClient] = None
        self._azure_ready = False
        self._azure_backoff_until: float = 0.0

    async def initialize(self) -> None:
        settings.chats_dir.mkdir(parents=True, exist_ok=True)
        settings.general_data_dir.mkdir(parents=True, exist_ok=True)
        settings.registry_dir.mkdir(parents=True, exist_ok=True)

        if settings.manifest_path.exists():
            async with aiofiles.open(settings.manifest_path, "r", encoding="utf-8") as f:
                raw = await f.read()
                self._manifest = json.loads(raw or "{}")

        await self._ensure_azure_ready(force=True)

    async def close(self) -> None:
        if self._azure_client:
            try: await asyncio.wait_for(self._azure_client.close(), timeout=AZURE_IO_TIMEOUT_SEC)
            except Exception: pass
            finally:
                self._azure_client = None
                self._azure_ready = False

    def _trip_azure_circuit(self) -> None:
        self._azure_ready = False
        loop = asyncio.get_running_loop()
        self._azure_backoff_until = loop.time() + AZURE_RETRY_COOLDOWN_SEC

    async def _ensure_azure_ready(self, force: bool = False) -> bool:
        if not (settings.azure_storage_enabled and settings.azure_storage_connection_string):
            self._azure_ready = False
            return False

        loop = asyncio.get_running_loop()
        if not force and not self._azure_ready and loop.time() < self._azure_backoff_until: return False

        if self._azure_ready and self._azure_client: return True

        try:
            if not self._azure_client:
                self._azure_client = BlobServiceClient.from_connection_string(settings.azure_storage_connection_string)
            container = self._azure_client.get_container_client(settings.azure_storage_container)
            exists = await asyncio.wait_for(container.exists(), timeout=AZURE_IO_TIMEOUT_SEC)
            if not exists:
                await asyncio.wait_for(container.create_container(), timeout=AZURE_IO_TIMEOUT_SEC)
            self._azure_ready = True
            self._azure_backoff_until = 0.0
            return True
        except Exception:
            self._trip_azure_circuit()
            return False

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

    async def _write_layer(self, category: str, logical_key: str, raw: str) -> Tuple[StorageBackend, str, bool]:
        local_path = self._local_path(category, logical_key)
        blob_name = self._blob_name(category, logical_key)

        if await self._ensure_azure_ready():
            try:
                assert self._azure_client is not None
                blob = self._azure_client.get_blob_client(container=settings.azure_storage_container, blob=blob_name)
                await asyncio.wait_for(blob.upload_blob(raw.encode("utf-8"), overwrite=True), timeout=AZURE_IO_TIMEOUT_SEC)
                await self._write_local(local_path, raw)
                return "azure", f"az://{settings.azure_storage_container}/{blob_name}", True
            except Exception:
                self._trip_azure_circuit()

        await self._write_local(local_path, raw)
        return "local", str(local_path), False

    async def _read_raw(self, category: str, logical_key: str) -> Optional[str]:
        manifest_key = f"{category}:{logical_key}"
        entry = self._manifest.get(manifest_key)
        local_path = self._local_path(category, logical_key)

        if local_path.exists() and entry and not entry.get("synced_to_azure", True):
            async with aiofiles.open(local_path, "r", encoding="utf-8") as f:
                return await f.read()

        if entry and entry.get("backend") == "azure" and await self._ensure_azure_ready():
            try:
                assert self._azure_client is not None
                location = entry.get("location", "")
                blob_name = location.split(f"{settings.azure_storage_container}/", 1)[-1] if f"{settings.azure_storage_container}/" in location else self._blob_name(category, logical_key)
                
                blob = self._azure_client.get_blob_client(container=settings.azure_storage_container, blob=blob_name)
                stream = await asyncio.wait_for(blob.download_blob(), timeout=AZURE_IO_TIMEOUT_SEC)
                data = await asyncio.wait_for(stream.readall(), timeout=AZURE_IO_TIMEOUT_SEC)
                raw = data.decode("utf-8")
                await self._write_local(local_path, raw)
                return raw
            except Exception:
                self._trip_azure_circuit()

        if local_path.exists():
            async with aiofiles.open(local_path, "r", encoding="utf-8") as f:
                return await f.read()
        return None

    def _record_manifest(self, category: str, logical_key: str, backend: StorageBackend, location: str, updated_at: str, checksum_sha256: str, synced_to_azure: bool, ttl_sec: Optional[int] = None) -> None:
        record = RegistryEntry(
            logical_key=logical_key,
            category=category,
            backend=backend,
            location=location,
            updated_at=updated_at,
            checksum_sha256=checksum_sha256,
        ).model_dump()
        record["synced_to_azure"] = synced_to_azure
        if ttl_sec is not None:
            record["ttl_sec"] = ttl_sec
        self._manifest[f"{category}:{logical_key}"] = record

    async def append_chat_turn(self, session_id: str, turn: ChatTurnRecord) -> None:
        async with self._lock:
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
            backend, location, synced = await self._write_layer("chat", session_id, raw)
            self._record_manifest("chat", session_id, backend, location, now, _sha256_text(raw), synced)
            await self._save_manifest()

    async def get_session(self, session_id: str) -> Optional[SessionHistoryFile]:
        raw = await self._read_raw("chat", session_id)
        return SessionHistoryFile.model_validate_json(raw) if raw else None

    async def upsert_typed_knowledge(self, data_type: str, key: str, value: Any, source: str, ttl_sec: Optional[int] = None, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        now_dt = datetime.now(timezone.utc)
        ttl = ttl_sec if ttl_sec is not None else settings.default_knowledge_ttl_sec
        expires_dt = now_dt + timedelta(seconds=ttl)
        digest = _canonical_sha256(value)

        async with self._lock:
            raw_existing = await self._read_raw("general_data", data_type)
            if raw_existing:
                doc = TypedKnowledgeFile.model_validate_json(raw_existing)
            else:
                doc = TypedKnowledgeFile(data_type=data_type, updated_at=now_dt.isoformat())

            merged_meta = dict(metadata or {})
            merged_meta["checksum_sha256"] = digest
            merged_meta["ttl_sec"] = ttl

            doc.items[key] = TypedKnowledgeItem(
                key=key,
                value=value,
                source=source,
                fetched_at=now_dt.isoformat(),
                expires_at=expires_dt.isoformat(),
                metadata=merged_meta,
            )
            doc.updated_at = now_dt.isoformat()
            raw = doc.model_dump_json(indent=2)

            backend, location, synced = await self._write_layer("general_data", data_type, raw)
            self._record_manifest("general_data", data_type, backend, location, doc.updated_at, _sha256_text(raw), synced, ttl_sec=ttl)
            await self._save_manifest()

        return {
            "status": "stored",
            "backend": backend,
            "synced_to_azure": synced,
            "checksum_sha256": digest,
            "expires_at": expires_dt.isoformat(),
        }

    async def get_valid_knowledge(self, data_type: str, key: Optional[str] = None) -> Dict[str, Any]:
        raw = await self._read_raw("general_data", data_type)
        if not raw: return {}
        doc = TypedKnowledgeFile.model_validate_json(raw)
        now_dt = datetime.now(timezone.utc)
        valid: Dict[str, Any] = {}
        for k, item in doc.items.items():
            if key and k != key: continue
            expires_dt = _parse_iso(item.expires_at)
            if expires_dt and expires_dt > now_dt:
                valid[k] = item.model_dump()
        return valid

    async def get_meta(self, *, bucket: str, key: str) -> Optional[Dict[str, Any]]:
        raw = await self._read_raw("general_data", bucket)
        if not raw: return None
        doc = TypedKnowledgeFile.model_validate_json(raw)
        item = doc.items.get(key)
        if not item: return None
        now_dt = datetime.now(timezone.utc)
        expires_dt = _parse_iso(item.expires_at)
        expired = expires_dt is None or expires_dt <= now_dt
        meta = self._manifest.get(f"general_data:{bucket}", {})
        return {
            "checksum_sha256": item.metadata.get("checksum_sha256") or _canonical_sha256(item.value),
            "expired": expired,
            "backend": meta.get("backend", "local"),
            "updated_at": item.fetched_at,
            "expires_at": item.expires_at,
        }

    async def put_knowledge(self, *, bucket: str, key: str, value: Any, checksum_sha256: str, ttl_sec: int, source: str = "cache_helper") -> Dict[str, Any]:
        return await self.upsert_typed_knowledge(
            data_type=bucket,
            key=key,
            value=value,
            source=source,
            ttl_sec=ttl_sec,
            metadata={"checksum_sha256": checksum_sha256, "ttl_sec": ttl_sec},
        )

    async def get_knowledge_entry(self, *, bucket: str, key: str, include_expired: bool = False) -> Dict[str, Any]:
        meta = self._manifest.get(f"general_data:{bucket}", {})
        raw = await self._read_raw("general_data", bucket)
        if not raw: return {"bucket": bucket, "key": key, "found": False, "expired": False, "backend": "none"}
        doc = TypedKnowledgeFile.model_validate_json(raw)
        item = doc.items.get(key)
        if not item: return {"bucket": bucket, "key": key, "found": False, "expired": False, "backend": "none"}

        now_dt = datetime.now(timezone.utc)
        expires_dt = _parse_iso(item.expires_at)
        expired = expires_dt is None or expires_dt <= now_dt
        backend = meta.get("backend", "local")

        if expired and not include_expired:
            return {
                "bucket": bucket,
                "key": key,
                "found": False,
                "expired": True,
                "backend": backend,
                "expires_at": item.expires_at,
            }

        return {
            "bucket": bucket,
            "key": key,
            "value": item.value,
            "found": True,
            "expired": expired,
            "backend": backend,
            "checksum_sha256": item.metadata.get("checksum_sha256") or _canonical_sha256(item.value),
            "updated_at": item.fetched_at,
            "expires_at": item.expires_at,
        }

    def list_registry_entries(self, *, prefix: Optional[str] = None, backend: str = "all", limit: int = 50) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for manifest_key, entry in self._manifest.items():
            if prefix and not manifest_key.startswith(prefix) and not entry.get("logical_key", "").startswith(prefix):
                continue
            if backend != "all" and entry.get("backend") != backend:
                continue
            rows.append({
                "key": manifest_key,
                "backend": entry.get("backend", "local"),
                "checksum_sha256": entry.get("checksum_sha256", ""),
                "updated_at": entry.get("updated_at", ""),
                "ttl_sec": entry.get("ttl_sec"),
                "synced_to_azure": bool(entry.get("synced_to_azure", False)),
            })
            if len(rows) >= limit:
                break
        return rows

    async def sync_pending_to_azure(self) -> Dict[str, int]:
        if not await self._ensure_azure_ready(force=True):
            return {"synced": 0, "failed": 0}

        synced = 0
        failed = 0
        async with self._lock:
            assert self._azure_client is not None
            for _, entry in self._manifest.items():
                if entry.get("synced_to_azure"): continue
                category = entry.get("category")
                logical_key = entry.get("logical_key")
                if not category or not logical_key: continue
                local_path = self._local_path(category, logical_key)
                if not local_path.exists(): continue
                try:
                    async with aiofiles.open(local_path, "r", encoding="utf-8") as f:
                        raw = await f.read()
                    blob_name = self._blob_name(category, logical_key)
                    blob = self._azure_client.get_blob_client(container=settings.azure_storage_container, blob=blob_name)
                    await asyncio.wait_for(blob.upload_blob(raw.encode("utf-8"), overwrite=True), timeout=AZURE_IO_TIMEOUT_SEC)
                    entry["backend"] = "azure"
                    entry["location"] = f"az://{settings.azure_storage_container}/{blob_name}"
                    entry["synced_to_azure"] = True
                    self._azure_ready = True
                    synced += 1
                except Exception:
                    self._trip_azure_circuit()
                    failed += 1
            if synced:
                await self._save_manifest()
        return {"synced": synced, "failed": failed}

    def registry_snapshot(self) -> Dict[str, Any]:
        return {
            "azure_configured": settings.azure_storage_enabled,
            "azure_ready": self._azure_ready,
            "storage_root": str(settings.storage_root.resolve()),
            "entries": self._manifest,
        }


memory_store = MemoryStore()
