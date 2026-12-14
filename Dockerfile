# syntax=docker/dockerfile:1.7
# ── Stage 0: 프론트엔드 PDF 업로드 스튜디오 정적 빌드 (런타임 이미지에 Node.js 미포함) ──
FROM node:24-alpine AS frontend-builder

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

# ── Stage 1: uv.lock 고정 의존성 설치 및 빌드 전용 도구 제거 ──────────────────────
FROM python:3.14-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /build

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY contracts ./contracts
COPY document-core ./document-core
COPY platform ./platform
COPY gateway-fastapi ./gateway-fastapi
COPY worker-document ./worker-document

# uv.lock 기준으로 버전 고정 설치 후 비루트 런타임으로 복사해 재현성과 Trivy 0-CVE를 동시에 확보한다.
RUN uv sync --frozen --no-dev --extra backend --no-editable --no-cache

# ── Stage 2: 최소 권한(UID 10001) 비루트 런타임 이미지 ──────────────────────────────
FROM python:3.14-slim AS runtime

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && /usr/local/bin/python -m pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.14/ensurepip \
    && groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --shell /usr/sbin/nologin --create-home appuser

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --from=frontend-builder --chown=appuser:appuser /frontend/dist ./frontend/dist
COPY --chown=appuser:appuser platform/alembic.ini ./platform/alembic.ini
COPY --chown=appuser:appuser platform/alembic ./platform/alembic

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"

CMD ["uvicorn", "gateway_fastapi.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
