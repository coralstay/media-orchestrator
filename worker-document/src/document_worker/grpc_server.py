# ---
# title: worker_grpc_server
# description: gRPC HTTP/2 표준·grpc.health.v1·시스템 간 제로 트러스트 인증 인터셉터·오류 코드 매핑을 갖춘 DocumentEngineService 서버
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 외부 RESTful HTTP/1.1·2·3 게이트웨이와 분리된 내부 시스템 간 고속·강타입 문서 처리 RPC 채널을
#   gRPC over HTTP/2 공식 스펙, grpc.health.v1 표준 헬스 체크, Google AIP-193 상태 코드 매핑에 맞춰 제공한다.
#   참고: references/official-docs/standards/{grpc-protocol-http2.md,grpc-status-codes.md,grpc-health-checking.md,google-aip-193-errors.md}.
# [동작] ServiceTokenAuthInterceptor(x-service-token 상수 시간 검증), DocumentEngineServicer(InspectPdf/ProcessDocument),
#   grpc_health.v1.HealthServicer를 결합한 create_grpc_server() 팩토리를 제공한다.
# [확인] worker-document/tests/test_grpc_engine_slice.py에서 루프백 실통신·헬스체크·인증 차단·악성 PDF 차단을 검증한다.
# [한계] 프로덕션 멀티노드 배포에서는 mTLS(상호 TLS 인증서) 종단과 함께 사용한다.
"""gRPC HTTP/2 내부 DocumentEngineService 서버 및 제로 트러스트 인증 인터셉터."""
from __future__ import annotations

import hmac
import tempfile
from collections.abc import Callable
from concurrent import futures
from pathlib import Path
from typing import Any

import grpc
from google.protobuf.timestamp_pb2 import Timestamp
from grpc_health.v1 import health, health_pb2, health_pb2_grpc

from coralstay.document.v1 import document_engine_pb2 as pb2
from coralstay.document.v1 import document_engine_pb2_grpc as pb2_grpc
from document_core.ingestion.preflight import run_pdf_preflight
from document_core.pipeline.orchestrator import DocumentPipeline
from document_core.pipeline.portable_markdown import render_portable_markdown, validate_portable_markdown
from document_core.shared.errors import (
    DocumentCoreError,
    PermanentDocumentError,
    SecurityRejectedError,
    TransientDocumentError,
)
from media_contracts.document.v1 import (
    DocumentProcessingOptions,
    ExtractorBackend,
    OutputFormat,
    VlmBackend,
)
from media_platform.observability import get_logger

__all__ = [
    "DOCUMENT_ENGINE_SERVICE_NAME",
    "DocumentEngineServicer",
    "ServiceTokenAuthInterceptor",
    "create_grpc_server",
    "map_core_error_to_grpc_status",
]

DOCUMENT_ENGINE_SERVICE_NAME = "coralstay.document.v1.DocumentEngineService"
_HEALTH_METHODS = frozenset({"/grpc.health.v1.Health/Check", "/grpc.health.v1.Health/Watch"})
_LOG = get_logger("worker.grpc")

_PROTO_TO_EXTRACTOR: dict[int, ExtractorBackend] = {
    pb2.EXTRACTOR_BACKEND_UNSPECIFIED: ExtractorBackend.PYMUPDF,
    pb2.EXTRACTOR_BACKEND_PYMUPDF: ExtractorBackend.PYMUPDF,
    pb2.EXTRACTOR_BACKEND_PYPDF: ExtractorBackend.PYPDF,
}
_PROTO_TO_VLM: dict[int, VlmBackend] = {
    pb2.VLM_BACKEND_UNSPECIFIED: VlmBackend.NONE,
    pb2.VLM_BACKEND_NONE: VlmBackend.NONE,
    pb2.VLM_BACKEND_VLLM: VlmBackend.VLLM,
    pb2.VLM_BACKEND_GEMINI: VlmBackend.GEMINI,
    pb2.VLM_BACKEND_MOCK: VlmBackend.MOCK,
}
_PROTO_TO_FORMAT: dict[int, OutputFormat] = {
    pb2.OUTPUT_FORMAT_PORTABLE_MARKDOWN: OutputFormat.PORTABLE_MARKDOWN,
    pb2.OUTPUT_FORMAT_JSON: OutputFormat.JSON,
    pb2.OUTPUT_FORMAT_CHUNKS: OutputFormat.CHUNKS,
    pb2.OUTPUT_FORMAT_REPORT: OutputFormat.REPORT,
}


def map_core_error_to_grpc_status(exc: DocumentCoreError) -> grpc.StatusCode:  # ---- 1
    """도메인 3분류 오류를 gRPC 표준 상태 코드(Google AIP-193)로 매핑한다."""
    if isinstance(exc, SecurityRejectedError):
        return grpc.StatusCode.PERMISSION_DENIED
    if isinstance(exc, TransientDocumentError):
        if "RATE_LIMIT" in exc.error_code or "CONCURRENCY" in exc.error_code:
            return grpc.StatusCode.RESOURCE_EXHAUSTED
        return grpc.StatusCode.UNAVAILABLE
    if isinstance(exc, PermanentDocumentError):
        return grpc.StatusCode.INVALID_ARGUMENT
    return grpc.StatusCode.INTERNAL


