FROM python:3.13-slim

WORKDIR /workspace

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
COPY common/contracts/pyproject.toml common/contracts/pyproject.toml
COPY common/core/pyproject.toml common/core/pyproject.toml
COPY common/provider_adapters/pyproject.toml common/provider_adapters/pyproject.toml
COPY common/db/pyproject.toml common/db/pyproject.toml
COPY common/storage/pyproject.toml common/storage/pyproject.toml
COPY common/memory/pyproject.toml common/memory/pyproject.toml
COPY common/rag/pyproject.toml common/rag/pyproject.toml
COPY common/workers/pyproject.toml common/workers/pyproject.toml
COPY common/api/pyproject.toml common/api/pyproject.toml
COPY mcp/pyproject.toml mcp/pyproject.toml
COPY desktop/backend/pyproject.toml desktop/backend/pyproject.toml
COPY plugin/backend/pyproject.toml plugin/backend/pyproject.toml

COPY common common
COPY mcp mcp
COPY desktop/backend desktop/backend
COPY plugin/backend plugin/backend
COPY scripts scripts

RUN uv sync --frozen --no-dev

ENV PATH="/workspace/.venv/bin:$PATH"

EXPOSE 8000
CMD ["uvicorn", "combined_ws_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
