# syntax=docker/dockerfile:1
# Multi-stage: compile toolchain stays in the builder, runtime image stays lean.

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

# Toolchain only for packages that may fall back to building from source
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt


FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# curl is only used by HEALTHCHECK; appuser runs the server (never root)
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser

COPY --from=builder /install /usr/local

WORKDIR /app

# Explicit copy list: .dockerignore already excludes .env, venv, caches,
# tests, local *.db files, and data/.
COPY --chown=appuser:appuser __init__.py auth.py database.py encryption.py lab_values.py lab_warnings.py reporting.py ./
COPY --chown=appuser:appuser scripts ./scripts
COPY --chown=appuser:appuser requirements.txt ./
COPY --chown=appuser:appuser api ./api
COPY --chown=appuser:appuser agent ./agent
# RAG knowledge PDF (agent/tools/rag_search.py candidate paths)
COPY --chown=appuser:appuser cml_guide.pdf ./

USER appuser

EXPOSE 8000

# Platform-injected port (Railway/Fly/Render) wins; 8000 is the local default
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/health" || exit 1

CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
