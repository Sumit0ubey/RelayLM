# Contributing to RelayLM

Thanks for helping improve RelayLM. Issues and pull requests are welcome.

## Before you start

- Search existing issues and pull requests to avoid duplicate work.
- For substantial changes, open an issue first to discuss the intended behavior.
- Do not include API keys, Azure connection strings, private conversation data, or generated runtime storage in a change.

## Development setup

Use Python 3.11 or newer:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

On Windows PowerShell, activate with `.\.venv\Scripts\Activate.ps1` and copy the sample with `Copy-Item .env.example .env`.

Set up Ollama and download a model to exercise chat routes. Cloud, Tavily, and Azure credentials are optional and should only be added to your local `.env` file.

## Making a change

1. Keep changes focused and describe the user-visible effect.
2. Update the README or API documentation when behavior or configuration changes.
3. Check the diff for secrets, local data, and unrelated files.
4. Run the checks relevant to your change and include their results in the pull request.

## Pull requests

Include:

- A clear summary and motivation.
- Any configuration or migration steps.
- The checks you ran and their results.
- Screenshots or request/response examples for documentation or API changes, where useful.

Be respectful and constructive in issue and review discussions.
