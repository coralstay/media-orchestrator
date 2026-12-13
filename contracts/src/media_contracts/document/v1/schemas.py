# ---
# title: document_v1_schemas
# description: 도큐먼트 처리 파이프라인 v1 상태 머신·입력 옵션·정본 산출물·실패 재현 번들 Pydantic v2 스키마
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 게이트웨이·큐·워커·코어 엔진 경계에서 비정형 딕셔너리를 쓰면 필드 누락과 불법 상태 전이가 발생한다.
#   참고: 『도메인 주도 개발 시작하기』 Ch.1(밸류 타입·상태 전이), 『굳코드 배드코드』 Ch.3(불법 상태 표현 차단),
#   『모던 API 아키텍처 설계 전략』(버전 스키마), PEP 484 · PEP 604.
# [동작] 입력: 작업 옵션·페이지/단계 결과·오류 메타데이터 → 처리: 엄격한 타입·범위·상태 전이 검증 →
#   출력: JSON 직렬화 가능한 불변(frozen) Pydantic 모델 및 전이 가능 여부(bool).
# [확인] document-core/tests/test_document_core_pipeline.py에서 경계값·불법 전이·JSON 왕복을 검증한다.
# [한계] 바이너리 PDF 본체와 렌더링 이미지는 스토리지 키/경로로만 참조하며 JSON 스키마에 직접 싣지 않는다.
"""도큐먼트 처리 파이프라인 버전 1 공유 Pydantic 계약 스키마."""
from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DocumentJobState(StrEnum):  # ---- 1
    """도큐먼트 처리 작업의 명시적 생애주기 상태 열거형."""

    ACCEPTED = "accepted"
    PREFLIGHT = "preflight"
    QUEUED = "queued"
    EXTRACTING = "extracting"
    VLM_STAGE1 = "vlm_stage1"
    VLM_STAGE2 = "vlm_stage2"
    STRUCTURING = "structuring"
    SUCCEEDED = "succeeded"
    RETRYING = "retrying"
    DEAD_LETTER = "dead_letter"
    REJECTED = "rejected"


VALID_STATE_TRANSITIONS: Final[MappingProxyType[DocumentJobState, frozenset[DocumentJobState]]] = MappingProxyType(  # ---- 2
    {
        DocumentJobState.ACCEPTED: frozenset({DocumentJobState.PREFLIGHT, DocumentJobState.QUEUED, DocumentJobState.REJECTED}),
        DocumentJobState.PREFLIGHT: frozenset(
            {DocumentJobState.QUEUED, DocumentJobState.EXTRACTING, DocumentJobState.REJECTED, DocumentJobState.DEAD_LETTER}
        ),
        DocumentJobState.QUEUED: frozenset(
            {DocumentJobState.PREFLIGHT, DocumentJobState.EXTRACTING, DocumentJobState.RETRYING, DocumentJobState.DEAD_LETTER}
        ),
        DocumentJobState.EXTRACTING: frozenset(
            {
                DocumentJobState.VLM_STAGE1,
                DocumentJobState.STRUCTURING,
                DocumentJobState.RETRYING,
                DocumentJobState.DEAD_LETTER,
                DocumentJobState.REJECTED,
            }
        ),
        DocumentJobState.VLM_STAGE1: frozenset(
            {DocumentJobState.VLM_STAGE2, DocumentJobState.RETRYING, DocumentJobState.DEAD_LETTER}
        ),
        DocumentJobState.VLM_STAGE2: frozenset(
            {DocumentJobState.STRUCTURING, DocumentJobState.RETRYING, DocumentJobState.DEAD_LETTER}
        ),
        DocumentJobState.STRUCTURING: frozenset(
            {DocumentJobState.SUCCEEDED, DocumentJobState.RETRYING, DocumentJobState.DEAD_LETTER}
        ),
        DocumentJobState.RETRYING: frozenset(
            {
                DocumentJobState.QUEUED,
                DocumentJobState.PREFLIGHT,
                DocumentJobState.EXTRACTING,
                DocumentJobState.DEAD_LETTER,
            }
        ),
        DocumentJobState.SUCCEEDED: frozenset(),
        DocumentJobState.DEAD_LETTER: frozenset({DocumentJobState.QUEUED}),
        DocumentJobState.REJECTED: frozenset(),
    }
)


