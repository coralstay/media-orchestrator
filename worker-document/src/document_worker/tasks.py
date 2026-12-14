# ---
# title: worker_tasks
# description: Celery 작업 진입점(document_worker.process_document) — 재시도 및 RabbitMQ DLQ 거부 라우팅
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Celery 브로커 통합 셸을 얇게 유지해 실제 도메인 조율은 DocumentJobProcessor에 위임하고,
#   일시 오류는 countdown 재시도, 영구 오류는 Reject(requeue=False)로 RabbitMQ DLQ로 라우팅한다.
# [동작] process_document 태스크가 DocumentJobProcessor를 실행하고 결과에 따라 반환·재시도·DLQ 거부를 수행한다.
# [확인] tests/e2e/test_full_stack_e2e.py에서 실제 RabbitMQ+Celery+PostgreSQL+MinIO 종단간 실행으로 검증한다.
# [한계] 워커 프로세스당 연결 풀은 모듈 단위 지연 초기화로 재사용한다.
"""Celery 도큐먼트 처리 태스크 진입점(`document_worker.process_document`)."""
from __future__ import annotations

from celery.exceptions import Reject
from celery.signals import worker_process_shutdown, worker_ready
from prometheus_client import start_http_server

from document_worker.celery_app import celery_app
from document_worker.job_processor import DocumentJobProcessor
from media_contracts.document.v1 import DocumentJobState
from media_platform.db.maintenance import MaintenanceService
from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.observability import METRICS_REGISTRY, configure_logging, get_logger
from media_platform.settings import get_settings
from media_platform.storage import build_storage

_PROCESSOR: DocumentJobProcessor | None = None
_REPO: DocumentJobRepository | None = None
_METRICS_SERVER_STARTED = False
_LOG = get_logger("worker.tasks")


def _get_processor() -> DocumentJobProcessor:
    global _PROCESSOR, _REPO
    if _PROCESSOR is None:
        settings = get_settings()
        configure_logging(service_name=f"{settings.service_name}-worker", log_level=settings.log_level)
        engine = create_db_engine(settings.database_url)
        repo = DocumentJobRepository(create_session_factory(engine))
        if settings.database_url.startswith("sqlite"):
            repo.ensure_schema()
        _REPO = repo
        _PROCESSOR = DocumentJobProcessor(settings=settings, repo=repo, storage=build_storage(settings))
    return _PROCESSOR


@worker_ready.connect
def _start_worker_metrics_server(**_kwargs: object) -> None:
    """Celery 워커 기동 시 전용 Prometheus 메트릭 HTTP 서버를 노출해 7대 알림 사각지대를 해소한다."""
    global _METRICS_SERVER_STARTED
    if _METRICS_SERVER_STARTED:
        return
    settings = get_settings()
    if settings.worker_metrics_port <= 0:
        return
    try:
        start_http_server(settings.worker_metrics_port, registry=METRICS_REGISTRY)
        _METRICS_SERVER_STARTED = True
        _LOG.info("worker_metrics_server_started", port=settings.worker_metrics_port)
    except OSError as exc:
        _LOG.warning("worker_metrics_server_bind_skipped", port=settings.worker_metrics_port, error=str(exc))


@worker_process_shutdown.connect
def _dispose_worker_db_pool(**_kwargs: object) -> None:
    """Celery 워커 종료 시 DB 커넥션 풀을 안전히 정리한다."""
    if _REPO is not None:
        _REPO.dispose()


@celery_app.task(bind=True, name="document_worker.process_document")
def process_document(self: object, *, job_id: str, trace_id: str) -> dict[str, object]:
    """RabbitMQ에서 소비한 도큐먼트 작업을 격리 실행하고 재시도 또는 DLQ 라우팅을 수행한다."""
    processor = _get_processor()
    outcome = processor.process_job(job_id=job_id, trace_id=trace_id)
    if outcome.should_retry:
        raise self.retry(countdown=outcome.retry_delay_seconds)  # type: ignore[attr-defined]
    if outcome.final_state == DocumentJobState.DEAD_LETTER:
        raise Reject(f"permanent_failure:{outcome.error_code}", requeue=False)
    return {
        "job_id": outcome.job_id,
        "final_state": outcome.final_state.value,
        "error_code": outcome.error_code,
        "repro_bundle_key": outcome.repro_bundle_key,
    }


@celery_app.task(name="document_worker.reap_stale_jobs")
def reap_stale_jobs(stale_after_seconds: int = 600) -> dict[str, object]:
    """ShedLock 분산 잠금으로 실행 상태 방치 좀비 작업을 주기 회수한다."""
    _get_processor()
    assert _REPO is not None  # noqa: S101
    report = MaintenanceService(_REPO._session_factory).reap_stale_running_jobs(
        stale_after_seconds=stale_after_seconds,
    )
    return {
        "lock_acquired": report.lock_acquired,
        "processed_count": report.processed_count,
        "budget_exhausted": report.budget_exhausted,
    }


@celery_app.task(name="document_worker.purge_expired_jobs")
def purge_expired_jobs(retention_days: int = 90) -> dict[str, object]:
    """ShedLock 분산 잠금으로 보존 기간이 지난 종료 작업을 예산 범위 내 정리한다."""
    _get_processor()
    assert _REPO is not None  # noqa: S101
    report = MaintenanceService(_REPO._session_factory).purge_expired_terminal_jobs(
        retention_days=retention_days,
    )
    return {
        "lock_acquired": report.lock_acquired,
        "processed_count": report.processed_count,
        "budget_exhausted": report.budget_exhausted,
    }