class ServiceTokenAuthInterceptor(grpc.ServerInterceptor):  # ---- 2
    """시스템 간 제로 트러스트 내부 서비스 토큰(`x-service-token`) 검증 인터셉터."""

    def __init__(self, expected_token: str) -> None:
        self._expected_token = expected_token.strip()

    def intercept_service(
        self,
        continuation: Callable[[grpc.HandlerCallDetails], Any],
        handler_call_details: grpc.HandlerCallDetails,
    ) -> Any:
        if not self._expected_token or handler_call_details.method in _HEALTH_METHODS:
            return continuation(handler_call_details)

        metadata = dict(handler_call_details.invocation_metadata or ())
        presented = str(metadata.get("x-service-token", "")).strip()
        if not presented or not hmac.compare_digest(presented, self._expected_token):
            def _deny(_request: Any, context: grpc.ServicerContext) -> None:
                context.abort(grpc.StatusCode.UNAUTHENTICATED, "유효한 내부 서비스 토큰(x-service-token)이 필요합니다.")

            return grpc.unary_unary_rpc_method_handler(_deny)
        return continuation(handler_call_details)


def _abort_with_core_error(context: grpc.ServicerContext, exc: DocumentCoreError) -> None:
    context.set_trailing_metadata(
        (
            ("x-error-code", exc.error_code),
            ("x-error-category", exc.category.value),
            ("x-failed-stage", exc.stage),
        )
    )
    context.abort(map_core_error_to_grpc_status(exc), exc.message)


class DocumentEngineServicer(pb2_grpc.DocumentEngineServiceServicer):  # ---- 3
    """`coralstay.document.v1.DocumentEngineService` gRPC 구현체."""

    def __init__(
        self,
        pipeline: DocumentPipeline | None = None,
        *,
        allow_unsafe_pdf_override: bool = False,
    ) -> None:
        self._pipeline = pipeline or DocumentPipeline()
        self._allow_unsafe_pdf_override = allow_unsafe_pdf_override

    def InspectPdf(  # noqa: N802
        self,
        request: pb2.InspectPdfRequest,
        context: grpc.ServicerContext,
    ) -> pb2.InspectPdfResponse:
        """PDF 프레이밍·크기·위험 태그를 파싱 전 검사해 구조화 응답을 반환한다."""
        if not request.pdf_bytes:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "pdf_bytes는 비어 있을 수 없습니다.")
        with tempfile.TemporaryDirectory(prefix="grpc_inspect_") as tmp_dir:
            pdf_path = Path(tmp_dir) / "input.pdf"
            pdf_path.write_bytes(request.pdf_bytes)
            max_bytes = request.max_file_bytes if request.max_file_bytes >= 1024 else 100 * 1024 * 1024
            opts = DocumentProcessingOptions(
                max_file_bytes=max_bytes,
                reject_dangerous_pdf=request.reject_dangerous_pdf,
            )
            try:
                preflight = run_pdf_preflight(pdf_path, opts)
            except DocumentCoreError as exc:
                return pb2.InspectPdfResponse(
                    safe=False,
                    valid_header=b"%PDF-" in request.pdf_bytes[:1024],
                    valid_eof=b"%%EOF" in request.pdf_bytes[-65536:],
                    size_bytes=len(request.pdf_bytes),
                    error_code=exc.error_code,
                    error_message=exc.message,
                )
            return pb2.InspectPdfResponse(
                safe=True,
                valid_header=preflight.valid_header,
                valid_eof=preflight.valid_eof,
                sha256=preflight.sha256,
                size_bytes=preflight.file_size_bytes,
                dangerous_tags=list(preflight.dangerous_tags),
            )

    def _build_processing_options(self, request: pb2.ProcessDocumentRequest) -> DocumentProcessingOptions:
        """Protobuf 요청 메시지를 도메인 불변 DocumentProcessingOptions로 변환한다."""
        formats = tuple(
            _PROTO_TO_FORMAT[item] for item in request.output_formats if item in _PROTO_TO_FORMAT
        ) or (OutputFormat.PORTABLE_MARKDOWN,)
        reject_dangerous = True if not self._allow_unsafe_pdf_override else request.reject_dangerous_pdf
        return DocumentProcessingOptions(
            extractor=_PROTO_TO_EXTRACTOR.get(request.extractor, ExtractorBackend.PYMUPDF),
            vlm_backend=_PROTO_TO_VLM.get(request.vlm_backend, VlmBackend.NONE),
            output_formats=formats,
            reject_dangerous_pdf=reject_dangerous,
            max_pages=request.max_pages if request.max_pages > 0 else 500,
        )

    @staticmethod
    def _build_process_response(output: Any) -> pb2.ProcessDocumentResponse:
        """코어 파이프라인 정본 출력을 Protobuf 응답 메시지로 직렬화한다."""
        pmd_text = render_portable_markdown(output.document)
        pmd_report = validate_portable_markdown(pmd_text)
        generated_ts = Timestamp()
        generated_ts.FromDatetime(output.document.generated_at_utc)
        return pb2.ProcessDocumentResponse(
            job_id=output.document.job_id,
            engine_version=output.document.engine_version,
            source_sha256=output.document.source_sha256,
            page_count=output.document.page_count,
            pages_passed=sum(1 for page in output.document.pages if page.quality.passed),
            portable_markdown=pmd_text,
            portable_markdown_valid=pmd_report.valid,
            pages=[
                pb2.PageQuality(
                    page_number=page.quality.page_number,
                    passed=page.quality.passed,
                    failed_rules=list(page.quality.failed_rules),
                    reading_order_nid=page.quality.reading_order_nid,
                    latency_ms=page.quality.latency_ms,
                )
                for page in output.document.pages
            ],
            generated_at=generated_ts,
        )

    def ProcessDocument(  # noqa: N802
        self,
        request: pb2.ProcessDocumentRequest,
        context: grpc.ServicerContext,
    ) -> pb2.ProcessDocumentResponse:
        """PDF 바이트를 문서 코어 파이프라인으로 처리해 포터블 마크다운 및 페이지 품질을 반환한다."""
        if not request.pdf_bytes:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "pdf_bytes는 비어 있을 수 없습니다.")
        options = self._build_processing_options(request)
        with tempfile.TemporaryDirectory(prefix="grpc_process_") as tmp_dir:
            pdf_path = Path(tmp_dir) / "input.pdf"
            pdf_path.write_bytes(request.pdf_bytes)
            try:
                output = self._pipeline.process(
                    pdf_path,
                    job_id=request.job_id or "grpc_job",
                    options=options,
                    source_filename=request.source_filename or "document.pdf",
                )
            except DocumentCoreError as exc:
                _LOG.warning("grpc_process_failed", job_id=request.job_id, error_code=exc.error_code)
                _abort_with_core_error(context, exc)
                raise  # pragma: no cover
        return self._build_process_response(output)


