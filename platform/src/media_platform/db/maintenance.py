# ---
# title: db_maintenance
# description: 분산 스케줄 잠금(ShedLock 패턴)·실행 예산(CleanupBudget)·좀비 작업 회수·보존기간 정리 서비스
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 실무에서 워커 프로세스가 OOMKilled(SIGKILL)·노드 재부팅으로 강제 종료되면 작업이 extracting/transcribing
#   상태에 영원히 갇히는 좀비 작업이 생기며, 완료 작업과 이력이 쌓이면 DB·스토리지 비용이 계속 증가한다.
#   다중 인스턴스에서 정리 작업이 동시에 돌지 않도록 분산 잠금(ShedLock 패턴)과 1회 실행 예산(CleanupBudget)으로 제어한다.
# [동작] DistributedLockService(원자 임대 잠금), CleanupBudget(최대 건수·최대 시간 제한),
#   MaintenanceService(reap_stale_running_jobs · purge_expired_terminal_jobs)를 제공한다.
# [확인] tests/concurrency/test_concurrency_hazards.py 및 tests/unit/test_production_defenses.py로 검증한다.
# [한계] 객체 스토리지(GCS/MinIO) 물리 파일 만료는 버킷 Lifecycle 규칙(90일)과 함께 이중으로 보호한다.
"""분산 스케줄 잠금(ShedLock 패턴), 정리 예산(CleanupBudget) 및 좀비 작업 회수·보존기간 정리 서비스."""
from __future__ import annotations

import contextlib
import os
import socket
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from media_contracts.document.v1 import DocumentJobState, ErrorCategory
from media_platform.db.models import AdminAuditLogRow, DistributedLockRow, DocumentJobRow
from media_platform.db.repository import _ensure_error_catalog, _sqlite_write_lock_for

__all__ = [
    "CleanupBudget",
    "DistributedLockService",
    "MaintenanceReport",
    "MaintenanceService",
]

_ACTIVE_RUNNING_STATES: tuple[str, ...] = (
    DocumentJobState.EXTRACTING.value,
    DocumentJobState.VLM_STAGE1.value,
    DocumentJobState.VLM_STAGE2.value,
    DocumentJobState.STRUCTURING.value,
)
_TERMINAL_STATES: tuple[str, ...] = (
    DocumentJobState.SUCCEEDED.value,
    DocumentJobState.REJECTED.value,
    DocumentJobState.DEAD_LETTER.value,
)


