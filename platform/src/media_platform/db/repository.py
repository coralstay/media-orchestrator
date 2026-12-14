# ---
# title: db_repository
# description: 제3정규형(3NF)·SAVEPOINT 원자 업서트·원자적 멱등 생성·단일 트랜잭션 워커 선점·If-Match 낙관적 동시성 저장소
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 다중 클라이언트 동시 업로드(동일 PDF·동일 Idempotency-Key), 다중 관리자 동시 재투입(If-Match),
#   RabbitMQ 최소 1회 전달(at-least-once)에 의한 다중 워커 동일 job_id 동시 수신은
#   단순 SELECT-후-INSERT/UPDATE에서 UniqueViolation·고아 시도 행·업데이트 손실을 유발한다.
#   참고: 『데이터 중심 어플리케이션 설계』 Ch.7·11, RFC 9110 §13.1.1(If-Match).
# [동작] SAVEPOINT 기반 source_documents/error_catalog 업서트, create_job_idempotent(),
#   claim_job_for_execution()(상태 전이+시도 행 단일 트랜잭션 원자 선점), If-Match 행 잠금 전이를 제공한다.
# [확인] tests/concurrency/test_concurrency_hazards.py 및 tests/integration PostgreSQL 동시성 통합 테스트로 검증한다.
# [한계] SQLite 방언은 SELECT FOR UPDATE를 무시하므로 엔진별 쓰기 락과 WAL+busy_timeout으로 동시성을 보강하며,
#   다중 프로세스 행 잠금 경합은 PostgreSQL 통합 테스트에서 실측한다.
"""도큐먼트 처리 작업 제3정규형(3NF) 동시성 안전 관계형 저장소(Repository)."""
from __future__ import annotations

import contextlib
import threading
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from weakref import WeakKeyDictionary

from sqlalchemy import Engine, create_engine, event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from media_contracts.document.v1 import (
    DocumentJobState,
    DocumentProcessingOptions,
    ErrorCategory,
    OutputFormat,
    PageQualitySummary,
    can_transition,
)
from media_platform.db.models import (
    AdminAuditLogRow,
    Base,
    DocumentArtifactRow,
    DocumentJobRequestedFormatRow,
    DocumentJobRow,
    DocumentPageRow,
    DocumentPageRuleFailureRow,
    ErrorCatalogRow,
    FailureReproBundleRow,
    JobAttemptRow,
    SourceDocumentRow,
)

__all__ = [
    "ArtifactRecord",
    "DocumentJobRepository",
    "IdempotencyConflictError",
    "IllegalStateTransitionError",
    "JobClaimResult",
    "NewDocumentJob",
    "PreconditionFailedError",
    "create_db_engine",
    "create_session_factory",
]

_DEFAULT_HTTP_BY_CATEGORY: dict[ErrorCategory, int] = {
    ErrorCategory.SECURITY_BLOCKED: 422,
    ErrorCategory.PERMANENT: 422,
    ErrorCategory.TRANSIENT: 503,
}
_CLAIMABLE_STATES: frozenset[DocumentJobState] = frozenset({DocumentJobState.QUEUED, DocumentJobState.RETRYING})
_SQLITE_ENGINE_LOCKS: WeakKeyDictionary[Engine, threading.RLock] = WeakKeyDictionary()
_LOCK_REGISTRY_GUARD = threading.Lock()


@dataclass(frozen=True, slots=True)
class NewDocumentJob:
    """신규 도큐먼트 작업 생성에 필요한 매개변수 객체."""

    job_id: str
    trace_id: str
    source_filename: str
    source_sha256: str
    source_size_bytes: int
    input_storage_key: str
    options: DocumentProcessingOptions
    idempotency_key: str | None = None
    idempotency_request_hash: str | None = None
    initial_state: DocumentJobState = DocumentJobState.ACCEPTED


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    """3NF `document_artifacts` 테이블에 저장할 단일 산출물 메타데이터."""

    output_format: OutputFormat
    storage_key: str
    media_type: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class JobClaimResult:
    """워커 원자적 선점(`claim_job_for_execution`) 결과."""

    claimed: bool
    row: DocumentJobRow
    attempt_number: int = 0
    skip_reason: str = ""


