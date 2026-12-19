from contextlib import asynccontextmanager
from typing import Any, Dict
from pathlib import Path

from fastapi import FastAPI
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from relaylm.api.health import router as health_router
from relaylm.api.v1.agent import router as agent_router
from relaylm.api.v1.memory import router as memory_router
from relaylm.api.v1.openai_compat import router as openai_router
from relaylm.config import settings
from relaylm.services.async_queue import persistence_queue
from relaylm.services.memory_store import memory_store


STATIC_DIR = Path(__file__).parent / "static"

OPENAPI_TAGS = [
    {
        "name": "health",
        "description": "Liveness and readiness probes for Ollama, cloud fallback, and storage layers.",
    },
    {
        "name": "openai-compat",
        "description": "OpenAI-compatible /v1 endpoints for Continue in VS Code and existing SDKs.",
    },
    {
        "name": "relaylm-agent",
        "description": "Model discovery, chat routing, and failover-enabled tool execution.",
    },
    {
        "name": "relaylm-memory",
        "description": "Session histories, TTL-scoped typed knowledge files, and two-layer manifest registry.",
    },
]


def _unique_operation_id(route: APIRoute) -> str:
    tag = route.tags[0] if route.tags else "default"
    return f"{tag}-{route.name}"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await memory_store.initialize()
    await persistence_queue.start()
    yield
    await persistence_queue.stop()
    await memory_store.close()


app = FastAPI(
    title="RelayLM",
    summary="Local-first FastAPI LLM agent gateway with cloud escalation and two-layer async memory.",
    description=(
        "Routes coding and agent traffic to local Ollama models first, escalates to an "
        "OpenAI-compatible cloud API on demand or failure, caches web search results with TTLs "
        "in typed JSON files, and persists histories via Azure Blob Storage with local fallback."
    ),
    version="1.0.0",
    lifespan=lifespan,
    openapi_tags=OPENAPI_TAGS,
    generate_unique_id_function=_unique_operation_id,
    docs_url=None,
    redoc_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(openai_router)
app.include_router(agent_router)
app.include_router(memory_router)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


@app.get("/docs", include_in_schema=False)
async def custom_swagger_ui():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - Docs",
        swagger_favicon_url="/static/favicon.svg",
    )


@app.get("/redoc", include_in_schema=False)
async def custom_redoc():
    return get_redoc_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - ReDoc",
        redoc_favicon_url="/static/favicon.svg",
    )


def custom_openapi() -> Dict[str, Any]:
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        summary=app.summary,
        description=app.description,
        version=app.version,
        routes=app.routes,
        tags=OPENAPI_TAGS,
    )
    schema["servers"] = [
        {
            "url": f"http://{settings.relaylm_host}:{settings.relaylm_port}",
            "description": "Local on-demand RelayLM gateway",
        }
    ]

    components = schema.setdefault("components", {})
    security_schemes = components.setdefault("securitySchemes", {})
    security_schemes["BearerAuth"] = {
        "type": "http",
        "scheme": "bearer",
        "description": "Optional RELAYLM_API_KEY token when exposed to external apps or backends.",
    }

    for path, path_item in schema.get("paths", {}).items():
        if path in ("/healthz", "/readyz"):
            continue
        for method_item in path_item.values():
            if isinstance(method_item, dict) and "responses" in method_item:
                method_item.setdefault("security", [{"BearerAuth": []}, {}])

    app.openapi_schema = schema
    return app.openapi_schema


app.openapi = custom_openapi
