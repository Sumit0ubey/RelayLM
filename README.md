<div align="center">

# RelayLM

### A local-first gateway for chat models, tools, and persistent memory.

Route requests to Ollama, optionally fall back to an OpenAI-compatible provider, and keep session and knowledge data in local storage or Azure Blob Storage.

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

</div>

---

## What it does

- **Routes chat requests** to local Ollama models, with optional cloud fallback.
- **Offers two chat interfaces:** RelayLM's native API and an OpenAI-compatible endpoint.
- **Adds optional web search** through Tavily, with cached results.
- **Keeps useful state:** conversation histories and typed knowledge entries with expiration.
- **Stores data flexibly:** local files by default, with optional Azure Blob Storage.

## Get started

### 1. Install

Requires Python 3.11 or newer. Create a virtual environment and install the dependencies.

<details>
<summary><strong>Windows PowerShell</strong></summary>

```powershell
git clone <repository-url> RelayLM
cd RelayLM
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

</details>

<details>
<summary><strong>Linux or macOS</strong></summary>

```bash
git clone <repository-url> RelayLM
cd RelayLM
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

</details>

Edit `.env` to match your setup. Ollama is needed for local inference; cloud, Tavily, and Azure settings are optional. Keep credentials in `.env` and out of version control.

### 2. Start Ollama

Install [Ollama](https://ollama.com/), start its service, then pull a model. Keep it running in a separate terminal.

```bash
ollama serve
ollama pull qwen3.5:latest
```

If you use a different model, set `OLLAMA_DEFAULT_MODEL` in `.env` to its exact tag.

### 3. Launch RelayLM

Run from the repository root with your virtual environment active:

```bash
uvicorn relaylm.main:app --host 127.0.0.1 --port 8000 --reload
```

Open **[API docs](http://127.0.0.1:8000/docs)** or **[ReDoc](http://127.0.0.1:8000/redoc)**. The server binds to localhost by default.

> **Access control:** `RELAYLM_API_KEY` is currently a configuration field only; RelayLM does not enforce bearer authentication. Keep the service on a trusted network or add authentication before exposing it.

Check service status:

```bash
curl http://127.0.0.1:8000/healthz
curl http://127.0.0.1:8000/readyz
```

`/healthz` checks process liveness. `/readyz` reports Ollama reachability and cloud/Azure status; optional services do not all need to be enabled.

## Send a chat request

### Native RelayLM API

`POST /api/v1/chat` accepts a session ID, model, and list of messages. Each message has `role` and `content` fields.

```bash
curl http://127.0.0.1:8000/api/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"demo","model":"qwen3.5:latest","messages":[{"role":"user","content":"Explain FastAPI in one sentence."}]}'
```

The response includes the reply, model used, session ID, and whether the request escalated to a cloud model.

### OpenAI-compatible API

Point an OpenAI SDK client at RelayLM's `/v1` base URL:

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8000/v1",
    api_key="local",  # Required by the SDK; RelayLM does not currently validate it.
)

response = client.chat.completions.create(
    model="qwen3.5:latest",
    messages=[{"role": "user", "content": "Say hello."}],
)
print(response.choices[0].message.content)
```

The completions endpoint accepts streaming requests, but currently generates the full response before sending it in stream chunks.

## API at a glance

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/healthz` | Process liveness |
| `GET` | `/readyz` | Ollama reachability and configured service status |
| `GET` | `/docs`, `/redoc` | Interactive API documentation |
| `GET` | `/api/v1/models`, `/v1/models` | List available models |
| `POST` | `/api/v1/chat` | RelayLM chat and routing |
| `POST` | `/v1/chat/completions` | OpenAI-compatible chat completions |
| `GET` | `/api/v1/sessions/{session_id}` | Retrieve session history |
| `POST` | `/api/v1/tools/search` | Search the web (`query`, `data_type`, `ttl_sec`) |
| `GET` | `/api/v1/knowledge/{data_type}` | Read non-expired knowledge (`key` is optional) |
| `POST` | `/api/v1/knowledge/{data_type}` | Queue a knowledge entry for storage |
| `GET` | `/api/v1/registry` | Inspect persistence registry entries |

See `/docs` or `/openapi.json` on a running server for request and response schemas.

## Configuration

RelayLM loads `.env` from the repository root. The full starter file is [.env.example](.env.example).

| Variable | Default | Purpose |
| --- | --- | --- |
| `RELAYLM_HOST` | `127.0.0.1` | Bind address |
| `RELAYLM_PORT` | `8000` | Port used in the generated OpenAPI server URL |
| `RELAYLM_API_KEY` | empty | Reserved setting; bearer authentication is not enforced yet |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama server URL |
| `OLLAMA_DEFAULT_MODEL` | `qwen3.5:latest` | Default local model |
| `OLLAMA_TIMEOUT_SEC` | `30.0` | Local model request timeout |
| `CLOUD_ENABLED` | `true` | Enable cloud fallback configuration |
| `CLOUD_BASE_URL` | `https://api.openai.com/v1` | OpenAI-compatible provider URL |
| `CLOUD_API_KEY` | empty | Cloud provider credential |
| `CLOUD_MODEL` | `gpt-4o-mini` | Cloud fallback model |
| `TAVILY_API_KEY` | empty | Optional comma-separated Tavily keys |
| `MAX_TOOL_ROUNDS` | `3` | Maximum tool rounds |
| `STORAGE_ROOT` | `./storage_data` | Local persistence directory |
| `DEFAULT_KNOWLEDGE_TTL_SEC` | `86400` | Default knowledge lifetime in seconds |
| `AZURE_STORAGE_ENABLED` | `false` | Enable Azure Blob Storage |
| `AZURE_STORAGE_CONNECTION_STRING` | empty | Azure connection string |
| `AZURE_STORAGE_CONTAINER` | `relaylm-memory` | Blob container name |
| `AZURE_BLOB_PREFIX` | `relaylm/` | Prefix used for stored blobs |

Azure is optional. If disabled or unavailable, RelayLM writes to local storage. Knowledge writes are queued, so a read immediately after a write may not include the new entry yet.

## Data and privacy

By default, session files, knowledge files, and the registry live under `storage_data/`. This directory may contain private conversation or knowledge data; handle and back it up accordingly. When Azure is enabled, records are sent to the configured storage account.

## Contributing

Issues, fixes, and documentation improvements are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the contribution workflow. Please keep credentials, private data, and generated runtime files out of commits.

## License

RelayLM is licensed under the [MIT License](LICENSE).
