import asyncio
from dataclasses import dataclass
from typing import Any, Dict, Literal, Optional

from relaylm.schemas.memory import ChatTurnRecord
from relaylm.services.memory_store import memory_store


@dataclass
class PersistenceJob:
    kind: Literal["chat_turn", "knowledge"]
    payload: Dict[str, Any]


class AsyncPersistenceQueue:
    """Non-blocking background queue so disk/Azure I/O never slows chat responses."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[PersistenceJob] = asyncio.Queue(maxsize=2000)
        self._task: Optional[asyncio.Task[None]] = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._task:
            await self._queue.join()
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def enqueue_chat_turn(self, session_id: str, turn: ChatTurnRecord) -> None:
        self._queue.put_nowait(PersistenceJob(kind="chat_turn", payload={"session_id": session_id, "turn": turn}))

    def enqueue_knowledge(self, data_type: str, key: str, value: Any, source: str, ttl_sec: Optional[int] = None, metadata: Optional[Dict[str, Any]] = None) -> None:
        self._queue.put_nowait(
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
            finally:
                self._queue.task_done()


persistence_queue = AsyncPersistenceQueue()
