import httpx
from fastapi import APIRouter

from relaylm.config import settings
from relaylm.services.memory_store import memory_store

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz():
    return {"service": "RelayLM", "status": "ok"}


@router.get("/readyz")
async def readyz():
    ollama_ok = False
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
            ollama_ok = resp.status_code == 200
    except Exception:
        ollama_ok = False

    snap = memory_store.registry_snapshot()
    return {
        "service": "RelayLM",
        "ollama_reachable": ollama_ok,
        "azure_ready": snap["azure_ready"],
        "cloud_configured": bool(settings.cloud_enabled and settings.cloud_api_key),
    }
