FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CACHE_DB_PATH=/app/data/cache.db \
    PORT=8000

WORKDIR /app

# Install Python dependencies first so Docker caches this layer.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy only the FastAPI backend source.
COPY backend/ ./backend/

# Run as a non-root user with a writable directory for SQLite cache/WAL files.
RUN useradd --create-home --shell /bin/sh appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# Use sh -c so Render's injected $PORT is expanded at runtime.
CMD ["sh", "-c", "uvicorn backend.api:app --host 0.0.0.0 --port ${PORT:-8000}"]
