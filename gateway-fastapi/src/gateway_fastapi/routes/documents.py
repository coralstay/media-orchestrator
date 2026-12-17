# ---
# title: gateway_documents_routes
# description: 리처드슨 Level 3(HATEOAS·Link)·조건부 GET(ETag/304)·If-Match(412)·RFC 9457·제로 트러스트 인증 준수 /v1/documents 라우터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-17'
# ---
# [왜] Roy Fielding REST 제약과 IETF RFC 9110·9111·9457·8288에 맞춰 상태 비저장 하이퍼미디어 탐색(Link/_links),
#   폴링 대역폭 절감(ETag + If-None-Match -> 304), 업데이트 손실 방지(If-Match -> 412),
#   멱등성 키 페이로드 충돌 감지(422), 역할 분리 인증(client vs admin)을 API 표준으로 구현한다.
#   참고: 『RESTful Web API』, 『모던 API 아키텍처 설계 전략』, RFC 9110, RFC 9111, RFC 9457, RFC 8288.
# [동작] FastAPI APIRouter로 /v1/documents/jobs 제출(202+Location)·조회(ETag/304)·목록(Link 페이지네이션)·
#   불변 산출물 다운로드(immutable+ETag/304)·실패번들·관리자 재투입(If-Match/412)을 처리한다.
# [확인] gateway-fastapi/tests/test_documents_api_slice.py 및 tests/contract/test_openapi_and_pmd_contract.py로 검증한다.
# [한계] OAuth 2.0 JWT 및 mTLS 종단은 앞단 에지 게이트웨이(deploy/edge/Caddyfile 또는 Cloud Run)와 연계한다.
"""도큐먼트 도메인 v1 RESTful HTTP 라우터(`/v1/documents`)."""
from __future__ import annotations

import hashlib
import json
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from gateway_fastapi.document_presenters import (
    ARTIFACT_CONTENT_TYPES,
    AdminAuditLogItem,
    AdminAuditLogListResponse,
    ArtifactDownloadMeta,
    DocumentJobListResponse,
    DocumentJobResponse,
    build_collection_links,
    present_job_response,
)
from gateway_fastapi.http_standards import (
    ProblemDetail,
    ProblemDetailError,
    enforce_api_auth,
    format_http_date,
    format_link_header,
    matches_if_none_match,
)
from gateway_fastapi.task_dispatcher import TaskDispatcherPort
from media_contracts.document.v1 import (
    DocumentJobState,
    DocumentProcessingOptions,
    ExtractorBackend,
    OutputFormat,
    VlmBackend,
)
from media_platform.db.models import DocumentJobRow
from media_platform.db.repository import (
    DocumentJobRepository,
    IdempotencyConflictError,
    IllegalStateTransitionError,
    NewDocumentJob,
    PreconditionFailedError,
)
from media_platform.observability import get_logger, get_metrics, new_trace_id
from media_platform.settings import DispatchMode, PlatformSettings
from media_platform.storage import StoragePort

__all__ = [
    "ArtifactDownloadMeta",
    "DocumentJobListResponse",
    "DocumentJobResponse",
    "GatewayContainer",
    "ProblemDetail",
    "get_container",
    "router",
]

router = APIRouter(prefix="/v1/documents", tags=["documents"])
_LOG = get_logger("gateway.documents")

_DEFAULT_OUTPUT_FORMATS: tuple[OutputFormat, ...] = (
    OutputFormat.PORTABLE_MARKDOWN,
    OutputFormat.JSON,
    OutputFormat.CHUNKS,
    OutputFormat.REPORT,
)
_SHARED_JOB_STATE_PREFIX = "jobs/state"


def _shared_job_state_key(job_id: str) -> str:
    return f"{_SHARED_JOB_STATE_PREFIX}/{job_id}.json"