class IllegalStateTransitionError(ValueError):
    """상태 머신 규약에서 금지된 상태 전이를 시도했을 때 발생시키는 오류."""


class PreconditionFailedError(ValueError):
    """RFC 9110 If-Match ETag 조건과 현재 리소스 버전이 불일치할 때 발생시키는 오류(HTTP 412)."""


class IdempotencyConflictError(ValueError):
    """동일 Idempotency-Key에 서로 다른 요청 페이로드 지문이 제출되었을 때 발생시키는 오류(HTTP 422)."""


def _configure_sqlite_connection(dbapi_conn: Any, _connection_record: Any) -> None:
    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def create_db_engine(database_url: str) -> Engine:
    """PostgreSQL/SQLite 연결 풀과 동시성 프라그마를 안전하게 구성한 SQLAlchemy 엔진을 반환한다."""
    if database_url.startswith("sqlite"):
        engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False, "timeout": 15.0},
            future=True,
        )
        event.listen(engine, "connect", _configure_sqlite_connection)
        return engine
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_timeout=15,
        pool_size=15,
        max_overflow=25,
        future=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """expire_on_commit=False로 분리 안전성을 확보한 세션 팩토리를 반환한다."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _sqlite_write_lock_for(engine: Engine | None) -> threading.RLock | None:
    if engine is None or engine.dialect.name != "sqlite":
        return None
    with _LOCK_REGISTRY_GUARD:
        lock = _SQLITE_ENGINE_LOCKS.get(engine)
        if lock is None:
            lock = threading.RLock()
            _SQLITE_ENGINE_LOCKS[engine] = lock
        return lock


def _ensure_source_document(  # ---- 1
    session: Session,
    *,
    sha256: str,
    size_bytes: int,
    storage_key: str,
) -> SourceDocumentRow:
    existing = session.get(SourceDocumentRow, sha256)
    if existing is not None:
        return existing
    try:
        with session.begin_nested():
            doc = SourceDocumentRow(sha256=sha256, size_bytes=size_bytes, storage_key=storage_key)
            session.add(doc)
            session.flush()
            return doc
    except IntegrityError:
        winner = session.get(SourceDocumentRow, sha256)
        if winner is None:  # pragma: no cover
            raise
        return winner


def _ensure_error_catalog(
    session: Session,
    *,
    error_code: str,
    error_category: ErrorCategory,
) -> ErrorCatalogRow:
    existing = session.get(ErrorCatalogRow, error_code)
    if existing is not None:
        return existing
    try:
        with session.begin_nested():
            entry = ErrorCatalogRow(
                error_code=error_code,
                error_category=error_category.value,
                retryable=error_category == ErrorCategory.TRANSIENT,
                default_http_status=_DEFAULT_HTTP_BY_CATEGORY[error_category],
            )
            session.add(entry)
            session.flush()
            return entry
    except IntegrityError:
        winner = session.get(ErrorCatalogRow, error_code)
        if winner is None:  # pragma: no cover
            raise
        return winner


def _etag_matches(expected_if_match: str, actual_etag: str) -> bool:
    cleaned = expected_if_match.strip()
    if cleaned == "*":
        return True
    candidates = [token.strip() for token in cleaned.split(",") if token.strip()]
    return any(token == actual_etag or token.removeprefix("W/") == actual_etag for token in candidates)


def _build_job_row(new_job: NewDocumentJob) -> DocumentJobRow:
    opts = new_job.options
    return DocumentJobRow(
        job_id=new_job.job_id,
        trace_id=new_job.trace_id,
        idempotency_key=new_job.idempotency_key,
        idempotency_request_hash=new_job.idempotency_request_hash,
        state=new_job.initial_state.value,
        etag_version=1,
        source_sha256=new_job.source_sha256,
        source_filename=new_job.source_filename,
        extractor=opts.extractor.value,
        vlm_backend=opts.vlm_backend.value,
        vlm_model=opts.vlm_model,
        max_file_bytes=opts.max_file_bytes,
        max_pages=opts.max_pages,
        render_dpi=opts.render_dpi,
        max_rendered_pixels_per_page=opts.max_rendered_pixels_per_page,
        reject_dangerous_pdf=opts.reject_dangerous_pdf,
        reject_encrypted_pdf=opts.reject_encrypted_pdf,
        enable_quality_gate=opts.enable_quality_gate,
        vlm_timeout_seconds=opts.vlm_timeout_seconds,
    )


class DocumentJobRepository:  # ---- 2
    """제3정규형(3NF) 동시성 안전 도큐먼트 작업 상태 머신·산출물·실패번들 저장소."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._engine: Engine | None = session_factory.kw.get("bind")

    @contextlib.contextmanager
    def _write_guard(self) -> Iterator[None]:
        lock = _sqlite_write_lock_for(self._engine)
        if lock is None:
            yield
            return
        with lock:
            yield

    def ensure_schema(self) -> None:
        """개발·단위 테스트용 스키마 자동 생성(운영 PostgreSQL은 Alembic 사용)."""
        if self._engine is not None:
            with self._write_guard():
                Base.metadata.create_all(bind=self._engine)

    def dispose(self) -> None:
        """연결 풀의 SQLite/PostgreSQL 엔진 커넥션을 명시적으로 해제한다."""
        if self._engine is not None:
            self._engine.dispose()

    def delete_unstarted_job(self, job_id: str) -> bool:
        """브로커 발행 실패 시 아직 워커가 선점하지 않은 신규 작업을 보상 삭제한다."""
        with self._write_guard(), self._session_factory() as session:
            row = session.get(DocumentJobRow, job_id)
            if row is None or row.state not in {DocumentJobState.ACCEPTED.value, DocumentJobState.QUEUED.value}:
                return False
            session.delete(row)
            session.commit()
            return True

    def healthcheck(self) -> bool:
        """데이터베이스 연결 풀 가용성을 `SELECT 1`로 확인한다."""
        try:
            with self._session_factory() as session:
                session.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    def get_by_idempotency_key(self, idempotency_key: str) -> DocumentJobRow | None:
        """멱등성 키에 대응하는 기존 작업 행을 조회한다."""
        with self._session_factory() as session:
            stmt = select(DocumentJobRow).where(DocumentJobRow.idempotency_key == idempotency_key)
            return session.scalar(stmt)

    def get_job(self, job_id: str) -> DocumentJobRow | None:
        """작업 ID로 마스터 행과 3NF 자식 관계를 조회한다."""
        with self._session_factory() as session:
            return session.get(DocumentJobRow, job_id)

    def count_jobs(self, *, state: DocumentJobState | None = None) -> int:
        """RFC 8288 페이지네이션 링크 계산용 총 작업 건수를 반환한다."""
        with self._session_factory() as session:
            stmt = select(func.count(DocumentJobRow.job_id))
            if state is not None:
                stmt = stmt.where(DocumentJobRow.state == state.value)
            return int(session.scalar(stmt) or 0)

    def list_jobs(
        self,
        *,
        state: DocumentJobState | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[DocumentJobRow]:
        """최신 순으로 작업 목록을 페이지네이션 조회한다."""
        with self._session_factory() as session:
            stmt = select(DocumentJobRow).order_by(DocumentJobRow.created_at.desc()).limit(limit).offset(offset)
            if state is not None:
                stmt = stmt.where(DocumentJobRow.state == state.value)
            return list(session.scalars(stmt).all())

    def get_latest_repro_bundle(self, job_id: str) -> FailureReproBundleRow | None:
        """특정 작업의 가장 최근 실패 재현 번들 레코드를 반환한다."""
        with self._session_factory() as session:
            stmt = (
                select(FailureReproBundleRow)
                .where(FailureReproBundleRow.job_id == job_id)
                .order_by(FailureReproBundleRow.created_at.desc())
                .limit(1)
            )
            return session.scalar(stmt)

    def create_job(self, new_job: NewDocumentJob) -> DocumentJobRow:
        """신규 작업과 3NF 원본 문서·요청 포맷 자식 행을 단일 트랜잭션으로 커밋한다."""
        row, _ = self.create_job_idempotent(new_job)
        return row

    def create_job_idempotent(self, new_job: NewDocumentJob) -> tuple[DocumentJobRow, bool]:  # ---- 3
        """동시 동일 Idempotency-Key 경합을 IntegrityError 없이 원자적으로 처리해 `(row, created)`를 반환한다."""
        with self._write_guard():
            try:
                with self._session_factory() as session:
                    _ensure_source_document(
                        session,
                        sha256=new_job.source_sha256,
                        size_bytes=new_job.source_size_bytes,
                        storage_key=new_job.input_storage_key,
                    )
                    row = _build_job_row(new_job)
                    session.add(row)
                    session.flush()
                    for fmt in dict.fromkeys(new_job.options.output_formats):
                        session.add(DocumentJobRequestedFormatRow(job_id=new_job.job_id, output_format=fmt.value))
                    session.commit()
                    session.expire_all()
                    loaded = session.get(DocumentJobRow, new_job.job_id)
                    if loaded is None:  # pragma: no cover
                        raise KeyError(new_job.job_id)
                    return loaded, True
            except IntegrityError:
                if not new_job.idempotency_key:
                    raise
                winner = self.get_by_idempotency_key(new_job.idempotency_key)
                if winner is None:  # pragma: no cover
                    raise
                if (
                    new_job.idempotency_request_hash
                    and winner.idempotency_request_hash
                    and winner.idempotency_request_hash != new_job.idempotency_request_hash
                ):
                    raise IdempotencyConflictError(
                        "동일한 Idempotency-Key를 서로 다른 PDF 또는 처리 옵션으로 재사용할 수 없습니다."
                    ) from None
                return winner, False

    def claim_job_for_execution(self, job_id: str, *, worker_hostname: str) -> JobClaimResult:  # ---- 4
        """단일 행 잠금 트랜잭션에서 실행 가능 상태(`queued`/`retrying`)를 선점하고 시도 행을 원자 생성한다."""
        with self._write_guard(), self._session_factory() as session:
            stmt = select(DocumentJobRow).where(DocumentJobRow.job_id == job_id).with_for_update()
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"작업을 찾을 수 없습니다: {job_id}")
            current = DocumentJobState(row.state)
            if current not in _CLAIMABLE_STATES:
                reason = "already_terminal" if current in {
                    DocumentJobState.SUCCEEDED,
                    DocumentJobState.REJECTED,
                    DocumentJobState.DEAD_LETTER,
                } else "already_in_progress"
                return JobClaimResult(claimed=False, row=row, skip_reason=reason)

            max_attempt = session.scalar(
                select(func.coalesce(func.max(JobAttemptRow.attempt_number), 0)).where(JobAttemptRow.job_id == job_id)
            )
            attempt_no = int(max_attempt or 0) + 1
            now = datetime.now(UTC)
            row.state = DocumentJobState.EXTRACTING.value
            row.etag_version += 1
            if row.started_at is None:
                row.started_at = now
                created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
                row.queue_wait_ms = round((now - created).total_seconds() * 1000.0, 2)
            session.add(
                JobAttemptRow(
                    job_id=job_id,
                    attempt_number=attempt_no,
                    worker_hostname=worker_hostname,
                    status="running",
                )
            )
            session.commit()
            loaded = session.get(DocumentJobRow, job_id)
            if loaded is None:  # pragma: no cover
                raise KeyError(job_id)
            return JobClaimResult(claimed=True, row=loaded, attempt_number=attempt_no)

    @staticmethod
    def _verify_etag_precondition(row: DocumentJobRow, expected_etag: str | None) -> None:
        if expected_etag is not None and not _etag_matches(expected_etag, row.compute_etag()):
            raise PreconditionFailedError(
                f"If-Match 조건 불일치: 기대={expected_etag}, 현재={row.compute_etag()}"
            )

    @staticmethod
    def _apply_transition_metadata(
        session: Session,
        row: DocumentJobRow,
        target: DocumentJobState,
        *,
        error_category: ErrorCategory | None,
        error_code: str | None,
        error_message: str | None,
    ) -> None:
        now = datetime.now(UTC)
        if target == DocumentJobState.EXTRACTING and row.started_at is None:
            row.started_at = now
            created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
            row.queue_wait_ms = round((now - created).total_seconds() * 1000.0, 2)
        if target in {DocumentJobState.SUCCEEDED, DocumentJobState.DEAD_LETTER, DocumentJobState.REJECTED}:
            row.finished_at = now
        if error_code is not None:
            _ensure_error_catalog(
                session,
                error_code=error_code,
                error_category=error_category or ErrorCategory.PERMANENT,
            )
            row.error_code = error_code
        if error_message is not None:
            row.error_message = error_message[:2000]

    def transition_state(
        self,
        job_id: str,
        target: DocumentJobState,
        *,
        expected_etag: str | None = None,
        error_category: ErrorCategory | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> DocumentJobRow:
        """행 잠금 + 선택적 If-Match ETag 낙관적 잠금 검증 후 허용된 상태 전이만 원자적 커밋한다."""
        with self._write_guard(), self._session_factory() as session:
            stmt = select(DocumentJobRow).where(DocumentJobRow.job_id == job_id).with_for_update()
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"작업을 찾을 수 없습니다: {job_id}")
            self._verify_etag_precondition(row, expected_etag)
            current = DocumentJobState(row.state)
            if not can_transition(current, target):
                raise IllegalStateTransitionError(f"허용되지 않은 상태 전이입니다: {current.value} -> {target.value}")

            row.state = target.value
            row.etag_version += 1
            self._apply_transition_metadata(
                session,
                row,
                target,
                error_category=error_category,
                error_code=error_code,
                error_message=error_message,
            )
            session.commit()
            loaded = session.get(DocumentJobRow, job_id)
            if loaded is None:  # pragma: no cover
                raise KeyError(job_id)
            return loaded

    def start_attempt(self, job_id: str, *, worker_hostname: str) -> int:
        """새 워커 실행 시도를 기록하고 시도 번호(1부터 증가)를 반환한다."""
        with self._write_guard(), self._session_factory() as session:
            stmt = select(DocumentJobRow).where(DocumentJobRow.job_id == job_id).with_for_update()
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"작업을 찾을 수 없습니다: {job_id}")
            max_attempt = session.scalar(
                select(func.coalesce(func.max(JobAttemptRow.attempt_number), 0)).where(JobAttemptRow.job_id == job_id)
            )
            attempt_no = int(max_attempt or 0) + 1
            session.add(
                JobAttemptRow(
                    job_id=job_id,
                    attempt_number=attempt_no,
                    worker_hostname=worker_hostname,
                    status="running",
                )
            )
            session.commit()
            return attempt_no

    def finish_attempt(
        self,
        job_id: str,
        attempt_number: int,
        *,
        status: str,
        duration_ms: float,
        peak_rss_mb: float,
        error_category: ErrorCategory | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        """진행 중이던 시도 행의 종료 시각·지연·메모리·오류 정보를 기록한다."""
        with self._write_guard(), self._session_factory() as session:
            stmt = select(JobAttemptRow).where(
                JobAttemptRow.job_id == job_id,
                JobAttemptRow.attempt_number == attempt_number,
            )
            attempt = session.scalar(stmt)
            if attempt is not None:
                attempt.status = status
                attempt.duration_ms = round(duration_ms, 2)
                attempt.peak_rss_mb = round(peak_rss_mb, 2)
                attempt.finished_at = datetime.now(UTC)
                if error_code is not None:
                    _ensure_error_catalog(
                        session,
                        error_code=error_code,
                        error_category=error_category or ErrorCategory.PERMANENT,
                    )
                    attempt.error_code = error_code
                if error_message is not None:
                    attempt.error_message = error_message[:2000]
                session.commit()

    @staticmethod
    def _replace_artifacts(
        session: Session,
        row: DocumentJobRow,
        artifacts: Sequence[ArtifactRecord],
    ) -> None:
        """작업의 기존 산출물 행을 교체하고 새 3NF 산출물 행을 추가한다."""
        for existing_art in list(row.artifacts):
            session.delete(existing_art)
        session.flush()
        for artifact in artifacts:
            session.add(
                DocumentArtifactRow(
                    job_id=row.job_id,
                    output_format=artifact.output_format.value,
                    storage_key=artifact.storage_key,
                    media_type=artifact.media_type,
                    sha256=artifact.sha256,
                    size_bytes=artifact.size_bytes,
                )
            )

    @staticmethod
    def _replace_pages(
        session: Session,
        row: DocumentJobRow,
        pages: Sequence[PageQualitySummary],
    ) -> None:
        """작업의 기존 페이지·규칙 실패 행을 교체하고 새 3NF 행을 기록한다."""
        for existing_page in list(row.pages):
            session.delete(existing_page)
        session.flush()
        for page in pages:
            page_row = DocumentPageRow(
                job_id=row.job_id,
                page_number=page.page_number,
                passed=page.passed,
                repetition_loop=page.repetition_loop,
                reading_order_nid=page.reading_order_nid,
                escalated=page.escalated,
                vlm_tokens=page.vlm_tokens,
                latency_ms=page.latency_ms,
            )
            session.add(page_row)
            session.flush()
            for rule_code in dict.fromkeys(page.failed_rules):
                session.add(DocumentPageRuleFailureRow(page_id=page_row.id, rule_code=rule_code))

    def record_success(
        self,
        job_id: str,
        *,
        engine_version: str,
        pages: Sequence[PageQualitySummary],
        artifacts: Sequence[ArtifactRecord],
        total_duration_ms: float,
        peak_rss_mb: float,
    ) -> DocumentJobRow:
        """성공 산출물·페이지 품질·실패 규칙 행을 단일 트랜잭션(3NF)으로 커밋한다."""
        with self._write_guard(), self._session_factory() as session:
            stmt = select(DocumentJobRow).where(DocumentJobRow.job_id == job_id).with_for_update()
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"작업을 찾을 수 없습니다: {job_id}")
            current = DocumentJobState(row.state)
            if current != DocumentJobState.STRUCTURING and can_transition(current, DocumentJobState.STRUCTURING):
                row.state = DocumentJobState.STRUCTURING.value
            if not can_transition(DocumentJobState(row.state), DocumentJobState.SUCCEEDED):
                raise IllegalStateTransitionError(f"성공 전이가 불가능한 상태입니다: {row.state}")

            row.state = DocumentJobState.SUCCEEDED.value
            row.etag_version += 1
            row.engine_version = engine_version
            row.total_duration_ms = round(total_duration_ms, 2)
            row.peak_rss_mb = round(peak_rss_mb, 2)
            row.error_code = None
            row.error_message = None
            row.finished_at = datetime.now(UTC)

            self._replace_artifacts(session, row, artifacts)
            self._replace_pages(session, row, pages)
            session.commit()
            loaded = session.get(DocumentJobRow, job_id)
            if loaded is None:  # pragma: no cover
                raise KeyError(job_id)
            return loaded

    def record_repro_bundle(
        self,
        *,
        job_id: str,
        storage_key: str,
        failed_stage: str,
        error_category: ErrorCategory,
        error_code: str,
    ) -> FailureReproBundleRow:
        """스토리지에 업로드된 실패 재현 번들 메타데이터를 3NF로 데이터베이스에 색인한다."""
        with self._write_guard(), self._session_factory() as session:
            _ensure_error_catalog(session, error_code=error_code, error_category=error_category)
            bundle = FailureReproBundleRow(
                bundle_id=f"repro_{uuid.uuid4().hex[:16]}",
                job_id=job_id,
                storage_key=storage_key,
                failed_stage=failed_stage,
                error_code=error_code,
            )
            session.add(bundle)
            session.commit()
            session.refresh(bundle)
            return bundle

    def redrive_job_with_audit(
        self,
        job_id: str,
        *,
        actor_principal: str,
        trace_id: str,
        expected_etag: str | None = None,
        reason: str | None = None,
    ) -> DocumentJobRow:
        """`dead_letter` 작업을 `queued`로 전이하고 관리자 감사 로그를 같은 트랜잭션에 원자 기록한다."""
        with self._write_guard(), self._session_factory() as session:
            stmt = select(DocumentJobRow).where(DocumentJobRow.job_id == job_id).with_for_update()
            row = session.scalar(stmt)
            if row is None:
                raise KeyError(f"작업을 찾을 수 없습니다: {job_id}")
            self._verify_etag_precondition(row, expected_etag)
            current = DocumentJobState(row.state)
            if not can_transition(current, DocumentJobState.QUEUED):
                raise IllegalStateTransitionError(f"허용되지 않는 상태 전이입니다: {current.value} -> queued")

            row.state = DocumentJobState.QUEUED.value
            row.etag_version += 1
            row.updated_at = datetime.now(UTC)
            session.add(
                AdminAuditLogRow(
                    actor_principal=actor_principal,
                    action="REDRIVE_JOB",
                    target_type="DOCUMENT_JOB",
                    target_id=job_id,
                    reason=(reason or "").strip()[:500] or None,
                    trace_id=trace_id,
                )
            )
            session.commit()
            loaded = session.get(DocumentJobRow, job_id)
            if loaded is None:  # pragma: no cover
                raise KeyError(job_id)
            return loaded

    def list_admin_audit_logs(self, *, limit: int = 50, offset: int = 0) -> list[AdminAuditLogRow]:
        """최신순으로 관리자 감사 로그를 조회한다."""
        with self._session_factory() as session:
            stmt = (
                select(AdminAuditLogRow)
                .order_by(AdminAuditLogRow.created_at.desc(), AdminAuditLogRow.id.desc())
                .limit(limit)
                .offset(offset)
            )
            return list(session.scalars(stmt).all())


# ======== 노트 ========
# 1 SAVEPOINT 기반 원자 업서트(TOCTOU 제거)
#   설명: 동시 요청이 같은 source_sha256이나 error_code를 동시 삽입해도 SAVEPOINT에서 IntegrityError를 흡수해 외부 트랜잭션을 깨뜨리지 않는다.
# 2 제3정규형(3NF) + 다중 방언 동시성 직렬화
#   설명: PostgreSQL은 SELECT FOR UPDATE 행 잠금, SQLite는 WAL+busy_timeout+엔진 락으로 경합 이상을 방지한다.
# 3 원자적 멱등 작업 생성
#   설명: 동일 Idempotency-Key가 동시 진입해도 UNIQUE 제약 위반을 500으로 흘리지 않고 승리 행 재조회·지문 검증 후 안전히 재응답한다.
# 4 워커 중복 전달 단일 트랜잭션 선점
#   설명: 상태 확인·EXTRACTING 전이·attempt 생성을 1개 잠금 트랜잭션으로 합쳐 RabbitMQ 중복 전달 시 중복 실행·고아 시도 행을 차단한다.