def can_transition(current: DocumentJobState, target: DocumentJobState) -> bool:
    """현재 작업 상태에서 대상 상태로의 전이가 상태 머신 규약상 허용되는지 반환한다."""
    return target in VALID_STATE_TRANSITIONS[current]


class OutputFormat(StrEnum):
    """문서 처리 완료 시 생성할 산출물 포맷 열거형."""

    PORTABLE_MARKDOWN = "portable_markdown"
    JSON = "json"
    CHUNKS = "chunks"
    REPORT = "report"


class ExtractorBackend(StrEnum):
    """1단계 PDF 페이지 추출·래스터화 엔진 선택 열거형."""

    PYMUPDF = "pymupdf"
    PYPDF = "pypdf"


class VlmBackend(StrEnum):
    """2단 비전 언어 모델 추론 백엔드 선택 열거형."""

    NONE = "none"
    VLLM = "vllm"
    GEMINI = "gemini"
    MOCK = "mock"


class ErrorCategory(StrEnum):
    """재시도·격리 정책 결정을 위한 표준 오류 분류 열거형."""

    TRANSIENT = "transient"
    PERMANENT = "permanent"
    SECURITY_BLOCKED = "security_blocked"


class DocumentProcessingOptions(BaseModel):  # ---- 3
    """단일 문서 처리 요청의 검증된 실행 옵션."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    extractor: ExtractorBackend = ExtractorBackend.PYMUPDF
    vlm_backend: VlmBackend = VlmBackend.NONE
    vlm_model: str = Field(default="Qwen/Qwen2.5-VL-7B-Instruct", min_length=1, max_length=200)
    output_formats: tuple[OutputFormat, ...] = (
        OutputFormat.PORTABLE_MARKDOWN,
        OutputFormat.JSON,
        OutputFormat.CHUNKS,
        OutputFormat.REPORT,
    )
    max_file_bytes: int = Field(default=100 * 1024 * 1024, ge=1024, le=512 * 1024 * 1024)
    max_pages: int = Field(default=500, ge=1, le=5000)
    render_dpi: int = Field(default=150, ge=72, le=300)
    max_rendered_pixels_per_page: int = Field(default=25_000_000, ge=250_000, le=100_000_000)
    reject_dangerous_pdf: bool = True
    reject_encrypted_pdf: bool = True
    enable_quality_gate: bool = True
    vlm_timeout_seconds: float = Field(default=60.0, gt=0.5, le=600.0)
    vlm_thinking_budget: int = Field(default=0, ge=0, le=8192)
    doc_language: str = Field(default="ko", min_length=2, max_length=16)
    page_range: tuple[int, int] | None = None

    @field_validator("output_formats")
    @classmethod
    def _validate_non_empty_formats(cls, value: tuple[OutputFormat, ...]) -> tuple[OutputFormat, ...]:
        if not value:
            raise ValueError("output_formats는 최소 1개 이상 지정해야 합니다.")
        return tuple(dict.fromkeys(value))

    @field_validator("page_range")
    @classmethod
    def _validate_page_range(cls, value: tuple[int, int] | None) -> tuple[int, int] | None:
        if value is None:
            return None
        start, end = value
        if start < 1 or end < start:
            raise ValueError("page_range는 (1 이상 시작 페이지, 시작 이상 끝 페이지)여야 합니다.")
        return (start, end)


class StageTelemetry(BaseModel):
    """파이프라인 개별 단계의 지연 시간과 실제 메모리 점유량 계측 기록."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stage: str = Field(min_length=1, max_length=64)
    duration_ms: float = Field(ge=0.0)
    peak_rss_mb: float = Field(ge=0.0)
    ok: bool = True
    detail: str = ""