def _write_shared_job_snapshot(
    container: GatewayContainer,
    row: DocumentJobRow,
    presented: DocumentJobResponse,
) -> None:
    """카나리 분할 중 타 리비전(/tmp SQLite 분리)에서도 작업을 조회·다운로드할 수 있게 공유 스토리지에 스냅샷을 남긴다(S08)."""
    try:
        repro = container.repo.get_latest_repro_bundle(row.job_id)
        artifact_meta = {
            fmt.value: {"storage_key": art.storage_key, "sha256": art.sha256}
            for fmt, art in row.artifact_by_format().items()
        }
        snapshot = {
            "job": presented.model_dump(mode="json"),
            "etag": row.compute_etag(),
            "updated_at": row.updated_at.isoformat(),
            "artifacts": artifact_meta,
            "repro_storage_key": repro.storage_key if repro is not None else None,
        }
        container.storage.put_bytes(
            _shared_job_state_key(row.job_id),
            json.dumps(snapshot, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
        )
    except Exception as exc:
        _LOG.warning("shared_job_snapshot_write_failed", job_id=row.job_id, error=str(exc))


def _load_shared_job_snapshot(storage: StoragePort, job_id: str) -> dict[str, Any] | None:
    """로컬 DB에 없는 작업을 공유 스토리지(GCS/Local)에서 조회한다(S08)."""
    try:
        raw = storage.get_bytes(_shared_job_state_key(job_id))
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except FileNotFoundError:
        return None
    except Exception as exc:
        _LOG.warning("shared_job_snapshot_read_failed", job_id=job_id, error=str(exc))
        return None


class GatewayContainer:
    """게이트웨이 의존성 컨테이너(운영 어댑터 또는 슬라이스 테스트 대역 주입)."""

    def __init__(
        self,
        *,
        settings: PlatformSettings,
        repo: DocumentJobRepository,
        storage: StoragePort,
        dispatcher: TaskDispatcherPort,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.storage = storage
        self.dispatcher = dispatcher


def get_container(request: Request) -> GatewayContainer:
    """FastAPI app.state에서 의존성 컨테이너를 조회한다."""
    container: GatewayContainer = request.app.state.container
    return container


def require_client_scope(
    request: Request,
    container: Annotated[GatewayContainer, Depends(get_container)],
) -> str:
    """일반 클라이언트 권한(문서 제출·조회·산출물 다운로드)을 검증한다."""
    return enforce_api_auth(request, container.settings, required_role="client")


def require_admin_scope(
    request: Request,
    container: Annotated[GatewayContainer, Depends(get_container)],
) -> str:
    """운영 관리자 권한(실패 격리 대기열 재투입 등 민감 상태 전이)을 검증한다."""
    return enforce_api_auth(request, container.settings, required_role="admin")


def _require_job_row(repo: DocumentJobRepository, job_id: str, trace_id: str) -> DocumentJobRow:
    """작업을 조회하고 없으면 RFC 9457 `404 Not Found`를 발생시킨다."""
    row = repo.get_job(job_id)
    if row is None:
        raise ProblemDetailError(
            status_code=status.HTTP_404_NOT_FOUND,
            title="Document Job Not Found",
            error_code="DOC_JOB_NOT_FOUND",
            detail=f"작업을 찾을 수 없습니다: {job_id}",
            trace_id=trace_id,
        )
    return row


def _sanitize_upload_filename(raw_name: str | None) -> str:
    candidate = unicodedata.normalize("NFC", Path(raw_name or "document.pdf").name.strip())
    cleaned = "".join(ch for ch in candidate if ch.isprintable() and ch not in {"/", "\\", "\x00"})
    return cleaned[:200] or "document.pdf"


async def _read_bounded_upload(upload: UploadFile, max_bytes: int, trace_id: str) -> bytes:  # ---- 1
    """256KiB 청크 단위로 용량 상한을 지키며 업로드 바이트를 읽고 PDF 매직 헤더를 확인한다."""
    chunks: list[bytes] = []
    total = 0
    try:
        while piece := await upload.read(256 * 1024):
            total += len(piece)
            if total > max_bytes:
                raise ProblemDetailError(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    title="Payload Too Large",
                    error_code="DOC_FILE_TOO_LARGE",
                    detail=f"업로드 용량이 허용 상한({max_bytes} 바이트)을 초과했습니다.",
                    trace_id=trace_id,
                )
            chunks.append(piece)
    finally:
        await upload.close()
    data = b"".join(chunks)
    if not data:
        raise ProblemDetailError(
            status_code=status.HTTP_400_BAD_REQUEST,
            title="Empty Upload",
            error_code="DOC_EMPTY_FILE",
            detail="빈 파일(0 바이트)은 업로드할 수 없습니다.",
            trace_id=trace_id,
        )
    if b"%PDF-" not in data[:1024]:
        raise ProblemDetailError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Invalid PDF Magic Header",
            error_code="DOC_INVALID_PDF_MAGIC",
            detail="PDF 매직 헤더(%PDF-)가 확인되지 않는 입력입니다.",
            trace_id=trace_id,
        )
    return data


def _parse_output_formats(raw_formats: str | None, trace_id: str) -> tuple[OutputFormat, ...]:
    if not raw_formats or not raw_formats.strip():
        return _DEFAULT_OUTPUT_FORMATS
    parsed: list[OutputFormat] = []
    for token in raw_formats.split(","):
        cleaned = token.strip().lower()
        if not cleaned:
            continue
        try:
            parsed.append(OutputFormat(cleaned))
        except ValueError as exc:
            raise ProblemDetailError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                title="Invalid Output Format",
                error_code="DOC_INVALID_OUTPUT_FORMAT",
                detail=f"지원하지 않는 출력 포맷입니다: {cleaned}",
                trace_id=trace_id,
            ) from exc
    if not parsed:
        raise ProblemDetailError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Empty Output Formats",
            error_code="DOC_EMPTY_OUTPUT_FORMATS",
            detail="output_formats는 최소 1개 이상 지정해야 합니다.",
            trace_id=trace_id,
        )
    return tuple(dict.fromkeys(parsed))


