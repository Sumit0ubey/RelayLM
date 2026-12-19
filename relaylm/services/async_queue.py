import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional

from relaylm.schemas.memory import ChatTurnRecord
from relaylm.services.memory_store import memory_store

logger = logging.getLogger("relaylm.queue")


@dataclass
class PersistenceJob:
    kind: Literal["chat_turn", "knowledge"]
    payload: Dict[str, Any]


class AsyncPersistenceQueue:
    """Non-blocking background queue so disk/Azure I/O never slows chat responses."""

    def __init__(self, maxsize: int = 2000) -> None:
        self._queue: asyncio.Queue[PersistenceJob] = asyncio.Queue(maxsize=maxsize)
        self._task: Optional[asyncio.Task[None]] = None
        self._stopping = False

    async def start(self) -> None:
        if self._task and not self._task.done(): return
        self._stopping = False
        self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        self._stopping = True
        if self._task:
            await self._queue.join()
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _try_enqueue(self, job: PersistenceJob) -> bool:
        try:
            self._queue.put_nowait(job)
            return True
        except asyncio.QueueFull:
            logger.warning("Persistence queue full (kind=%s); dropping job", job.kind)
            return False

    def enqueue_chat_turn(self, session_id: str, turn: ChatTurnRecord) -> bool:
        return self._try_enqueue(PersistenceJob(kind="chat_turn", payload={"session_id": session_id, "turn": turn}))

    def enqueue_knowledge(self, data_type: str, key: str, value: Any, source: str, ttl_sec: Optional[int] = None, metadata: Optional[Dict[str, Any]] = None) -> bool:
        return self._try_enqueue(
            PersistenceJob(
                kind="knowledge",
                payload={
                    "data_type": data_type,
                    "key": key,
                    "value": value,
                    "source": source,
                    "ttl_sec": ttl_sec,
                    "metadata": metadata or {},
                },
            )
        )

    async def _worker(self) -> None:
        while True:
            job = await self._queue.get()
            try:
                if job.kind == "chat_turn":
                    await memory_store.append_chat_turn(job.payload["session_id"], job.payload["turn"])
                elif job.kind == "knowledge":
                    await memory_store.upsert_typed_knowledge(
                        data_type=job.payload["data_type"],
                        key=job.payload["key"],
                        value=job.payload["value"],
                        source=job.payload["source"],
                        ttl_sec=job.payload["ttl_sec"],
                        metadata=job.payload["metadata"],
                    )
            except Exception as exc:
                logger.exception("Persistence job failed (kind=%s): %s", job.kind, exc)
            finally:
                self._queue.task_done()


persistence_queue = AsyncPersistenceQueue()
