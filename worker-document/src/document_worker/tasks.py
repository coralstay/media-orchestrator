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

from document_worker.celery_app import celery_app
from document_worker.job_processor import DocumentJobProcessor
from media_contracts.document.v1 import DocumentJobState
from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.observability import configure_logging
from media_platform.settings import get_settings
from media_platform.storage import build_storage

_PROCESSOR: DocumentJobProcessor | None = None


def _get_processor() -> DocumentJobProcessor:
    global _PROCESSOR
    if _PROCESSOR is None:
        settings = get_settings()
        configure_logging(service_name=f"{settings.service_name}-worker", log_level=settings.log_level)
        engine = create_db_engine(settings.database_url)
        repo = DocumentJobRepository(create_session_factory(engine))
        if settings.database_url.startswith("sqlite"):
            repo.ensure_schema()
        _PROCESSOR = DocumentJobProcessor(settings=settings, repo=repo, storage=build_storage(settings))
    return _PROCESSOR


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
