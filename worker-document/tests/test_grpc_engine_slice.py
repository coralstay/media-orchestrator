# ---
# title: test_grpc_engine_slice
# description: coralstay.document.v1.DocumentEngineService·grpc.health.v1·시스템 간 토큰 인증 gRPC 루프백 L3 슬라이스 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 내부 시스템 간 gRPC(HTTP/2) 서비스가 실제 네트워크 소켓 위에서 Protocol Buffers v3 직렬화,
#   표준 grpc.health.v1 헬스 체크, x-service-token 제로 트러스트 인증 차단, Google AIP-193 상태 코드 매핑을
#   정확히 수행하는지 검증한다.
# [동작] 127.0.0.1 임시 포트로 gRPC 서버를 띄우고 실제 grpc.insecure_channel 클라이언트로 RPC를 호출한다.
# [확인] make test-slice (.venv/bin/pytest -m slice) 실행으로 검증한다.
# [한계] 프로덕션 mTLS 인증서 체인 검증은 배포 인프라(Envoy/Caddy/Cloud Run) 계층에서 수행한다.
"""DocumentEngineService gRPC HTTP/2 루프백 L3 슬라이스 테스트."""
from __future__ import annotations

import grpc
import pymupdf
import pytest
from grpc_health.v1 import health_pb2, health_pb2_grpc

from coralstay.document.v1 import document_engine_pb2 as pb2
from coralstay.document.v1 import document_engine_pb2_grpc as pb2_grpc
from document_core.pipeline.portable_markdown import validate_portable_markdown
from document_core.shared.errors import PermanentDocumentError, SecurityRejectedError, TransientDocumentError
from document_worker.grpc_server import (
    DOCUMENT_ENGINE_SERVICE_NAME,
    create_grpc_server,
    map_core_error_to_grpc_status,
)


def _sample_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), "Chapter 1. gRPC Engine\nPortable Markdown over HTTP/2 protobuf works 100 percent.", fontsize=11)
    data = bytes(doc.tobytes())
    doc.close()
    return data


@pytest.mark.unit
def test_grpc_status_code_mapping_matches_google_aip193() -> None:
    assert map_core_error_to_grpc_status(SecurityRejectedError("sec", error_code="DOC_SEC")) == grpc.StatusCode.PERMISSION_DENIED
    assert map_core_error_to_grpc_status(TransientDocumentError("429", error_code="VLLM_RATE_LIMITED")) == grpc.StatusCode.RESOURCE_EXHAUSTED
    assert map_core_error_to_grpc_status(TransientDocumentError("503", error_code="VLLM_DOWN")) == grpc.StatusCode.UNAVAILABLE
    assert map_core_error_to_grpc_status(PermanentDocumentError("bad", error_code="DOC_BAD")) == grpc.StatusCode.INVALID_ARGUMENT


@pytest.mark.slice
def test_grpc_engine_health_auth_inspect_and_process_over_http2_loopback() -> None:
    service_token = "internal-svc-secret-token"
    server, port = create_grpc_server(bind_addr="127.0.0.1:0", internal_service_token=service_token)
    server.start()
    try:
        with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
            # 1) 표준 grpc.health.v1.Health 프로브(인증 없이 SERVING 응답)
            health_stub = health_pb2_grpc.HealthStub(channel)
            h_res = health_stub.Check(health_pb2.HealthCheckRequest(service=DOCUMENT_ENGINE_SERVICE_NAME))
            assert h_res.status == health_pb2.HealthCheckResponse.SERVING

            stub = pb2_grpc.DocumentEngineServiceStub(channel)
            pdf_bytes = _sample_pdf_bytes()

            # 2) 내부 서비스 토큰 누락 시 UNAUTHENTICATED 차단
            with pytest.raises(grpc.RpcError) as unauth_exc:
                stub.InspectPdf(pb2.InspectPdfRequest(source_filename="a.pdf", pdf_bytes=pdf_bytes))
            assert unauth_exc.value.code() == grpc.StatusCode.UNAUTHENTICATED

            auth_meta = (("x-service-token", service_token), ("x-trace-id", "trace-grpc-1"))

            # 3) InspectPdf 정상 & 악성 PDF 검사
            ok_insp = stub.InspectPdf(
                pb2.InspectPdfRequest(
                    trace_id="trace-grpc-1",
                    source_filename="valid.pdf",
                    pdf_bytes=pdf_bytes,
                    reject_dangerous_pdf=True,
                ),
                metadata=auth_meta,
            )
            assert ok_insp.safe is True
            assert ok_insp.valid_header and ok_insp.valid_eof
            assert len(ok_insp.sha256) == 64

            evil_pdf = b"%PDF-1.7\n<< /S /Java#53cript >>\n%%EOF\n"
            bad_insp = stub.InspectPdf(
                pb2.InspectPdfRequest(source_filename="evil.pdf", pdf_bytes=evil_pdf, reject_dangerous_pdf=True),
                metadata=auth_meta,
            )
            assert bad_insp.safe is False
            assert bad_insp.error_code == "DOC_DANGEROUS_PDF_TAGS"

            # 4) ProcessDocument 정상 PDF -> 유효한 포터블 마크다운 반환
            proc_res = stub.ProcessDocument(
                pb2.ProcessDocumentRequest(
                    job_id="doc_grpc_ok",
                    trace_id="trace-grpc-1",
                    source_filename="valid.pdf",
                    pdf_bytes=pdf_bytes,
                    extractor=pb2.EXTRACTOR_BACKEND_PYMUPDF,
                    vlm_backend=pb2.VLM_BACKEND_NONE,
                    output_formats=[pb2.OUTPUT_FORMAT_PORTABLE_MARKDOWN],
                    reject_dangerous_pdf=True,
                ),
                metadata=auth_meta,
            )
            assert proc_res.job_id == "doc_grpc_ok"
            assert proc_res.page_count == 1
            assert proc_res.portable_markdown_valid is True
            assert validate_portable_markdown(proc_res.portable_markdown).valid
            assert proc_res.generated_at.seconds > 0

            # 5) ProcessDocument 악성 PDF -> PERMISSION_DENIED + trailing metadata(x-error-code)
            with pytest.raises(grpc.RpcError) as denied_exc:
                stub.ProcessDocument(
                    pb2.ProcessDocumentRequest(
                        job_id="doc_grpc_evil",
                        source_filename="evil.pdf",
                        pdf_bytes=evil_pdf,
                        reject_dangerous_pdf=True,
                    ),
                    metadata=auth_meta,
                )
            assert denied_exc.value.code() == grpc.StatusCode.PERMISSION_DENIED
            trailing = dict(denied_exc.value.trailing_metadata())
            assert trailing["x-error-code"] == "DOC_DANGEROUS_PDF_TAGS"
    finally:
        server.stop(grace=1)
