# ---
# title: gateway_presenters
# description: 도큐먼트 작업 ORM 행을 리처드슨 Level 3(HATEOAS·RFC 8288 Link·RFC 9110 ETag) 응답 스키마로 변환하는 프레젠터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 라우터 파일에 응답 DTO·하이퍼미디어 링크 조립·HTTP 캐시 헤더 설정이 섞이면 핸들러가 길어져 읽기 어렵다.
#   순수 표현 계층(document_presenters.py)으로 분리해 라우터는 HTTP 입력 검증과 유스케이스 호출에만 집중하도록 만든다.
# [동작] DocumentJobRow를 DocumentJobResponse·DocumentJobListResponse 및 RFC 8288 Link 헤더로 변환한다.
# [확인] gateway-fastapi/tests/test_documents_api_slice.py 및 tests/contract에서 검증한다.
# [한계] 데이터베이스 쓰기나 스토리지 접근은 수행하지 않고 조회된 ORM 행과 저장소 포트로만 표현을 생성한다.
"""도큐먼트 HTTP 응답 스키마 및 리처드슨 Level 3 하이퍼미디어 프레젠터."""
from __future__ import annotations

from datetime import datetime

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import inspect as sa_inspect

from gateway_fastapi.http_standards import (
    HypermediaLink,
    format_http_date,
    format_link_header,
)
from media_contracts.document.v1 import DocumentJobState, OutputFormat
from media_platform.db.models import DocumentJobRow
from media_platform.db.repository import DocumentJobRepository

__all__ = [
    "ARTIFACT_CONTENT_TYPES",
    "AdminAuditLogItem",
    "AdminAuditLogListResponse",
    "ArtifactDownloadMeta",
    "DocumentJobListResponse",
    "DocumentJobResponse",
    "build_collection_links",
    "build_job_hypermedia",
    "present_job_response",
]

ARTIFACT_CONTENT_TYPES: dict[OutputFormat, tuple[str, str]] = {
    OutputFormat.PORTABLE_MARKDOWN: ("text/markdown; charset=utf-8", "document.pmd.md"),
    OutputFormat.JSON: ("application/json; charset=utf-8", "document.json"),
    OutputFormat.CHUNKS: ("application/x-ndjson; charset=utf-8", "chunks.jsonl"),
    OutputFormat.REPORT: ("application/json; charset=utf-8", "report.json"),
}


class ArtifactDownloadMeta(BaseModel):
    """다운로드 가능한 정본 산출물 가용 여부 요약."""

    model_config = ConfigDict(frozen=True)

    portable_markdown: bool = False
    json_document: bool = False
    chunks: bool = False
    report: bool = False


