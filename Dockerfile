FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ARG INSTALL_EXTRAS=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src/ ./src/
COPY docs/ ./docs/
COPY evals/ ./evals/

RUN set -eux; \
    if [ -n "$INSTALL_EXTRAS" ]; then \
        EXTRA_FLAGS=""; \
        for extra in $(printf '%s' "$INSTALL_EXTRAS" | tr ',' ' '); do \
            EXTRA_FLAGS="$EXTRA_FLAGS --extra $extra"; \
        done; \
        uv sync --locked --no-dev $EXTRA_FLAGS; \
    else \
        uv sync --locked --no-dev; \
    fi

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uv", "run", "--no-sync", "uvicorn", "doc_tor.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
