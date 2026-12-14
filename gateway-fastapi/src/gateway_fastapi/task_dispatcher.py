# ---
# title: gateway_dispatcher
# description: 게이트웨이가 워커 코드를 직접 import하지 않고 RabbitMQ/Celery 큐에 작업을 발행하는 디스패처 포트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] gateway-fastapi가 worker-document 모듈을 직접 import하면 경계 결합과 무거운 문서 엔진 의존이 게이트웨이로 번진다.
#   Celery.send_task(문자열 태스크명)과 TaskDispatcherPort로 물리·논리 경계를 완전히 분리한다.
# [동작] TaskDispatcherPort 프로토콜과 CeleryTaskDispatcher, 테스트용 InMemoryTaskDispatcher를 제공한다.
# [확인] tests/architecture/test_architecture_fitness.py 및 gateway-fastapi/tests 슬라이스 테스트로 검증한다.
# [한계] 브로커 연결 장애 시 예외를 호출부로 전파하며 게이트웨이는 503 오류로 응답한다.
"""도큐먼트 비동기 작업 큐 발행 포트(TaskDispatcherPort) 및 Celery 어댑터."""
from __future__ import annotations

import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from celery import Celery
from kombu import Exchange, Queue

__all__ = [
    "DOCUMENT_DLX_NAME",
    "DOCUMENT_EXCHANGE_NAME",
    "DOCUMENT_PROCESS_TASK_NAME",
    "GATEWAY_DOCUMENT_QUEUES",
    "CeleryTaskDispatcher",
    "InMemoryTaskDispatcher",
    "InlineSubprocessTaskDispatcher",
    "TaskDispatcherPort",
]

DOCUMENT_PROCESS_TASK_NAME = "document_worker.process_document"
DOCUMENT_EXCHANGE_NAME = "document.direct"
DOCUMENT_DLX_NAME = "document.dlx"

_DIRECT_EXCHANGE = Exchange(DOCUMENT_EXCHANGE_NAME, type="direct", durable=True)
_DLX_EXCHANGE = Exchange(DOCUMENT_DLX_NAME, type="direct", durable=True)
GATEWAY_DOCUMENT_QUEUES: tuple[Queue, ...] = (
    Queue(
        "document.ingest",
        exchange=_DIRECT_EXCHANGE,
        routing_key="document.ingest",
        durable=True,
        queue_arguments={
            "x-dead-letter-exchange": DOCUMENT_DLX_NAME,
            "x-dead-letter-routing-key": "document.dlq",
        },
    ),
    Queue(
        "document.vlm",
        exchange=_DIRECT_EXCHANGE,
        routing_key="document.vlm",
        durable=True,
        queue_arguments={
            "x-dead-letter-exchange": DOCUMENT_DLX_NAME,
            "x-dead-letter-routing-key": "document.dlq",
        },
    ),
    Queue("document.dlq", exchange=_DLX_EXCHANGE, routing_key="document.dlq", durable=True),
)


@runtime_checkable
class TaskDispatcherPort(Protocol):  # ---- 1
    """비동기 작업 큐에 도큐먼트 처리 메시지를 발행하는 추상 포트."""

    __slots__ = ()

    def enqueue_document_job(self, *, job_id: str, trace_id: str, queue: str = "document.ingest") -> str:
        """작업 식별자와 추적 식별자를 대상 큐에 적재하고 브로커 태스크 ID를 반환한다."""
        ...


class CeleryTaskDispatcher:
    """Celery `send_task`를 통해 RabbitMQ 브로커에 작업을 발행하는 운영 어댑터."""

    def __init__(self, *, broker_url: str, result_backend: str) -> None:
        self._celery = Celery("media-orchestrator-gateway", broker=broker_url, backend=result_backend)
        self._celery.conf.update(
            task_queues=GATEWAY_DOCUMENT_QUEUES,
            task_default_queue="document.ingest",
            task_default_exchange=DOCUMENT_EXCHANGE_NAME,
            task_default_routing_key="document.ingest",
            task_serializer="json",
            accept_content=["json"],
        )

    def enqueue_document_job(self, *, job_id: str, trace_id: str, queue: str = "document.ingest") -> str:
        async_result = self._celery.send_task(
            DOCUMENT_PROCESS_TASK_NAME,
            kwargs={"job_id": job_id, "trace_id": trace_id},
            queue=queue,
            exchange=DOCUMENT_EXCHANGE_NAME,
            routing_key=queue,
            headers={"trace_id": trace_id},
        )
        return str(async_result.id)


@dataclass(slots=True)
class InMemoryTaskDispatcher:
    """슬라이스·동시성 테스트용 스레드 안전 메모리 작업 발행 대역."""

    dispatched: list[tuple[str, str, str]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def enqueue_document_job(self, *, job_id: str, trace_id: str, queue: str = "document.ingest") -> str:
        with self._lock:
            self.dispatched.append((job_id, trace_id, queue))
            return f"mem-task-{len(self.dispatched)}"


class InlineSubprocessTaskDispatcher:
    """브로커 없는 서버리스 Cloud Run(min=0, cpu_idle=true)용 요청 수명 내 격리 하위 프로세스 디스패처."""

    def __init__(self, *, max_concurrency: int = 2, timeout_seconds: float = 95.0) -> None:
        self._semaphore = threading.BoundedSemaphore(max(1, max_concurrency))
        self._timeout_seconds = max(10.0, timeout_seconds)

    def enqueue_document_job(self, *, job_id: str, trace_id: str, queue: str = "document.ingest") -> str:
        _ = queue
        if not self._semaphore.acquire(blocking=False):
            raise RuntimeError("인라인 작업 동시 실행 상한에 도달했습니다.")
        task_id = f"inline-{uuid.uuid4().hex[:12]}"
        try:
            proc = subprocess.Popen(  # noqa: S603
                [sys.executable, "-m", "document_worker.inline_job_runner", job_id, trace_id],
                close_fds=True,
            )
            wait_fn = getattr(proc, "wait", None)
            if callable(wait_fn):
                try:
                    wait_fn(timeout=self._timeout_seconds)
                except subprocess.TimeoutExpired:
                    kill_fn = getattr(proc, "kill", None)
                    if callable(kill_fn):
                        kill_fn()
                    wait_fn()
        finally:
            self._semaphore.release()
        return task_id


# ======== 노트 ========
# 1 문자열 태스크명 기반 계층 분리
#   설명: gateway-fastapi는 document_worker를 전혀 import하지 않으며 큐 이름과 태스크 이름 계약만으로 결합도를 0으로 유지한다.
#   관련: tests/architecture/test_architecture_fitness.py