def _compute_idempotency_fingerprint(sha256: str, options: DocumentProcessingOptions) -> str:
    payload = f"{sha256}:{options.model_dump_json()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _normalize_idempotency_key(raw_key: str | None, trace_id: str) -> str | None:
    if raw_key is None:
        return None
    cleaned = raw_key.strip()
    if not cleaned or len(cleaned) > 128:
        raise ProblemDetailError(
            status_code=status.HTTP_400_BAD_REQUEST,
            title="Invalid Idempotency-Key",
            error_code="DOC_INVALID_IDEMPOTENCY_KEY",
            detail="Idempotency-Key는 1~128자여야 합니다.",
            trace_id=trace_id,
        )
    return cleaned


def _enqueue_or_raise_503(
    dispatcher: TaskDispatcherPort,
    *,
    job_id: str,
    trace_id: str,
    queue: str,
) -> None:
    """비동기 작업 큐 발행을 수행하고 브로커 장애 시 503 + Retry-After로 변환한다."""
    try:
        dispatcher.enqueue_document_job(job_id=job_id, trace_id=trace_id, queue=queue)
    except Exception as exc:
        _LOG.error("enqueue_failed", job_id=job_id, trace_id=trace_id, error=str(exc))
        raise ProblemDetailError(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            title="Message Broker Unavailable",
            error_code="BROKER_ENQUEUE_FAILED",
            detail="비동기 작업 큐 적재에 일시적으로 실패했습니다. 잠시 후 다시 시도하세요.",
            trace_id=trace_id,
            headers={"Retry-After": "5"},
        ) from exc


class SubmitDocumentForm:
    """도큐먼트 업로드 폼 매개변수 객체(FastAPI Depends 주입)."""

    def __init__(
        self,
        extractor: Annotated[ExtractorBackend, Form()] = ExtractorBackend.PYMUPDF,
        vlm_backend: Annotated[VlmBackend, Form()] = VlmBackend.NONE,
        output_formats: Annotated[str | None, Form()] = None,
        reject_dangerous_pdf: Annotated[bool, Form()] = True,
    ) -> None:
        self.extractor = extractor
        self.vlm_backend = vlm_backend
        self.output_formats = output_formats
        self.reject_dangerous_pdf = reject_dangerous_pdf


