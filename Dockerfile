# syntax=docker/dockerfile:1.7

# Python dependencies are installed in a clean builder so the runtime image
# only contains wheels and the application source.
FROM python:3.10-slim AS python-deps
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY requirements.txt .
RUN python -m pip install --prefix=/install -r requirements.txt

# Node dependencies (Playwright client) are installed separately; the browser
# binaries come from the official Playwright runtime image below.
FROM node:20-bookworm-slim AS engine-deps
WORKDIR /build/engine
COPY engine/package.json engine/package-lock.json ./
RUN npm ci --omit=dev

FROM mcr.microsoft.com/playwright:v1.65.0-jammy AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PYTHONPATH=/usr/local/lib/python3.10/site-packages \
    HOME=/home/triallens \
    XDG_CACHE_HOME=/home/triallens/.cache \
    TRIALLENS_HOST=0.0.0.0 \
    TRIALLENS_PORT=8095 \
    TRIALLENS_DATA_DIR=/tmp/triallens-data \
    TRIALLENS_DB_PATH=/tmp/triallens-data/triallens.sqlite3 \
    TRIALLENS_WORK_DIR=/tmp/triallens-work \
    TRIALLENS_STORAGE_DRIVER=local \
    TRIALLENS_STORAGE_ROOT=/tmp/triallens-data

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 ffmpeg curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=python-deps /install /usr/local
WORKDIR /app

COPY app ./app
COPY engine/package.json ./engine/package.json
COPY engine/run-trial.mjs ./engine/run-trial.mjs
COPY engine/lib ./engine/lib
COPY --from=engine-deps /build/engine/node_modules ./engine/node_modules

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin triallens \
    && chown -R triallens:triallens /app /home/triallens \
    && mkdir -p /tmp/triallens-data /tmp/triallens-work \
    && chown -R triallens:triallens /tmp/triallens-data /tmp/triallens-work

USER triallens
EXPOSE 8095
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8095/health || exit 1

# Worker target: claims queued reports from Postgres and runs Chromium jobs.
FROM runtime AS worker
HEALTHCHECK NONE
CMD ["python3", "-m", "app.worker"]

# Web target (default): serves HTTP only when TRIALLENS_QUEUE_MODE=worker.
FROM runtime AS web
CMD ["python3", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8095"]