_MAX_GRPC_MESSAGE_BYTES = 100 * 1024 * 1024


def create_grpc_server(
    *,
    bind_addr: str = "127.0.0.1:0",
    internal_service_token: str = "",
    max_workers: int = 4,
    pipeline: DocumentPipeline | None = None,
    allow_unsafe_pdf_override: bool = False,
) -> tuple[grpc.Server, int]:
    """DocumentEngineService와 표준 grpc.health.v1.Health가 등록된 gRPC 서버를 생성해 반환한다."""
    interceptors: list[grpc.ServerInterceptor] = []
    if internal_service_token:
        interceptors.append(ServiceTokenAuthInterceptor(internal_service_token))
    server = grpc.server(
        futures.ThreadPoolExecutor(max_workers=max_workers),
        interceptors=interceptors,
        options=[
            ("grpc.max_receive_message_length", _MAX_GRPC_MESSAGE_BYTES),
            ("grpc.max_send_message_length", _MAX_GRPC_MESSAGE_BYTES),
        ],
    )
    pb2_grpc.add_DocumentEngineServiceServicer_to_server(
        DocumentEngineServicer(pipeline=pipeline, allow_unsafe_pdf_override=allow_unsafe_pdf_override),
        server,
    )

    health_servicer = health.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(health_servicer, server)
    health_servicer.set("", health_pb2.HealthCheckResponse.SERVING)
    health_servicer.set(DOCUMENT_ENGINE_SERVICE_NAME, health_pb2.HealthCheckResponse.SERVING)

    bound_port = server.add_insecure_port(bind_addr)
    return server, bound_port


def main() -> int:
    """PlatformSettings 기반으로 내부 DocumentEngineService gRPC 서버를 기동한다."""
    from media_platform.observability import configure_logging
    from media_platform.settings import get_settings

    settings = get_settings()
    configure_logging(service_name=f"{settings.service_name}-grpc", log_level=settings.log_level)
    server, port = create_grpc_server(
        bind_addr=settings.grpc_listen_addr,
        internal_service_token=settings.internal_service_token,
        allow_unsafe_pdf_override=settings.allow_unsafe_pdf_override,
    )
    server.start()
    _LOG.info("grpc_engine_started", bind_addr=settings.grpc_listen_addr, port=port)
    try:
        server.wait_for_termination()
    except KeyboardInterrupt:
        server.stop(grace=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


# ======== 노트 ========
# 1 Google AIP-193 & gRPC 표준 상태 코드 매핑
#   설명: 보안 차단은 PERMISSION_DENIED, 일시 과부하는 RESOURCE_EXHAUSTED/UNAVAILABLE, 입력 오류는 INVALID_ARGUMENT로 일관 매핑한다.
# 2 시스템 간 제로 트러스트 인증 분리
#   설명: 외부 클라이언트 키가 아니라 내부 서비스 전용 x-service-token을 상수 시간 검증하며 grpc.health.v1 프로브만 예외 허용한다.
# 3 gRPC HTTP/2 내부 RPC 경계
#   설명: 대용량 비동기 배치는 RabbitMQ/Celery가, 저지연 동기 검사·엔진 호출은 gRPC over HTTP/2가 담당한다.
