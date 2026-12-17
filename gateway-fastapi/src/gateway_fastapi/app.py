# ---
# title: gateway_app
# description: HTTP/1.1·2·3 및 RFC 9110·9111·9457·8288 표준 준수 FastAPI 공용 게이트웨이 애플리케이션 팩토리
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-18'
# ---
# [왜] A안 공용 게이트웨이의 진입점을 create_app() 팩토리로 구성해 RFC 9457 Problem Details 전역 예외 처리,
#   RFC 9111 리소스별 캐시 제어, RFC 9114 HTTP/3 Alt-Svc 광고, 보안 응답 헤더를 일관 적용한다.
#   참고: 『모던 API 아키텍처 설계 전략』, 『RESTful Web API』, RFC 9110~9114, RFC 9457.
# [동작] create_app(container=...)으로 FastAPI 앱을 생성하고 /v1 루트 탐색, /healthz, /readyz, /metrics, /v1/documents 라우터를 등록한다.
# [확인] gateway-fastapi/tests/test_documents_api_slice.py 및 tests/contract/test_openapi_and_pmd_contract.py로 검증한다.
# [한계] TLS 종단 및 HTTP/3 QUIC(UDP 443) 멀티플렉싱은 앞단 에지 프록시(deploy/edge/Caddyfile 또는 Cloud Load Balancer)가 담당한다.
"""공용 외부 HTTP 게이트웨이 FastAPI 애플리케이션 팩토리."""
from __future__ import annotations

import re
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import structlog
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from gateway_fastapi.http_standards import (
    ProblemDetailError,
    SlidingWindowRateLimiter,
    build_problem_response,
    enforce_api_auth,
    enforce_feature,
    format_link_header,
    resolve_optional_principal,
    resolve_rate_limit_identity,
)
from gateway_fastapi.routes.documents import GatewayContainer
from gateway_fastapi.routes.documents import router as documents_router
from gateway_fastapi.task_dispatcher import (
    CeleryTaskDispatcher,
    InlineSubprocessTaskDispatcher,
    TaskDispatcherPort,
)
from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.feature_flags import DiagnosticsInput
from media_platform.features import get_feature_engine, is_production_environment, resolve_capabilities
from media_platform.observability import (
    configure_logging,
    get_logger,
    new_trace_id,
    render_prometheus_metrics,
)
from media_platform.settings import AuthMode, DispatchMode, PlatformSettings, get_settings
from media_platform.storage import StoragePort, build_storage

__all__ = ["create_app", "create_default_container"]

_SAFE_TRACE_ID_RE = re.compile(r"[^A-Za-z0-9._-]")
_MULTIPART_OVERHEAD_BYTES = 2 * 1024 * 1024
_READYZ_CACHE_TTL_SECONDS = 5.0


def create_default_container(settings: PlatformSettings | None = None) -> GatewayContainer:
    """환경 설정으로부터 운영용 PostgreSQL·스토리지·Celery 디스패처 컨테이너를 조립한다."""
    cfg = settings or get_settings()
    engine = create_db_engine(cfg.database_url)
    repo = DocumentJobRepository(create_session_factory(engine))
    if cfg.database_url.startswith("sqlite"):
        repo.ensure_schema()
    storage: StoragePort = build_storage(cfg)
    dispatcher: TaskDispatcherPort
    if cfg.dispatch_mode == DispatchMode.INLINE:
        dispatcher = InlineSubprocessTaskDispatcher(max_concurrency=cfg.inline_max_concurrency)
    else:
        dispatcher = CeleryTaskDispatcher(
            broker_url=cfg.broker_url,
            result_backend=cfg.redis_url,
        )
    return GatewayContainer(settings=cfg, repo=repo, storage=storage, dispatcher=dispatcher)