def _store_and_create_idempotent_job(
    *,
    container: GatewayContainer,
    raw_bytes: bytes,
    filename: str | None,
    form: SubmitDocumentForm,
    normalized_key: str | None,
    trace_id: str,
) -> tuple[DocumentJobRow, bool]:
    """원본 PDF를 콘텐츠 주소 지정 키에 저장하고 멱등성 충돌 검증과 함께 작업을 생성한다."""
    options = DocumentProcessingOptions(
        extractor=form.extractor,
        vlm_backend=form.vlm_backend,
        output_formats=_parse_output_formats(form.output_formats, trace_id),
        max_file_bytes=container.settings.max_upload_bytes,
        reject_dangerous_pdf=form.reject_dangerous_pdf,
    )
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    job_id = f"doc_{uuid.uuid4().hex[:16]}"
    input_key = f"documents/blobs/{sha256[:2]}/{sha256}.pdf"
    container.storage.put_bytes(input_key, raw_bytes, content_type="application/pdf")

    try:
        return container.repo.create_job_idempotent(
            NewDocumentJob(
                job_id=job_id,
                trace_id=trace_id,
                source_filename=_sanitize_upload_filename(filename),
                source_sha256=sha256,
                source_size_bytes=len(raw_bytes),
                input_storage_key=input_key,
                options=options,
                idempotency_key=normalized_key,
                idempotency_request_hash=_compute_idempotency_fingerprint(sha256, options),
                initial_state=DocumentJobState.QUEUED,
            )
        )
    except IdempotencyConflictError as exc:
        raise ProblemDetailError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            title="Idempotency Key Payload Mismatch",
            error_code="DOC_IDEMPOTENCY_PAYLOAD_MISMATCH",
            detail=str(exc),
            trace_id=trace_id,
        ) from exc


@router.post(
    "/jobs",
    response_model=DocumentJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="도큐먼트 처리 작업 제출 (202 Accepted + Location + Idempotency-Key)",
)
async def submit_document_job(  # ---- 2
    request: Request,
    response: Response,
    file: Annotated[UploadFile, File(description="처리할 PDF 문서 파일")],
    form: Annotated[SubmitDocumentForm, Depends()],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    principal: Annotated[str, Depends(require_client_scope)] = "anonymous",
    container: Annotated[GatewayContainer, Depends(get_container)] = ...,  # type: ignore[assignment]
) -> DocumentJobResponse:
    """PDF 문서를 검증·저장하고 멱등 등록 후 비동기 처리 큐에 적재한다."""
    trace_id = getattr(request.state, "trace_id", new_trace_id())
    response.headers["X-Trace-Id"] = trace_id
    is_admin_caller = principal == "admin" or principal.startswith("admin:")
    if not form.reject_dangerous_pdf and not container.settings.allow_unsafe_pdf_override and not is_admin_caller:
        raise ProblemDetailError(
            status_code=status.HTTP_403_FORBIDDEN,
            title="Security Policy Locked",
            error_code="DOC_UNSAFE_PDF_POLICY_LOCKED",
            detail="보안 정책상 위험 PDF 검사(reject_dangerous_pdf)는 비활성화할 수 없습니다.",
            trace_id=trace_id,
        )
    normalized_key = _normalize_idempotency_key(idempotency_key, trace_id)
    raw_bytes = await _read_bounded_upload(file, container.settings.max_upload_bytes, trace_id)

    persisted_row, created = _store_and_create_idempotent_job(
        container=container,
        raw_bytes=raw_bytes,
        filename=file.filename,
        form=form,
        normalized_key=normalized_key,
        trace_id=trace_id,
    )
    if not created:
        response.headers["X-Idempotent-Replay"] = "true"
        response.headers["Location"] = f"/v1/documents/jobs/{persisted_row.job_id}"
        return present_job_response(persisted_row, container.repo, response=response)

    job_id = persisted_row.job_id
    target_queue = "document.vlm" if form.vlm_backend != VlmBackend.NONE else "document.ingest"
    try:
        await run_in_threadpool(
            _enqueue_or_raise_503,
            container.dispatcher,
            job_id=job_id,
            trace_id=trace_id,
            queue=target_queue,
        )
    except ProblemDetailError:
        container.repo.delete_unstarted_job(job_id)
        raise
    get_metrics().jobs_submitted.labels(extractor=form.extractor.value, vlm_backend=form.vlm_backend.value).inc()
    _LOG.info("document_job_queued", job_id=job_id, trace_id=trace_id, queue=target_queue, bytes=len(raw_bytes))
    response.headers["Location"] = f"/v1/documents/jobs/{job_id}"
    latest_row = (
        container.repo.get_job(job_id) or persisted_row
        if container.settings.dispatch_mode == DispatchMode.INLINE
        else persisted_row
    )
    presented = present_job_response(latest_row, container.repo, response=response)
    _write_shared_job_snapshot(container, latest_row, presented)
    return presented


