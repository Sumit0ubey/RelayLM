FROM python:3.15.3-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RELAYLM_HOST=0.0.0.0 \
    RELAYLM_PORT=8765 \
    STORAGE_ROOT=/app/storage_data

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY . .

HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=2)" || exit 1

CMD ["uvicorn", "relaylm.main:app", "--host", "0.0.0.0", "--port", "8765"]
