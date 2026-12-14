# ---
# title: db_models
# description: 제3정규형(3NF) 엄격 준수 도큐먼트 처리 백엔드 SQLAlchemy 2.0 관계형 스키마(11개 정규화 테이블)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 1NF 위반(JSON 배열·반복 산출물 컬럼)과 3NF 이행적 종속성(source_sha256 -> size_bytes, error_code -> error_category)을
#   제거해 삽입·수정·삭제 이상을 막고, 보이스-코드·4정규형 이상으로 과도하게 분할하지 않고 3NF에서 명확히 선을 긋는다.
#   참고: 『SQL 안티패턴』, 『실용 SQL』, 『친절한 SQL 튜닝』, 『데이터 중심 어플리케이션 설계』 Ch.7.
# [동작] source_documents, error_catalog, document_jobs, document_job_requested_formats, document_artifacts,
#   document_pages, document_page_rule_failures, job_attempts, failure_repro_bundles, admin_audit_logs,
#   distributed_locks 11개 테이블 스키마를 정의한다.
# [확인] Alembic 마이그레이션, L3 슬라이스 테스트, L5 PostgreSQL 통합 테스트에서 외래키·유니크 제약·낙관적 잠금을 검증한다.
# [한계] 3NF 경계를 의도적으로 지키며 다치 종속(4NF) 분리나 이력 스냅샷 웨어하우스(6NF)는 도입하지 않는다.
"""도큐먼트 처리 백엔드 제3정규형(3NF) SQLAlchemy 2.0 관계형 스키마."""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from media_contracts.document.v1 import (
    DocumentProcessingOptions,
    ExtractorBackend,
    OutputFormat,
    VlmBackend,
)

__all__ = [
    "AdminAuditLogRow",
    "Base",
    "DistributedLockRow",
    "DocumentArtifactRow",
    "DocumentJobRequestedFormatRow",
    "DocumentJobRow",
    "DocumentPageRow",
    "DocumentPageRuleFailureRow",
    "ErrorCatalogRow",
    "FailureReproBundleRow",
    "JobAttemptRow",
    "SourceDocumentRow",
]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """모든 SQLAlchemy 2.0 선언적 테이블의 공통 기반 클래스."""


class SourceDocumentRow(Base):  # ---- 1
    """원본 PDF 콘텐츠 해시별 단일 저장소 메타데이터 테이블(3NF: sha256 -> size_bytes, storage_key)."""

    __tablename__ = "source_documents"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)


class ErrorCatalogRow(Base):  # ---- 2
    """도메인 오류 코드별 분류·재시도 가능 여부 마스터 테이블(3NF: error_code -> error_category)."""

    __tablename__ = "error_catalog"

    error_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    error_category: Mapped[str] = mapped_column(String(32), nullable=False)
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    default_http_status: Mapped[int] = mapped_column(
        Integer, nullable=False, default=500, server_default=text("500")
    )