@router.get("/jobs", response_model=DocumentJobListResponse, summary="도큐먼트 작업 목록 조회 (RFC 8288 Link 페이지네이션)")
def list_document_jobs(
    response: Response,
    state: Annotated[DocumentJobState | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    _principal: Annotated[str, Depends(require_client_scope)] = "anonymous",
    container: Annotated[GatewayContainer, Depends(get_container)] = ...,  # type: ignore[assignment]
) -> DocumentJobListResponse:
    """상태 필터 및 RFC 8288 Link 페이지네이션으로 도큐먼트 작업 목록을 반환한다."""
    total_count = container.repo.count_jobs(state=state)
    rows = container.repo.list_jobs(state=state, limit=limit, offset=offset)
    items = [present_job_response(row, container.repo) for row in rows]
    body_links, header_links = build_collection_links(state=state, limit=limit, offset=offset, total_count=total_count)
    response.headers["Link"] = format_link_header(header_links)
    response.headers["Cache-Control"] = "private, no-cache"
    return DocumentJobListResponse(
        items=items,
        count=len(items),
        total_count=total_count,
        limit=limit,
        offset=offset,
        links=body_links,
    )


@router.get(
    "/jobs/{job_id}",
    response_model=DocumentJobResponse,
    summary="도큐먼트 작업 상세 조회 (RFC 9110 조건부 GET: ETag / If-None-Match -> 304)",
)
def get_document_job(
    job_id: str,
    request: Request,
    response: Response,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
    _principal: Annotated[str, Depends(require_client_scope)] = "anonymous",
    container: Annotated[GatewayContainer, Depends(get_container)] = ...,  # type: ignore[assignment]
) -> DocumentJobResponse | Response:
    """단일 작업 상태를 조회한다. `If-None-Match`가 현재 `ETag`와 일치하면 304 Not Modified를 반환한다."""
    row = container.repo.get_job(job_id)
    if row is None:
        snap = _load_shared_job_snapshot(container.storage, job_id)
        if snap is None:
            raise ProblemDetailError(
                status_code=status.HTTP_404_NOT_FOUND,
                title="Document Job Not Found",
                error_code="DOC_JOB_NOT_FOUND",
                detail=f"작업을 찾을 수 없습니다: {job_id}",
                trace_id=getattr(request.state, "trace_id", ""),
            )
        etag = str(snap.get("etag") or "")
        updated_raw = str(snap.get("updated_at") or "")
        last_mod = format_http_date(datetime.fromisoformat(updated_raw)) if updated_raw else ""
        if etag and matches_if_none_match(if_none_match, etag):
            hdrs = {"ETag": etag, "Cache-Control": "private, no-cache"}
            if last_mod:
                hdrs["Last-Modified"] = last_mod
            return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=hdrs)
        if etag:
            response.headers["ETag"] = etag
        if last_mod:
            response.headers["Last-Modified"] = last_mod
        response.headers["Cache-Control"] = "private, no-cache"
        return DocumentJobResponse.model_validate(snap["job"])
    etag = row.compute_etag()
    if matches_if_none_match(if_none_match, etag):
        return Response(
            status_code=status.HTTP_304_NOT_MODIFIED,
            headers={
                "ETag": etag,
                "Last-Modified": format_http_date(row.updated_at),
                "Cache-Control": "private, no-cache",
            },
        )
    presented = present_job_response(row, container.repo, response=response)
    _write_shared_job_snapshot(container, row, presented)
    return presented