def _as_utc(dt: datetime) -> datetime:
    """SQLite가 타임존 없이 반환하는 datetime을 UTC aware 객체로 정규화한다."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


class CleanupBudget:  # ---- 1
    """단일 유지보수 실행의 최대 처리 건수와 최대 실행 시간을 제한하는 안전 예산기."""

    def __init__(self, *, max_items: int = 500, max_duration_seconds: float = 30.0) -> None:
        self._max_items = max(1, max_items)
        self._deadline = time.monotonic() + max(0.1, max_duration_seconds)
        self._used = 0
        self._exhausted = False

    @property
    def max_items(self) -> int:
        return self._max_items

    @property
    def used(self) -> int:
        return self._used

    @property
    def exhausted(self) -> bool:
        return self._exhausted

    def try_use(self) -> bool:
        """예산이 남아 있으면 1건을 소비하고 True, 건수·시간 한도에 도달하면 False를 반환한다."""
        if self._exhausted or self._used >= self._max_items or time.monotonic() >= self._deadline:
            self._exhausted = True
            return False
        self._used += 1
        return True


@dataclass(frozen=True, slots=True)
class MaintenanceReport:
    """유지보수 작업(좀비 회수·보존기간 정리) 1회 실행 결과 요약."""

    lock_acquired: bool
    processed_count: int
    budget_exhausted: bool
    affected_job_ids: tuple[str, ...]


class DistributedLockService:  # ---- 2
    """DB 행 기반 분산 임대 잠금 서비스(Java ShedLock의 Python/SQLAlchemy 동등 구현)."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._sqlite_lock = _sqlite_write_lock_for(session_factory.kw.get("bind"))

    @contextlib.contextmanager
    def _write_guard(self) -> Iterator[None]:
        if self._sqlite_lock is None:
            yield
            return
        with self._sqlite_lock:
            yield

    def try_acquire(
        self,
        lock_name: str,
        *,
        owner: str,
        ttl_seconds: int = 300,
        now: datetime | None = None,
    ) -> bool:
        """잠금이 없거나 만료된 경우에만 임대 시각을 갱신하고 True를 반환한다."""
        current = _as_utc(now or datetime.now(UTC))
        lease_until = current + timedelta(seconds=max(1, ttl_seconds))
        with self._write_guard(), self._session_factory() as session:
            stmt = select(DistributedLockRow).where(DistributedLockRow.name == lock_name).with_for_update()
            row = session.scalar(stmt)
            if row is None:
                try:
                    with session.begin_nested():
                        session.add(
                            DistributedLockRow(
                                name=lock_name,
                                lock_until=lease_until,
                                locked_at=current,
                                locked_by=owner,
                            )
                        )
                        session.flush()
                    session.commit()
                    return True
                except IntegrityError:
                    row = session.scalar(stmt)
                    if row is None:
                        return False

            if _as_utc(row.lock_until) > current:
                return False
            row.lock_until = lease_until
            row.locked_at = current
            row.locked_by = owner
            session.commit()
            return True

    def release(self, lock_name: str, *, owner: str, now: datetime | None = None) -> None:
        """현재 소유자가 일치할 때만 임대 시각을 현재로 당겨 잠금을 해제한다."""
        current = _as_utc(now or datetime.now(UTC))
        with self._write_guard(), self._session_factory() as session:
            stmt = select(DistributedLockRow).where(DistributedLockRow.name == lock_name).with_for_update()
            row = session.scalar(stmt)
            if row is not None and row.locked_by == owner:
                row.lock_until = current
                session.commit()


