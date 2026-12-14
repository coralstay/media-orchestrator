# ---
# title: worker_inline_job_runner
# description: 브로커 없는 서버리스 Cloud Run(min=0) 환경에서 단일 작업을 OS 격리 실행하는 비동기 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 24시간 상시 과금되는 RabbitMQ/Redis 없이 Google Cloud Run(min=0)에서도
#   동일한 DocumentJobProcessor·하위 프로세스 격리·Google Cloud Storage 저장·실패 번들 생성을 재사용한다.
# [동작] CLI 인자(job_id, trace_id)를 받아 PlatformSettings 기반으로 DocumentJobProcessor.process_job()을 실행한다.
# [확인] worker-document/tests/test_worker_processor.py 및 라이브 Cloud Run acceptance_check.py로 검증한다.
# [한계] 대규모 수평 확장 환경에서는 MEDIA_ORCH_DISPATCH_MODE=celery + RabbitMQ + PostgreSQL 모드로 전환한다.
"""서버리스 Cloud Run(MEDIA_ORCH_DISPATCH_MODE=inline)용 단일 작업 실행기 CLI."""
from __future__ import annotations

import sys
import time

from document_worker.job_processor import DocumentJobProcessor
from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.observability import configure_logging
from media_platform.settings import get_settings
from media_platform.storage import build_storage

__all__ = ["main"]


def main(argv: list[str] | None = None) -> int:
    """지정된 `job_id`, `trace_id` 작업을 격리 실행하고 종료 코드를 반환한다."""
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print("사용법: python -m document_worker.inline_job_runner <job_id> <trace_id>", file=sys.stderr)
        return 2
    job_id, trace_id = args[0], args[1]
    settings = get_settings()
    configure_logging(service_name=f"{settings.service_name}-inline-worker", log_level=settings.log_level)
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    try:
        if settings.database_url.startswith("sqlite"):
            repo.ensure_schema()
        storage = build_storage(settings)
        processor = DocumentJobProcessor(settings=settings, repo=repo, storage=storage)
        max_loops = max(1, settings.worker_max_retries + 1)
        for _ in range(max_loops):
            outcome = processor.process_job(job_id=job_id, trace_id=trace_id)
            if not outcome.should_retry:
                break
            time.sleep(min(max(outcome.retry_delay_seconds, 0.2), 15.0))
    finally:
        repo.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