@router.get(
    "/jobs/{job_id}/artifacts/{output_format}",
    summary="정본 산출물 다운로드 (RFC 9111 불변 캐시 + 강한 SHA-256 ETag / 304)",
)
def download_document_artifact(
    job_id: str,
    output_format: OutputFormat,
    request: Request,
    if_none_match: Annotated[str | None, Header(alias="If-None-Match")] = None,
    _principal: Annotated[str, Depends(require_client_scope)] = "anonymous",
    container: Annotated[GatewayContainer, Depends(get_container)] = ...,  # type: ignore[assignment]
) -> Response:
    """완료된 작업의 지정 포맷 산출물 바이트를 불변 캐시·강한 ETag 헤더와 함께 반환한다."""
    trace_id = getattr(request.state, "trace_id", "")
    row = container.repo.get_job(job_id)
    storage_key = ""
    sha256_hex = ""
    if row is not None:
        artifact = row.artifact_by_format().get(output_format)
        if artifact is not None:
            storage_key = artifact.storage_key
            sha256_hex = artifact.sha256
    else:
        snap = _load_shared_job_snapshot(container.storage, job_id)
        if snap is None:
            raise ProblemDetailError(
                status_code=status.HTTP_404_NOT_FOUND,
                title="Document Job Not Found",
                error_code="DOC_JOB_NOT_FOUND",
                detail=f"작업을 찾을 수 없습니다: {job_id}",
                trace_id=trace_id,
            )
        raw_artifacts = snap.get("artifacts")
        art_map: dict[str, Any] = raw_artifacts if isinstance(raw_artifacts, dict) else {}
        art_entry = art_map.get(output_format.value)
        if isinstance(art_entry, dict):
            storage_key = str(art_entry.get("storage_key") or "")
            sha256_hex = str(art_entry.get("sha256") or "")
    if not storage_key or not sha256_hex:
        raise ProblemDetailError(
            status_code=status.HTTP_404_NOT_FOUND,
            title="Artifact Not Ready",
            error_code="DOC_ARTIFACT_NOT_READY",
            detail=f"요청한 산출물({output_format.value})이 아직 생성되지 않았습니다.",
            trace_id=trace_id,
        )
    etag = f'"{sha256_hex}"'
    common_headers = {
        "ETag": etag,
        "Cache-Control": "private, max-age=31536000, immutable",
        "Link": format_link_header([(f"/v1/documents/jobs/{job_id}", "up", "application/json")]),
    }
    if matches_if_none_match(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=common_headers)

    try:
        data = container.storage.get_bytes(storage_key)
    except FileNotFoundError as exc:
        raise ProblemDetailError(
            status_code=status.HTTP_404_NOT_FOUND,
            title="Artifact Blob Missing",
            error_code="DOC_STORAGE_BLOB_MISSING",
            detail="산출물 객체가 스토리지에서 만료되었거나 존재하지 않습니다.",
            trace_id=trace_id,
        ) from exc
    media_type, filename = ARTIFACT_CONTENT_TYPES[output_format]
    common_headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return Response(content=data, media_type=media_type, headers=common_headers)


@router.get("/jobs/{job_id}/repro-bundle", summary="코어 팀 전달용 실패 재현 번들(.tar.gz) 다운로드")
def download_repro_bundle(
    job_id: str,
    request: Request,
    _principal: Annotated[str, Depends(require_client_scope)] = "anonymous",
    container: Annotated[GatewayContainer, Depends(get_container)] = ...,  # type: ignore[assignment]
) -> Response:
    """실패한 작업의 repro_bundle.tar.gz를 다운로드한다."""
    repro = container.repo.get_latest_repro_bundle(job_id)
    repro_storage_key = repro.storage_key if repro is not None else ""
    if not repro_storage_key:
        snap = _load_shared_job_snapshot(container.storage, job_id)
        if snap is not None and snap.get("repro_storage_key"):
            repro_storage_key = str(snap["repro_storage_key"])
    if not repro_storage_key:
        raise ProblemDetailError(
            status_code=status.HTTP_404_NOT_FOUND,
            title="Repro Bundle Not Found",
            error_code="DOC_REPRO_BUNDLE_NOT_FOUND",
            detail="이 작업에 대한 실패 재현 번들이 존재하지 않습니다.",
            trace_id=getattr(request.state, "trace_id", ""),
        )
    try:
        bundle_bytes = container.storage.get_bytes(repro_storage_key)
    except FileNotFoundError as exc:
        raise ProblemDetailError(
            status_code=status.HTTP_404_NOT_FOUND,
            title="Repro Bundle Blob Missing",
            error_code="DOC_STORAGE_BLOB_MISSING",
            detail="실패 재현 번들 객체가 스토리지에서 만료되었거나 존재하지 않습니다.",
            trace_id=getattr(request.state, "trace_id", ""),
        ) from exc
    return Response(
        content=bundle_bytes,
        media_type="application/gzip",
        headers={
            "Content-Disposition": f'attachment; filename="{job_id}_repro_bundle.tar.gz"',
            "Cache-Control": "private, no-store",
            "Link": format_link_header([(f"/v1/documents/jobs/{job_id}", "up", "application/json")]),
        },
    )


