Set-Location (Split-Path $PSScriptRoot -Parent)
.\.venv\Scripts\Activate.ps1
uvicorn relaylm.main:app --host 127.0.0.1 --port 8000 --workers 1
