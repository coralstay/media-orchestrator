# ---
# title: gateway_app
# description: HTTP/1.1·2·3 및 RFC 9110·9111·9457·8288 표준 준수 FastAPI 공용 게이트웨이 애플리케이션 팩토리
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] A안 공용 게이트웨이의 진입점을 create_app() 팩토리로 구성해 RFC 9457 Problem Details 전역 예외 처리,
#   RFC 9111 리소스별 캐시 제어, RFC 9114 HTTP/3 Alt-Svc 광고, 보안 응답 헤더를 일관 적용한다.
#   참고: 『모던 API 아키텍처 설계 전략』, 『RESTful Web API』, RFC 9110~9114, RFC 9457.
# [동작] create_app(container=...)으로 FastAPI 앱을 생성하고 /v1 루트 탐색, /healthz, /readyz, /metrics, /v1/documents 라우터를 등록한다.
# [확인] gateway-fastapi/tests/test_documents_api_slice.py 및 tests/contract/test_openapi_and_pmd_contract.py로 검증한다.
# [한계] TLS 종단 및 HTTP/3 QUIC(UDP 443) 멀티플렉싱은 앞단 에지 프록시(deploy/edge/Caddyfile 또는 Cloud Load Balancer)가 담당한다.
"""공용 외부 HTTP 게이트웨이 FastAPI 애플리케이션 팩토리."""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from gateway_fastapi.http_standards import (
    ProblemDetailError,
    SlidingWindowRateLimiter,
    build_problem_response,
    format_link_header,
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
from media_platform.observability import (
    configure_logging,
    get_logger,
    new_trace_id,
    render_prometheus_metrics,
)
from media_platform.settings import DispatchMode, PlatformSettings, get_settings
from media_platform.storage import StoragePort, build_storage

__all__ = ["create_app", "create_default_container"]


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
        dispatcher = InlineSubprocessTaskDispatcher()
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

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException) -> Response:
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
) -> None:
    response.headers["X-Trace-Id"] = trace_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    # RFC 9111: 라우트가 지정한 리소스 캐시 정책(예: 불변 산출물 max-age=31536000)을 덮어쓰지 않는다.
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("Vary", "Accept, Authorization, X-API-Key")
    if is_https:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if http3_alt_svc:
        response.headers["Alt-Svc"] = http3_alt_svc


def _register_http_middleware(app: FastAPI, container: GatewayContainer) -> None:
    """요청 추적 ID · 속도 제한(429) · RFC 9111/9114 및 보안 응답 헤더 미들웨어를 등록한다."""
    limit = container.settings.rate_limit_requests_per_minute
    rate_limiter = SlidingWindowRateLimiter(max_requests=limit) if limit > 0 else None

    @app.middleware("http")
    async def trace_protocol_and_security_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        trace_id = (request.headers.get("X-Trace-Id") or "").strip()[:64] or new_trace_id()
        request.state.trace_id = trace_id
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(trace_id=trace_id, path=request.url.path, method=request.method)

        rate_headers: dict[str, str] = {}
        if rate_limiter is not None and request.url.path.startswith("/v1/documents"):
            allowed, remaining, retry_after = rate_limiter.check(resolve_rate_limit_identity(request))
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
                "document_jobs": {"href": "/v1/documents/jobs", "method": "GET"},
                "submit_document_job": {"href": "/v1/documents/jobs", "method": "POST"},
                "openapi": {"href": "/openapi.json", "method": "GET"},
            },
        }

    @app.get("/healthz", tags=["ops"], summary="프로세스 생존 확인(Liveness)")
    @app.get("/v1/health", tags=["ops"], summary="외부·클라우드 로드밸런서 공용 생존 확인(Liveness)")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"], summary="데이터베이스·스토리지 준비 상태 확인(Readiness)")
    def readyz(response: Response) -> dict[str, object]:
        db_ok = container.repo.healthcheck()
        storage_ok = container.storage.healthcheck()
        ready = db_ok and storage_ok
        if not ready:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"ready": ready, "database": db_ok, "storage": storage_ok}

    @app.get("/metrics", tags=["ops"], summary="Prometheus 메트릭 노출")
    def metrics() -> Response:
        body, content_type = render_prometheus_metrics()
        return Response(content=body, media_type=content_type)


def _build_lifespan(container: GatewayContainer) -> Callable[[FastAPI], AsyncIterator[None]]:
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
            engine = getattr(container.repo, "_session_factory", None)
            bind = engine.kw.get("bind") if engine is not None else None
            if bind is not None:
                bind.dispose()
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

    @app.get("/", include_in_schema=False)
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