class DocumentJobRow(Base):  # ---- 3
    """도큐먼트 처리 작업 마스터 테이블(원자 옵션 컬럼·낙관적 동시성 etag_version·3NF 준수)."""

    __tablename__ = "document_jobs"
    __table_args__ = (
        Index("ix_document_jobs_state_created", "state", "created_at"),
        Index("ix_document_jobs_state_updated", "state", "updated_at"),
        Index("ix_document_jobs_source_sha256", "source_sha256"),
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)
    idempotency_request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    state: Mapped[str] = mapped_column(String(32), nullable=False)
    etag_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))

    source_sha256: Mapped[str] = mapped_column(
        ForeignKey("source_documents.sha256", ondelete="RESTRICT"),
        nullable=False,
    )
    source_filename: Mapped[str] = mapped_column(String(512), nullable=False)

    # 1NF 원자 옵션 컬럼(비정규 JSON 컬럼 제거)
    extractor: Mapped[str] = mapped_column(String(32), nullable=False)
    vlm_backend: Mapped[str] = mapped_column(String(32), nullable=False)
    vlm_model: Mapped[str] = mapped_column(String(200), nullable=False, default="Qwen/Qwen2.5-VL-7B-Instruct")
    max_file_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=100 * 1024 * 1024)
    max_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    render_dpi: Mapped[int] = mapped_column(Integer, nullable=False, default=150)
    max_rendered_pixels_per_page: Mapped[int] = mapped_column(Integer, nullable=False, default=25_000_000)
    reject_dangerous_pdf: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    reject_encrypted_pdf: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    enable_quality_gate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    vlm_timeout_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=60.0)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False, default="0.2.0")

    error_code: Mapped[str | None] = mapped_column(
        ForeignKey("error_catalog.error_code", ondelete="RESTRICT"),
        nullable=True,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    queue_wait_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_rss_mb: Mapped[float | None] = mapped_column(Float, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utc_now, onupdate=_utc_now
    )

    source_document: Mapped[SourceDocumentRow] = relationship(lazy="selectin")
    error_entry: Mapped[ErrorCatalogRow | None] = relationship(lazy="selectin")
    requested_formats: Mapped[list[DocumentJobRequestedFormatRow]] = relationship(
        back_populates="job", cascade="all, delete-orphan", lazy="selectin"
    )
    artifacts: Mapped[list[DocumentArtifactRow]] = relationship(
        back_populates="job", cascade="all, delete-orphan", lazy="selectin"
    )
    pages: Mapped[list[DocumentPageRow]] = relationship(
        back_populates="job", cascade="all, delete-orphan", lazy="selectin"
    )
    attempts: Mapped[list[JobAttemptRow]] = relationship(
        back_populates="job", cascade="all, delete-orphan", lazy="selectin"
    )
    repro_bundles: Mapped[list[FailureReproBundleRow]] = relationship(
        back_populates="job", cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def source_size_bytes(self) -> int:
        return self.source_document.size_bytes

    @property
    def input_storage_key(self) -> str:
        return self.source_document.storage_key

    @property
    def error_category(self) -> str | None:
        return self.error_entry.error_category if self.error_entry is not None else None

    @property
    def attempt_count(self) -> int:
        return len(self.attempts)

    @property
    def page_count(self) -> int | None:
        return len(self.pages) if self.pages else None

    @property
    def pages_passed(self) -> int | None:
        return sum(1 for page in self.pages if page.passed) if self.pages else None

    def compute_etag(self) -> str:
        """RFC 9110 §8.8.3 강한 ETag(엔티티 태그)를 낙관적 버전과 상태로 결정론적 생성한다."""
        return f'"job-{self.job_id}-v{self.etag_version}-{self.state}"'

    def artifact_by_format(self) -> dict[OutputFormat, DocumentArtifactRow]:
        """출력 포맷별 정규화 산출물 행 매핑을 반환한다."""
        return {OutputFormat(item.output_format): item for item in self.artifacts}

    def to_processing_options(self) -> DocumentProcessingOptions:
        """3NF 원자 컬럼과 요청 포맷 자식 테이블로부터 DocumentProcessingOptions를 복원한다."""
        ordered_formats = tuple(OutputFormat(item.output_format) for item in self.requested_formats)
        return DocumentProcessingOptions(
            extractor=ExtractorBackend(self.extractor),
            vlm_backend=VlmBackend(self.vlm_backend),
            vlm_model=self.vlm_model,
            output_formats=ordered_formats or (OutputFormat.PORTABLE_MARKDOWN,),
            max_file_bytes=self.max_file_bytes,
            max_pages=self.max_pages,
            render_dpi=self.render_dpi,
            max_rendered_pixels_per_page=self.max_rendered_pixels_per_page,
            reject_dangerous_pdf=self.reject_dangerous_pdf,
            reject_encrypted_pdf=self.reject_encrypted_pdf,
            enable_quality_gate=self.enable_quality_gate,
            vlm_timeout_seconds=self.vlm_timeout_seconds,
        )


class DocumentJobRequestedFormatRow(Base):
    """작업별 요청 출력 포맷 1NF 정규화 테이블."""

    __tablename__ = "document_job_requested_formats"

    job_id: Mapped[str] = mapped_column(
        ForeignKey("document_jobs.job_id", ondelete="CASCADE"), primary_key=True
    )
    output_format: Mapped[str] = mapped_column(String(32), primary_key=True)

    job: Mapped[DocumentJobRow] = relationship(back_populates="requested_formats")


class DocumentArtifactRow(Base):  # ---- 4
    """작업별 생성 산출물(포터블 마크다운·JSON·청크·보고서) 1NF/3NF 정규화 테이블."""

    __tablename__ = "document_artifacts"
    __table_args__ = (UniqueConstraint("job_id", "output_format", name="uq_document_artifacts_job_format"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True
    )
    output_format: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    media_type: Mapped[str] = mapped_column(String(128), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)

    job: Mapped[DocumentJobRow] = relationship(back_populates="artifacts")


class DocumentPageRow(Base):
    """페이지별 품질 판정·읽기 순서·지연·토큰 기록 테이블."""

    __tablename__ = "document_pages"
    __table_args__ = (UniqueConstraint("job_id", "page_number", name="uq_document_pages_job_page"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    repetition_loop: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    reading_order_nid: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default=text("1.0"))
    escalated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    vlm_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default=text("0.0"))

    job: Mapped[DocumentJobRow] = relationship(back_populates="pages")
    rule_failures: Mapped[list[DocumentPageRuleFailureRow]] = relationship(
        back_populates="page", cascade="all, delete-orphan", lazy="selectin"
    )


class DocumentPageRuleFailureRow(Base):
    """페이지별 실패 규칙(R1~R9) 1NF 정규화 테이블(JSON 배열 컬럼 제거)."""

    __tablename__ = "document_page_rule_failures"

    page_id: Mapped[int] = mapped_column(
        ForeignKey("document_pages.id", ondelete="CASCADE"), primary_key=True
    )
    rule_code: Mapped[str] = mapped_column(String(64), primary_key=True)

    page: Mapped[DocumentPageRow] = relationship(back_populates="rule_failures")


class JobAttemptRow(Base):
    """워커 실행·재시도 시도별 감사 이력 테이블."""

    __tablename__ = "job_attempts"
    __table_args__ = (UniqueConstraint("job_id", "attempt_number", name="uq_job_attempts_job_num"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_hostname: Mapped[str] = mapped_column(String(256), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(
        ForeignKey("error_catalog.error_code", ondelete="RESTRICT"), nullable=True
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_rss_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    job: Mapped[DocumentJobRow] = relationship(back_populates="attempts")
    error_entry: Mapped[ErrorCatalogRow | None] = relationship(lazy="selectin")


class FailureReproBundleRow(Base):
    """운영 실패 케이스 재현 번들 색인 테이블(파생 replay_command·이행 error_category 제거)."""

    __tablename__ = "failure_repro_bundles"

    bundle_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True
    )
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)
    failed_stage: Mapped[str] = mapped_column(String(64), nullable=False)
    error_code: Mapped[str] = mapped_column(
        ForeignKey("error_catalog.error_code", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)

    job: Mapped[DocumentJobRow] = relationship(back_populates="repro_bundles")
    error_entry: Mapped[ErrorCatalogRow] = relationship(lazy="selectin")

    @property
    def replay_command(self) -> str:
        """번들 식별자로부터 코어 팀 재현 명령을 결정론적 파생한다(3NF 파생 컬럼 비저장)."""
        return f"doc-repro replay {self.job_id}_repro_bundle.tar.gz"


class AdminAuditLogRow(Base):  # ---- 5
    """관리자 민감 작업(재투입·좀비 회수·보존기간 정리) 감사 이력 테이블(대상 삭제 후에도 이력 보존)."""

    __tablename__ = "admin_audit_logs"
    __table_args__ = (
        Index("ix_admin_audit_logs_created", "created_at", "id"),
        Index("ix_admin_audit_logs_target", "target_type", "target_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_principal: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)


class DistributedLockRow(Base):  # ---- 6
    """다중 인스턴스 스케줄 유지보수 중복 실행 차단용 분산 잠금 테이블(ShedLock 패턴)."""

    __tablename__ = "distributed_locks"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    lock_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utc_now)
    locked_by: Mapped[str] = mapped_column(String(255), nullable=False)


# ======== 노트 ========
# 1 콘텐츠 주소 지정 원본 문서 분리(3NF)
#   설명: job_id -> source_sha256 -> (size_bytes, storage_key) 이행적 종속을 제거하고 동일 PDF 중복 저장을 방지한다.
# 2 오류 카탈로그 마스터 분리(3NF)
#   설명: error_code -> error_category 이행적 종속을 단일 참조 테이블로 분리해 3개 테이블의 분류 불일치를 원천 차단한다.
# 3 제3정규형 경계 준수 + 낙관적 동시성 버전
#   설명: 1NF(원자 컬럼)·2NF(완전 함수 종속)·3NF(이행 종속 제거)까지만 적용하고, etag_version으로 RFC 9110 If-Match 업데이트 손실을 방지한다.
# 4 산출물 수직 정규화(1NF/3NF)
#   설명: 4개 반복 컬럼(artifact_*_key) 대신 (job_id, output_format) 유니크 제약 행과 SHA-256을 저장해 강한 ETag 캐싱에 활용한다.
# 5 동일 트랜잭션 관리자 감사 로그
#   설명: 대상 작업이 보존기간 경과로 삭제되어도 누가 언제 어떤 사유로 조치했는지 남아야 하므로 target_id에 외래키를 걸지 않는다.
# 6 ShedLock 패턴 DB 분산 잠금
#   설명: 다중 워커·인스턴스에서 좀비 작업 회수나 보존기간 정리가 동시에 돌지 않도록 lock_until 기반 임대 잠금을 제공한다.