def _register_rfc9457_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ProblemDetailError)
    async def handle_problem_exception(request: Request, exc: ProblemDetailError) -> Response:
        return build_problem_response(
            request=request,
            status_code=exc.status_code,
            title=exc.title,
            error_code=exc.error_code,
            detail=exc.detail,
            trace_id=exc.trace_id,
            headers=exc.headers,
        )

    @app.exception_handler(StarletteHTTPException)
    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> Response:
        detail_text = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        return build_problem_response(
            request=request,
            status_code=exc.status_code,
            title="HTTP Error",
            error_code=f"HTTP_{exc.status_code}",
            detail=detail_text,
            headers=dict(exc.headers or {}),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(request: Request, exc: RequestValidationError) -> Response:
        return build_problem_response(
            request=request,
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Request Validation Failed",
            error_code="REQUEST_VALIDATION_FAILED",
            detail=str(exc.errors()[:3]),
        )


def _is_https_request(request: Request) -> bool:
    """직접 HTTPS 연결 또는 앞단 프록시(Cloud Run / Caddy) `X-Forwarded-Proto: https` 여부를 판정한다."""
    forwarded_proto = (request.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    return forwarded_proto == "https" or request.url.scheme == "https"


def _apply_common_headers(
    response: Response,
    *,
    trace_id: str,
    http3_alt_svc: str,
    is_https: bool,
    environment: str = "production",
) -> None:
    response.headers["X-Trace-Id"] = trace_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    # RFC 9111: 라우트가 지정한 리소스 캐시 정책(예: 불변 산출물 max-age=31536000)을 덮어쓰지 않는다.
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("Vary", "Accept, Authorization, X-API-Key")
    if not is_production_environment(environment):
        response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    if is_https:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if http3_alt_svc:
        response.headers["Alt-Svc"] = http3_alt_svc


def _sanitize_trace_id(raw_value: str | None) -> str:
    cleaned = _SAFE_TRACE_ID_RE.sub("", (raw_value or "").strip())[:64]
    return cleaned or new_trace_id()


def _parse_content_length(request: Request) -> int | None:
    raw = (request.headers.get("Content-Length") or "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _wrap_bounded_receive(request: Request, *, max_body_bytes: int, max_upload_bytes: int, trace_id: str) -> None:
    """멀티파트 파싱 전 ASGI 수신 스트림의 누적 바이트 상한을 강제해 메모리/tmpfs 고갈을 차단한다."""
    original_receive = request._receive
    received = 0

    async def _bounded_receive() -> dict[str, object]:
        nonlocal received
        message = await original_receive()
        if message.get("type") == "http.request":
            body = message.get("body", b"")
            if isinstance(body, (bytes, bytearray)):
                received += len(body)
                if received > max_body_bytes:
                    raise ProblemDetailError(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        title="Payload Too Large",
                        error_code="DOC_FILE_TOO_LARGE",
                        detail=f"요청 본문 용량이 허용 상한({max_upload_bytes} 바이트)을 초과했습니다.",
                        trace_id=trace_id,
                    )
        return message

    request._receive = _bounded_receive


def _register_http_middleware(app: FastAPI, container: GatewayContainer) -> None:
    """요청 추적 ID · 본문 상한(413) · 속도 제한(429) · RFC 9111/9114 및 보안 응답 헤더 미들웨어를 등록한다."""
    limit = container.settings.rate_limit_requests_per_minute
    rate_limiter = SlidingWindowRateLimiter(max_requests=limit) if limit > 0 else None
    max_body_bytes = container.settings.max_upload_bytes + _MULTIPART_OVERHEAD_BYTES

    @app.middleware("http")
    async def trace_protocol_and_security_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        trace_id = _sanitize_trace_id(request.headers.get("X-Trace-Id"))
        request.state.trace_id = trace_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(trace_id=trace_id, path=request.url.path, method=request.method)

        content_length = _parse_content_length(request)
        if request.method in {"POST", "PUT", "PATCH"} and content_length is not None and content_length > max_body_bytes:
            too_large = build_problem_response(
                request=request,
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                title="Payload Too Large",
                error_code="DOC_FILE_TOO_LARGE",
                detail=f"요청 본문 용량이 허용 상한({container.settings.max_upload_bytes} 바이트)을 초과했습니다.",
                trace_id=trace_id,
            )
            _apply_common_headers(
                too_large,
                trace_id=trace_id,
                http3_alt_svc=container.settings.http3_alt_svc,
                is_https=_is_https_request(request),
                environment=container.settings.environment,
            )
            return too_large
        if request.method in {"POST", "PUT", "PATCH"}:
            _wrap_bounded_receive(
                request,
                max_body_bytes=max_body_bytes,
                max_upload_bytes=container.settings.max_upload_bytes,
                trace_id=trace_id,
            )

        rate_headers: dict[str, str] = {}
        is_rate_limited_path = request.url.path.startswith("/v1/documents") or request.url.path == "/metrics"
        if rate_limiter is not None and is_rate_limited_path:
            identity = resolve_rate_limit_identity(request, container.settings)
            allowed, remaining, retry_after = rate_limiter.check(identity)
            rate_headers = {
                "X-RateLimit-Limit": str(rate_limiter.max_requests),
                "X-RateLimit-Remaining": str(remaining),
            }
            if not allowed:
                rate_headers["Retry-After"] = str(retry_after)
                blocked = build_problem_response(
                    request=request,
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    title="Too Many Requests",
                    error_code="RATE_LIMIT_EXCEEDED",
                    detail="분당 요청 속도 제한을 초과했습니다. Retry-After 이후 다시 시도하세요.",
                    trace_id=trace_id,
                    headers=rate_headers,
                )
                _apply_common_headers(
                    blocked,
                    trace_id=trace_id,
                    http3_alt_svc=container.settings.http3_alt_svc,
                    is_https=_is_https_request(request),
                    environment=container.settings.environment,
                )
                return blocked

        response = await call_next(request)
        for header_name, header_value in rate_headers.items():
            response.headers[header_name] = header_value
        _apply_common_headers(
            response,
            trace_id=trace_id,
            http3_alt_svc=container.settings.http3_alt_svc,
            is_https=_is_https_request(request),
            environment=container.settings.environment,
        )
        return response


def _register_system_routes(app: FastAPI, container: GatewayContainer) -> None:
    """하이퍼미디어 루트(`/v1`), 생존/준비 프로브(`/healthz`, `/v1/health`, `/readyz`), 메트릭(`/metrics`)을 등록한다."""

    @app.get("/v1", tags=["discovery"], summary="API v1 하이퍼미디어 진입점(HATEOAS 루트)")
    def api_v1_root(response: Response) -> dict[str, object]:
        response.headers["Cache-Control"] = "public, max-age=300"
        response.headers["Link"] = format_link_header(
            [
                ("/v1/documents/jobs", "collection", "application/json"),
                ("/openapi.json", "service-desc", "application/openapi+json"),
            ]
        )
        return {
            "service": container.settings.service_name,
            "version": "v1",
            "protocols": ["HTTP/1.1", "HTTP/2", "HTTP/3", "gRPC/HTTP2"],
            "links": {
                "capabilities": {"href": "/v1/capabilities", "method": "GET"},
                "document_jobs": {"href": "/v1/documents/jobs", "method": "GET"},
                "submit_document_job": {"href": "/v1/documents/jobs", "method": "POST"},
                "openapi": {"href": "/openapi.json", "method": "GET"},
            },
        }

    @app.get("/v1/capabilities", tags=["discovery"], summary="현재 실행 환경 및 접속 주체별 활성 기능 권한(Capabilities) 조회")
    def get_capabilities(request: Request) -> dict[str, object]:
        principal, role = resolve_optional_principal(request, container.settings)
        snapshot = resolve_capabilities(container.settings, principal=principal, role=role)
        return snapshot.to_dict()

    @app.get("/v1/preview/diagnostics", tags=["preview"], summary="개발·프리뷰 또는 권한 부여 주체 전용 런타임 진단 정보")
    def preview_diagnostics(request: Request) -> dict[str, object]:
        principal = enforce_feature(request, container.settings, "dev_diagnostics_panel")
        role = "developer" if principal == "anonymous-dev" else principal.split(":", 1)[0]
        snapshot = resolve_capabilities(container.settings, principal=principal, role=role)
        engine = get_feature_engine(container.settings)
        strategy = engine.diagnostics_strategy_router().resolve(
            engine.build_context(principal=principal, role=role),
        )
        return strategy.build_payload(
            DiagnosticsInput(
                environment=container.settings.environment,
                principal=principal,
                dispatch_mode=container.settings.dispatch_mode.value,
                storage_backend=container.settings.storage_backend.value,
                enabled_features=tuple(sorted(k for k, v in snapshot.features.items() if v)),
                release_flags=snapshot.release_flags,
                provider_name=engine.provider.get_metadata().name,
            )
        )

    @app.get("/healthz", tags=["ops"], summary="프로세스 생존 확인(Liveness)")
    @app.get("/v1/health", tags=["ops"], summary="외부·클라우드 로드밸런서 공용 생존 확인(Liveness)")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    readyz_lock = threading.Lock()
    readyz_expires = 0.0
    readyz_payload: dict[str, object] | None = None

    @app.get("/readyz", tags=["ops"], summary="데이터베이스·스토리지 준비 상태 확인(Readiness)")
    def readyz(response: Response) -> dict[str, object]:
        nonlocal readyz_expires, readyz_payload
        now = time.monotonic()
        with readyz_lock:
            if readyz_payload is not None and now < readyz_expires:
                return dict(readyz_payload)
        db_ok = container.repo.healthcheck()
        storage_ok = container.storage.healthcheck()
        ready = db_ok and storage_ok
        payload: dict[str, object] = {"ready": ready, "database": db_ok, "storage": storage_ok}
        if ready:
            with readyz_lock:
                readyz_payload = payload
                readyz_expires = now + _READYZ_CACHE_TTL_SECONDS
        else:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return payload

    @app.get("/metrics", tags=["ops"], summary="Prometheus 메트릭 노출 (Zero Trust 모드 시 관리자 인증 필수)")
    def metrics(request: Request) -> Response:
        if container.settings.auth_mode == AuthMode.REQUIRED and container.settings.metrics_require_auth:
            enforce_api_auth(request, container.settings, required_role="admin")
        body, content_type = render_prometheus_metrics()
        return Response(content=body, media_type=content_type)


def _build_lifespan(container: GatewayContainer) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """SIGTERM 우아한 종료 시 DB 커넥션 풀을 안전히 정리하는 FastAPI lifespan 컨텍스트."""
    log = get_logger("gateway.lifecycle")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        log.info(
            "gateway_started",
            environment=container.settings.environment,
            dispatch_mode=container.settings.dispatch_mode.value,
            auth_mode=container.settings.auth_mode.value,
        )
        try:
            yield
        finally:
            container.repo.dispose()
            log.info("gateway_stopped")

    return lifespan


def _register_frontend_static_routes(app: FastAPI, container: GatewayContainer) -> None:
    """빌드된 PDF 업로드 웹 UI 정적 산출물이 존재하면 `/`와 `/assets`로 서빙한다."""
    dist_dir = container.settings.frontend_dist_dir
    index_html = dist_dir / "index.html"
    if not index_html.is_file():
        return
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def serve_frontend_index() -> FileResponse:
        return FileResponse(
            index_html,
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:",
            },
        )


def create_app(container: GatewayContainer | None = None) -> FastAPI:  # ---- 1
    """의존성 컨테이너를 주입받아 HTTP/REST 표준 준수 게이트웨이 FastAPI 애플리케이션을 생성한다."""
    active_container = container or create_default_container()
    configure_logging(
        service_name=f"{active_container.settings.service_name}-gateway",
        log_level=active_container.settings.log_level,
    )
    app = FastAPI(
        title="media-orchestrator gateway",
        version="0.2.0",
        description=(
            "IETF RFC 9110/9111/9112/9113/9114/9457/8288 및 리처드슨 성숙도 모델 Level 3 준수 "
            "도큐먼트 처리 엔진 공용 게이트웨이 (A안: /v1/documents 활성, /v1/images 예약)"
        ),
        lifespan=_build_lifespan(active_container),
    )
    app.state.container = active_container
    _register_rfc9457_exception_handlers(app)
    _register_http_middleware(app, active_container)
    _register_system_routes(app, active_container)
    app.include_router(documents_router)
    _register_frontend_static_routes(app, active_container)
    return app


# ======== 노트 ========
# 1 HTTP/REST 표준 통합 앱 팩토리
#   설명: 전역 RFC 9457 Problem Details 핸들러, RFC 9111 리소스별 Cache-Control 보존, RFC 9114 HTTP/3 Alt-Svc 광고를 통합 제공한다.
#   관련: docs/architecture/API_STANDARDS_AND_STRIDE.md