class PageQualitySummary(BaseModel):
    """단일 페이지의 9대 자동 검증 규칙·읽기 순서·반복 환각 판정 요약."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    page_number: int = Field(ge=1)
    passed: bool
    failed_rules: tuple[str, ...] = ()
    repetition_loop: bool = False
    reading_order_nid: float = Field(default=1.0, ge=0.0, le=1.0)
    lexical_recall: float | None = Field(default=None, ge=0.0, le=1.0)
    numeric_recall: float | None = Field(default=None, ge=0.0, le=1.0)
    escalated: bool = False
    vlm_tokens: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0.0)


class CanonicalPage(BaseModel):
    """정본 문서 JSON 안의 단일 페이지 구조 표현."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    page_number: int = Field(ge=1)
    width_pt: float = Field(ge=0.0)
    height_pt: float = Field(ge=0.0)
    raw_text: str
    markdown: str
    has_images: bool = False
    quality: PageQualitySummary


class DocumentChunk(BaseModel):
    """검색 증강 생성 및 후속 데이터 파이프라인 투입용 장·절·문단 청크 단위."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chunk_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    source_sha256: str = Field(min_length=64, max_length=64)
    chapter_num: int = Field(ge=0)
    section_dir: str
    section_title: str
    page: int = Field(ge=1)
    line: int = Field(ge=1)
    title: str
    text: str
    tables: tuple[str, ...] = ()
    formulas: tuple[str, ...] = ()
    figures: tuple[str, ...] = ()
    code_blocks: tuple[tuple[str, str], ...] = ()


class CanonicalDocument(BaseModel):  # ---- 4
    """유료 상용 문서 처리 서비스의 정본 구조화 산출물 스키마(document.json)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = "document.v1"
    job_id: str = Field(min_length=1)
    engine_version: str = Field(min_length=1)
    source_filename: str = Field(min_length=1)
    source_sha256: str = Field(min_length=64, max_length=64)
    page_count: int = Field(ge=1)
    extractor: ExtractorBackend
    vlm_backend: VlmBackend
    generated_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    dangerous_tags_detected: tuple[str, ...] = ()
    markdown: str
    pages: tuple[CanonicalPage, ...]
    chunks: tuple[DocumentChunk, ...]
    stages: tuple[StageTelemetry, ...]


class FailureReproManifest(BaseModel):  # ---- 5
    """운영 실패 케이스를 코어 팀에 그대로 전달해 오프라인 재현하기 위한 매니페스트 스키마."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = "repro.v1"
    job_id: str = Field(min_length=1)
    trace_id: str = Field(default="", max_length=128)
    created_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    engine_version: str = Field(min_length=1)
    source_filename: str = Field(min_length=1)
    source_sha256: str = Field(default="", max_length=64)
    failed_stage: str = Field(min_length=1)
    failed_page: int | None = Field(default=None, ge=1)
    error_category: ErrorCategory
    error_code: str = Field(min_length=1)
    error_message: str = Field(min_length=1)
    stack_excerpt: str = ""
    options: DocumentProcessingOptions
    replay_command: str = Field(min_length=1)


# ======== 노트 ========
# 1 명시적 작업 상태 열거형
#   설명: 문자열 오타를 막고 데이터베이스·게이트웨이·워커가 동일한 11단계 작업 생애주기를 공유한다.
#   관련: docs/architecture/, 『도메인 주도 개발 시작하기』 Ch.1
# 2 상태 전이 허용 표
#   설명: 종단 상태(succeeded, rejected)에서의 역행 전이를 차단하고 dead_letter만 운영자 수동 재투입(queued)을 허용한다.
#   관련: 『굳코드 배드코드』 Ch.3
# 3 방어적 입력 옵션 경계
#   설명: 파일 크기·페이지 수·픽셀 폭탄 상한을 모델 생성 시점에 검증해 워커 메모리 부족을 사전 차단한다.
#   관련: CWE-400, CWE-409
# 4 상용 정본 산출물 스키마
#   설명: 마크다운(사람·언어모델), 구조화 JSON(시스템 연동), 청크(검색 증강 생성), 품질 텔레메트리를 단일 모델에서 파생한다.
# 5 실패 재현 번들 매니페스트
#   설명: 장애 발생 시점의 옵션·엔진 버전·오류 분류·스택 요약·재현 명령을 고정 규격으로 기록해 코어 팀 전달 마찰을 없앤다.
