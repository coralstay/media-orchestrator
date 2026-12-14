# ---
# title: worker_celery_app
# description: RabbitMQ 브로커(DLX/DLQ)·Redis 결과 백엔드·수동 ACK·prefetch=1이 구성된 도큐먼트 Celery 앱
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 대량 문서 처리에서 워커가 한꺼번에 여러 무거운 PDF를 선점(prefetch)하면 한 문서의 지연·충돌이
#   다른 문서 전체의 대기 시간을 망가뜨린다. RabbitMQ 명시적 실패 격리 대기열(DLQ)과 수동 ack로 내결함성을 보장한다.
#   참고: references/official-docs/celery-docs, references/official-docs/rabbitmq-docs.
# [동작] document.ingest, document.vlm, document.dlq 3개 큐와 document.dlx 실패 격리 교환기를 선언한 Celery 앱을 생성한다.
# [확인] worker-document/tests 및 tests/e2e에서 큐 설정·재시도·DLQ 이동을 검증한다.
# [한계] 실제 RabbitMQ 교환기 선언은 워커 최초 기동 시 브로커에 자동 반영된다.
"""도큐먼트 워커 Celery 앱 및 RabbitMQ 실패 격리 대기열(DLX/DLQ) 토폴로지 설정."""
from __future__ import annotations

from celery import Celery
from kombu import Exchange, Queue

from media_platform.settings import PlatformSettings, get_settings

__all__ = [
    "DOCUMENT_DLX",
    "DOCUMENT_EXCHANGE",
    "DOCUMENT_QUEUES",
    "celery_app",
    "create_celery_app",
]

DOCUMENT_EXCHANGE = Exchange("document.direct", type="direct", durable=True)
DOCUMENT_DLX = Exchange("document.dlx", type="direct", durable=True)

DOCUMENT_QUEUES: tuple[Queue, ...] = (  # ---- 1
    Queue(
        "document.ingest",
        exchange=DOCUMENT_EXCHANGE,
        routing_key="document.ingest",
        durable=True,
        queue_arguments={
            "x-dead-letter-exchange": DOCUMENT_DLX.name,
            "x-dead-letter-routing-key": "document.dlq",
        },
    ),
    Queue(
        "document.vlm",
        exchange=DOCUMENT_EXCHANGE,
        routing_key="document.vlm",
        durable=True,
        queue_arguments={
            "x-dead-letter-exchange": DOCUMENT_DLX.name,
            "x-dead-letter-routing-key": "document.dlq",
        },
    ),
    Queue(
        "document.dlq",
        exchange=DOCUMENT_DLX,
        routing_key="document.dlq",
        durable=True,
    ),
)


def create_celery_app(settings: PlatformSettings | None = None) -> Celery:
    """PlatformSettings 기반으로 RabbitMQ + Redis Celery 앱을 구성해 반환한다."""
    cfg = settings or get_settings()
    app = Celery(
        "document_worker",
        broker=cfg.broker_url,
        backend=cfg.redis_url,
        include=["document_worker.tasks"],
    )
    app.conf.update(
        task_queues=DOCUMENT_QUEUES,
        task_default_queue="document.ingest",
        task_default_exchange=DOCUMENT_EXCHANGE.name,
        task_default_routing_key="document.ingest",
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,  # ---- 2
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        worker_max_tasks_per_child=100,
        broker_connection_retry_on_startup=True,
        beat_schedule={
            "reap-stale-running-jobs": {
                "task": "document_worker.reap_stale_jobs",
                "schedule": 300.0,
                "options": {"queue": "document.ingest"},
            },
            "purge-expired-terminal-jobs": {
                "task": "document_worker.purge_expired_jobs",
                "schedule": 86400.0,
                "options": {"queue": "document.ingest"},
            },
        },
    )
    return app


celery_app = create_celery_app()


# ======== 노트 ========
# 1 명시적 실패 격리 대기열(DLX/DLQ) 토폴로지
#   설명: document.ingest와 document.vlm 모두 x-dead-letter-exchange=document.dlx를 지정해 영구 오류·재시도 소진 메시지가 유실 없이 document.dlq로 격리된다.
# 2 공정 분배 및 충돌 내성
#   설명: prefetch=1 + acks_late + reject_on_worker_lost 조합으로 워커 강제 종료 시 메시지가 브로커로 안전 반환된다.
