# 阶段 1：前端构建阶段（仅保留生产静态产物，不进入最终运行镜像）
FROM node:22-slim AS frontend-builder

WORKDIR /build/frontend

# 仅先复制依赖清单以复用层缓存，并禁用安装生命周期脚本
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts

# 复制前端编译引用的上级配置文件与前端源码
COPY firebase-applet-config.json /build/firebase-applet-config.json
COPY frontend/ ./

# 按 frontend/vite.config.ts 默认输出路径 ../src/doc_tor/web 生成静态资源
RUN npm run build

# 阶段 2：Python 运行时阶段（不含 Node.js、node_modules 或构建缓存）
FROM python:3.12-slim AS runtime

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ARG INSTALL_EXTRAS=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH" \
    PORT=8000

WORKDIR /app

# 先同步第三方依赖以复用构建缓存
COPY pyproject.toml uv.lock README.md ./
RUN set -eux; \
    EXTRA_FLAGS=""; \
    if [ -n "$INSTALL_EXTRAS" ]; then \
        for extra in $(printf '%s' "$INSTALL_EXTRAS" | tr ',' ' '); do \
            EXTRA_FLAGS="$EXTRA_FLAGS --extra $extra"; \
        done; \
    fi; \
    uv sync --locked --no-dev --no-install-project $EXTRA_FLAGS

# 复制后端源码与治理文档，并用多阶段新鲜前端产物覆盖 src/doc_tor/web/
COPY src/ ./src/
COPY docs/ ./docs/
RUN rm -rf ./src/doc_tor/web
COPY --from=frontend-builder /build/src/doc_tor/web/ ./src/doc_tor/web/

# 静态资源到位后再安装项目包，避免产物遗漏或被覆盖
RUN set -eux; \
    EXTRA_FLAGS=""; \
    if [ -n "$INSTALL_EXTRAS" ]; then \
        for extra in $(printf '%s' "$INSTALL_EXTRAS" | tr ',' ' '); do \
            EXTRA_FLAGS="$EXTRA_FLAGS --extra $extra"; \
        done; \
    fi; \
    uv sync --locked --no-dev $EXTRA_FLAGS

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT') or '8000'; urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)" || exit 1

CMD ["sh", "-c", "exec uvicorn doc_tor.api.app:app --host 0.0.0.0 --port \"${PORT:-8000}\""]