class DocumentJobResponse(BaseModel):
    """도큐먼트 작업 상태·품질·지연·산출물·실패번들·HATEOAS 링크 응답 스키마."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    trace_id: str
    state: DocumentJobState
    etag: str
    source_filename: str
    source_sha256: str
    source_size_bytes: int
    extractor: str
    vlm_backend: str
    page_count: int | None = None
    pages_passed: int | None = None
    attempt_count: int = 0
    artifacts: ArtifactDownloadMeta
    has_repro_bundle: bool = False
    repro_replay_command: str | None = None
    error_category: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    queue_wait_ms: float | None = None
    total_duration_ms: float | None = None
    peak_rss_mb: float | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    links: dict[str, HypermediaLink] = Field(default_factory=dict)


class DocumentJobListResponse(BaseModel):
    """작업 목록 페이지네이션 및 하이퍼미디어 링크 응답 스키마."""

    model_config = ConfigDict(frozen=True)

    items: list[DocumentJobResponse] = Field(default_factory=list)
    count: int
    total_count: int
    limit: int
    offset: int
    links: dict[str, HypermediaLink] = Field(default_factory=dict)


class AdminAuditLogItem(BaseModel):
    """관리자 민감 작업 감사 로그 단건 스키마."""

    model_config = ConfigDict(frozen=True)

    id: int
    actor_principal: str
    action: str
    target_type: str
    target_id: str
    reason: str | None = None
    trace_id: str
    created_at: datetime


class AdminAuditLogListResponse(BaseModel):
    """관리자 감사 로그 목록 응답 스키마."""

    model_config = ConfigDict(frozen=True)

    items: list[AdminAuditLogItem] = Field(default_factory=list)
    count: int
    limit: int
    offset: int


def build_job_hypermedia(
    row: DocumentJobRow,
    *,
    has_repro: bool,
) -> tuple[dict[str, HypermediaLink], list[tuple[str, str, str | None]]]:
    """단일 작업의 JSON 본문 링크(`links`)와 RFC 8288 `Link` 헤더 튜플 목록을 조립한다."""
    base = f"/v1/documents/jobs/{row.job_id}"
    artifact_map = row.artifact_by_format()
    body_links: dict[str, HypermediaLink] = {
        "self": HypermediaLink(href=base, method="GET", type="application/json"),
        "collection": HypermediaLink(href="/v1/documents/jobs", method="GET", type="application/json"),
    }
    header_links: list[tuple[str, str, str | None]] = [
        (base, "self", "application/json"),
        ("/v1/documents/jobs", "collection", "application/json"),
    ]
    for fmt, (media_type, _) in ARTIFACT_CONTENT_TYPES.items():
        if fmt in artifact_map:
            href = f"{base}/artifacts/{fmt.value}"
            body_links[f"artifact_{fmt.value}"] = HypermediaLink(href=href, method="GET", type=media_type)
            header_links.append((href, "item", media_type))
    if has_repro:
        repro_href = f"{base}/repro-bundle"
        body_links["repro_bundle"] = HypermediaLink(href=repro_href, method="GET", type="application/gzip")
        header_links.append((repro_href, "describedby", "application/gzip"))
    if DocumentJobState(row.state) == DocumentJobState.DEAD_LETTER:
        redrive_href = f"{base}/redrive"
        body_links["redrive"] = HypermediaLink(href=redrive_href, method="POST", type="application/json")
        header_links.append((redrive_href, "edit", "application/json"))
    return body_links, header_links


def build_collection_links(
    *,
    state: DocumentJobState | None,
    limit: int,
    offset: int,
    total_count: int,
) -> tuple[dict[str, HypermediaLink], list[tuple[str, str, str | None]]]:
    """목록 응답용 `self`·`first`·`prev`·`next` 하이퍼미디어 링크를 조립한다."""
    def _page_url(target_offset: int) -> str:
        query = f"limit={limit}&offset={target_offset}"
        if state is not None:
            query = f"state={state.value}&{query}"
        return f"/v1/documents/jobs?{query}"

    self_href = _page_url(offset)
    first_href = _page_url(0)
    body: dict[str, HypermediaLink] = {
        "self": HypermediaLink(href=self_href, method="GET", type="application/json"),
        "first": HypermediaLink(href=first_href, method="GET", type="application/json"),
    }
    headers: list[tuple[str, str, str | None]] = [
        (self_href, "self", "application/json"),
        (first_href, "first", "application/json"),
    ]
    if offset > 0:
        prev_href = _page_url(max(0, offset - limit))
        body["prev"] = HypermediaLink(href=prev_href, method="GET", type="application/json")
        headers.append((prev_href, "prev", "application/json"))
    if offset + limit < total_count:
        next_href = _page_url(offset + limit)
        body["next"] = HypermediaLink(href=next_href, method="GET", type="application/json")
        headers.append((next_href, "next", "application/json"))
    return body, headers


def present_job_response(
    row: DocumentJobRow,
    repo: DocumentJobRepository,
    *,
    response: Response | None = None,
) -> DocumentJobResponse:
    """ORM 작업 행을 HTTP 응답 모델로 직렬화하고 선택적으로 ETag·Link 헤더를 기록한다."""
    if "repro_bundles" in sa_inspect(row).unloaded:
        repro = repo.get_latest_repro_bundle(row.job_id)
    else:
        repro = max(row.repro_bundles, key=lambda b: b.created_at, default=None)
    artifact_map = row.artifact_by_format()
    etag = row.compute_etag()
    body_links, header_links = build_job_hypermedia(row, has_repro=repro is not None)
    if response is not None:
        response.headers["ETag"] = etag
        response.headers["Last-Modified"] = format_http_date(row.updated_at)
        response.headers["Cache-Control"] = "private, no-cache"
        response.headers["Link"] = format_link_header(header_links)
    return DocumentJobResponse(
        job_id=row.job_id,
        trace_id=row.trace_id,
        state=DocumentJobState(row.state),
        etag=etag,
        source_filename=row.source_filename,
        source_sha256=row.source_sha256,
        source_size_bytes=row.source_size_bytes,
        extractor=row.extractor,
        vlm_backend=row.vlm_backend,
        page_count=row.page_count,
        pages_passed=row.pages_passed,
        attempt_count=row.attempt_count,
        artifacts=ArtifactDownloadMeta(
            portable_markdown=OutputFormat.PORTABLE_MARKDOWN in artifact_map,
            json_document=OutputFormat.JSON in artifact_map,
            chunks=OutputFormat.CHUNKS in artifact_map,
            report=OutputFormat.REPORT in artifact_map,
        ),
        has_repro_bundle=repro is not None,
        repro_replay_command=repro.replay_command if repro is not None else None,
        error_category=row.error_category,
        error_code=row.error_code,
        error_message=row.error_message,
        queue_wait_ms=row.queue_wait_ms,
        total_duration_ms=row.total_duration_ms,
        peak_rss_mb=row.peak_rss_mb,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        links=body_links,
    )
