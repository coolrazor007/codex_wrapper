FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

ARG CODEX_RELEASE=latest

# Typical Linux tools
RUN apt-get update \
    && apt-get install -y --no-install-recommends git nano jq procps iputils-ping wget curl ca-certificates tar unzip \
    && rm -rf /var/lib/apt/lists/*

# Python libraries
RUN pip install python-dotenv httpx fastapi uvicorn chromadb openai loguru pandas matplotlib numpy pytest

# Node for MCP tools (npx ships with npm)
RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs npm \
    && rm -rf /var/lib/apt/lists/*

RUN set -eux; \
    arch="$(uname -m)"; \
    case "$arch" in \
        x86_64) codex_arch="x86_64-unknown-linux-musl" ;; \
        aarch64|arm64) codex_arch="aarch64-unknown-linux-musl" ;; \
        *) echo "Unsupported architecture: $arch"; exit 1 ;; \
    esac; \
    if [ "$CODEX_RELEASE" = "latest" ]; then \
        base_url="https://github.com/openai/codex/releases/latest/download"; \
    else \
        base_url="https://github.com/openai/codex/releases/download/${CODEX_RELEASE}"; \
    fi; \
    curl -L -o /tmp/codex.tar.gz "${base_url}/codex-${codex_arch}.tar.gz"; \
    tar -xzf /tmp/codex.tar.gz -C /usr/local/bin; \
    mv "/usr/local/bin/codex-${codex_arch}" /usr/local/bin/codex; \
    chmod +x /usr/local/bin/codex; \
    rm /tmp/codex.tar.gz

WORKDIR /app

COPY pyproject.toml README.md /app/
COPY codex_wrapper /app/codex_wrapper

RUN pip install --no-cache-dir .

RUN mkdir -p /workspaces /shared

EXPOSE 8000

CMD ["uvicorn", "codex_wrapper.server:app", "--host", "0.0.0.0", "--port", "8000"]