class MaintenanceService:
    """워커 강제 종료 좀비 작업 회수 및 만료 작업 보존기간 정리 서비스."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        lock_service: DistributedLockService | None = None,
        owner: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._locks = lock_service or DistributedLockService(session_factory)
        self._owner = owner or f"{socket.gethostname()}:{os.getpid()}"
        self._sqlite_lock = _sqlite_write_lock_for(session_factory.kw.get("bind"))

    @contextlib.contextmanager
    def _write_guard(self) -> Iterator[None]:
        if self._sqlite_lock is None:
            yield
            return
        with self._sqlite_lock:
            yield

    def _mark_stale_job_reaped(
        self,
        session: Session,
        row: DocumentJobRow,
        *,
        stale_after_seconds: int,
        trace_id: str,
        current: datetime,
    ) -> None:
        """단일 좀비 작업을 dead_letter로 전이하고 감사 로그를 같은 트랜잭션에 추가한다."""
        row.state = DocumentJobState.DEAD_LETTER.value
        row.etag_version += 1
        row.error_code = "WORKER_CRASH_STALE_REAPED"
        row.error_message = f"워커 무응답({stale_after_seconds}초 초과)으로 좀비 작업 회수기가 격리했습니다."
        row.finished_at = current
        row.updated_at = current
        session.add(
            AdminAuditLogRow(
                actor_principal=f"system:{self._owner}",
                action="REAP_STALE_JOB",
                target_type="DOCUMENT_JOB",
                target_id=row.job_id,
                reason=f"stale_after_seconds={stale_after_seconds}",
                trace_id=trace_id,
                created_at=current,
            )
        )

    def reap_stale_running_jobs(
        self,
        *,
        stale_after_seconds: int = 600,
        budget: CleanupBudget | None = None,
        trace_id: str = "maintenance-reap",
        now: datetime | None = None,
    ) -> MaintenanceReport:
        """워커 크래시(SIGKILL/OOM)로 실행 상태에 방치된 좀비 작업을 dead_letter로 안전 회수한다."""
        current = _as_utc(now or datetime.now(UTC))
        if not self._locks.try_acquire("reap-stale-jobs", owner=self._owner, ttl_seconds=180, now=current):
            return MaintenanceReport(False, 0, False, ())

        active_budget = budget or CleanupBudget(max_items=200, max_duration_seconds=30.0)
        cutoff = current - timedelta(seconds=max(1, stale_after_seconds))
        reaped_ids: list[str] = []
        try:
            with self._write_guard(), self._session_factory() as session:
                stmt = (
                    select(DocumentJobRow)
                    .where(DocumentJobRow.state.in_(_ACTIVE_RUNNING_STATES), DocumentJobRow.updated_at < cutoff)
                    .order_by(DocumentJobRow.updated_at.asc())
                    .limit(active_budget.max_items + 1)
                    .with_for_update()
                )
                candidates = list(session.scalars(stmt).all())
                if candidates:
                    _ensure_error_catalog(
                        session,
                        error_code="WORKER_CRASH_STALE_REAPED",
                        error_category=ErrorCategory.PERMANENT,
                    )
                for row in candidates:
                    if not active_budget.try_use():
                        break
                    self._mark_stale_job_reaped(
                        session,
                        row,
                        stale_after_seconds=stale_after_seconds,
                        trace_id=trace_id,
                        current=current,
                    )
                    reaped_ids.append(row.job_id)
                session.commit()
        finally:
            release_at = _as_utc(now) if now is not None else datetime.now(UTC)
            self._locks.release("reap-stale-jobs", owner=self._owner, now=release_at)

        return MaintenanceReport(True, len(reaped_ids), active_budget.exhausted, tuple(reaped_ids))

    def purge_expired_terminal_jobs(
        self,
        *,
        retention_days: int = 90,
        budget: CleanupBudget | None = None,
        trace_id: str = "maintenance-purge",
        now: datetime | None = None,
    ) -> MaintenanceReport:
        """보존기간이 지난 종료 상태 작업 행을 예산 범위 내에서 안전 삭제한다."""
        current = _as_utc(now or datetime.now(UTC))
        if not self._locks.try_acquire("purge-expired-jobs", owner=self._owner, ttl_seconds=180, now=current):
            return MaintenanceReport(False, 0, False, ())

        active_budget = budget or CleanupBudget(max_items=500, max_duration_seconds=30.0)
        cutoff = current - timedelta(days=max(1, retention_days))
        purged_ids: list[str] = []
        try:
            with self._write_guard(), self._session_factory() as session:
                stmt = (
                    select(DocumentJobRow)
                    .where(DocumentJobRow.state.in_(_TERMINAL_STATES), DocumentJobRow.updated_at < cutoff)
                    .order_by(DocumentJobRow.updated_at.asc())
                    .limit(active_budget.max_items + 1)
                    .with_for_update()
                )
                for row in session.scalars(stmt).all():
                    if not active_budget.try_use():
                        break
                    purged_ids.append(row.job_id)
                    session.delete(row)
                if purged_ids:
                    session.add(
                        AdminAuditLogRow(
                            actor_principal=f"system:{self._owner}",
                            action="PURGE_EXPIRED_JOBS",
                            target_type="MAINTENANCE",
                            target_id=f"batch:{len(purged_ids)}",
                            reason=f"retention_days={retention_days}",
                            trace_id=trace_id,
                            created_at=current,
                        )
                    )
                session.commit()
        finally:
            release_at = _as_utc(now) if now is not None else datetime.now(UTC)
            self._locks.release("purge-expired-jobs", owner=self._owner, now=release_at)

        return MaintenanceReport(True, len(purged_ids), active_budget.exhausted, tuple(purged_ids))


# ======== 노트 ========
# 1 실행 예산(CleanupBudget)
#   설명: 밀린 데이터가 많아도 1회 실행당 최대 건수·시간에서 멈춰 분산 잠금 TTL 초과 및 DB 장시간 잠금을 방지한다.
# 2 DB 분산 잠금(ShedLock 패턴)
#   설명: 다중 인스턴스·다중 워커가 동일 스케줄 주기에 깨어나도 lock_until 임대 기간 동안 단 1개 인스턴스만 실행된다.