@router.post(
    "/jobs/{job_id}/redrive",
    response_model=DocumentJobResponse,
    summary="실패 격리 대기열 작업 수동 재투입 (관리자 권한 + 동일 트랜잭션 감사 로그 + If-Match)",
)
def redrive_dead_letter_job(
    job_id: str,
    request: Request,
    response: Response,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
    reason: Annotated[str | None, Query(max_length=500)] = None,
    principal: Annotated[str, Depends(require_admin_scope)] = "admin",
    container: Annotated[GatewayContainer, Depends(get_container)] = ...,  # type: ignore[assignment]
) -> DocumentJobResponse:
    """`dead_letter` 작업을 `queued`로 재투입하고 감사 로그를 같은 트랜잭션에 원자 기록한다."""
    trace_id = getattr(request.state, "trace_id", new_trace_id())
    _require_job_row(container.repo, job_id, trace_id)
    try:
        updated = container.repo.redrive_job_with_audit(
            job_id,
            actor_principal=principal,
            trace_id=trace_id,
            expected_etag=if_match,
            reason=reason,
        )
    except PreconditionFailedError as exc:
        raise ProblemDetailError(
            status_code=status.HTTP_412_PRECONDITION_FAILED,
            title="Precondition Failed",
            error_code="DOC_ETAG_PRECONDITION_FAILED",
            detail=str(exc),
            trace_id=trace_id,
        ) from exc
    except IllegalStateTransitionError as exc:
        raise ProblemDetailError(
            status_code=status.HTTP_409_CONFLICT,
            title="Invalid Job State Transition",
            error_code="DOC_REDRIVE_INVALID_STATE",
            detail=str(exc),
            trace_id=trace_id,
        ) from exc
    queue = "document.vlm" if updated.vlm_backend != VlmBackend.NONE.value else "document.ingest"
    _enqueue_or_raise_503(container.dispatcher, job_id=job_id, trace_id=trace_id, queue=queue)
    response.headers["Location"] = f"/v1/documents/jobs/{job_id}"
    return present_job_response(updated, container.repo, response=response)


@router.get(
    "/admin/audit-logs",
    response_model=AdminAuditLogListResponse,
    summary="관리자 민감 작업 감사 이력 조회 (관리자 권한 전용)",
)
def list_admin_audit_logs(
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    _principal: Annotated[str, Depends(require_admin_scope)] = "admin",
    container: Annotated[GatewayContainer, Depends(get_container)] = ...,  # type: ignore[assignment]
) -> AdminAuditLogListResponse:
    """최신순으로 기록된 관리자 감사 로그(재투입·좀비 회수·보존기간 정리)를 반환한다."""
    rows = container.repo.list_admin_audit_logs(limit=limit, offset=offset)
    items = [
        AdminAuditLogItem(
            id=row.id,
            actor_principal=row.actor_principal,
            action=row.action,
            target_type=row.target_type,
            target_id=row.target_id,
            reason=row.reason,
            trace_id=row.trace_id,
            created_at=row.created_at,
        )
        for row in rows
    ]
    return AdminAuditLogListResponse(items=items, count=len(items), limit=limit, offset=offset)


# ======== 노트 ========
# 1 청크 상한 업로드 읽기
#   설명: 256KiB 청크 단위로 읽어 상한 초과 시 RFC 9457 413 응답을 즉시 반환해 메모리 폭주(DoS)를 막는다.
#   관련: CWE-400, RFC 9110, RFC 9457
# 2 HTTP/3 0-RTT 안전 멱등성 + 202 Accepted + Location + 3NF 콘텐츠 중복 제거
#   설명: 동일 Idempotency-Key에 다른 PDF/옵션을 보내면 422로 차단하고(draft-ietf-httpapi-idempotency-key-header),
#   성공 시 202 Accepted + Location + Link 헤더로 비동기 리소스를 안내한다.
