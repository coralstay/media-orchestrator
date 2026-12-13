# ---
# title: platform_observability
# description: structlog 구조화 JSON 로깅, OpenTelemetry 분산 추적, Prometheus 이상탐지 메트릭 계측 모듈
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 고객사 운영 장애 시 로그·지표·분산 추적(trace_id)을 하나의 상관 키로 묶어야 원인 분석과
#   Prometheus 기반 이상 탐지(지연 급등·실패 격리 대기열 적체·보안 공격 폭주)가 가능하다.
#   참고: 『데브옵스 엔지니어를 위한 실전 관찰 가능성 엔지니어링』, 『프로메테우스 오픈소스 모니터링 시스템』.
# [동작] configure_logging(JSON 구조화 로그), get_tracer(OpenTelemetry), Prometheus 카운터·히스토그램·게이지,
#   render_prometheus_metrics()를 제공한다.
# [확인] gateway-fastapi/tests 슬라이스 테스트에서 /metrics 노출과 trace_id 로깅을 검증한다.
# [한계] OTLP 외부 수집기 전송은 환경 변수 설정 시 확장하며 기본은 표준 출력 JSON + Prometheus 풀 방식을 쓴다.
"""구조화 JSON 로깅(structlog), 분산 추적(OpenTelemetry) 및 Prometheus 메트릭 계측기."""
from __future__ import annotations

import logging
import re
import sys
import uuid
from collections.abc import MutableMapping
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

__all__ = [
    "CONTENT_TYPE_LATEST",
    "METRICS_REGISTRY",
    "MetricsBundle",
    "configure_logging",
    "get_logger",
    "get_metrics",
    "get_tracer",
    "new_trace_id",
    "redact_sensitive_event",
    "render_prometheus_metrics",
]

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "password",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "credential",
)
_BEARER_TOKEN_RE = re.compile(r"(Bearer\s+)[^\s,;\"']+", re.IGNORECASE)


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", value)
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if _is_sensitive_key(str(k)) else _redact_value(v)) for k, v in value.items()}
    return value


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(token in lowered for token in _SENSITIVE_KEY_TOKENS)


def redact_sensitive_event(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """구조화 로그 출력 직전 비밀번호·API 키·Bearer 토큰이 평문으로 새지 않도록 자동 마스킹한다."""
    for key in list(event_dict.keys()):
        if _is_sensitive_key(str(key)):
            event_dict[key] = "[REDACTED]"
        else:
            event_dict[key] = _redact_value(event_dict[key])
    return event_dict

METRICS_REGISTRY = CollectorRegistry(auto_describe=True)


class MetricsBundle:  # ---- 1
    """도큐먼트 파이프라인 이상 탐지 및 성능 계측용 Prometheus 메트릭 묶음."""

    def __init__(self, registry: CollectorRegistry) -> None:
        self.jobs_submitted = Counter(
            "document_jobs_submitted_total",
            "제출된 도큐먼트 처리 작업 수",
            ["extractor", "vlm_backend"],
            registry=registry,
        )
        self.jobs_completed = Counter(
            "document_jobs_completed_total",
            "종료된 도큐먼트 처리 작업 수",
            ["final_state", "error_category"],
            registry=registry,
        )
        self.security_blocks = Counter(
            "document_security_blocks_total",
            "보안 정책(악성 PDF 태그·심볼릭 링크·경로 탈출)으로 차단된 요청 수",
            ["error_code"],
            registry=registry,
        )
        self.dlq_messages = Counter(
            "document_dlq_messages_total",
            "실패 격리 대기열(Dead Letter Queue)로 이동한 작업 수",
            ["error_code"],
            registry=registry,
        )
        self.retries = Counter(
            "document_job_retries_total",
            "일시 오류로 재시도 예약된 횟수",
            ["error_code"],
            registry=registry,
        )
        self.queue_wait_seconds = Histogram(
            "document_queue_wait_seconds",
            "작업 접수부터 워커 실행 시작까지의 대기 시간(초)",
            buckets=(0.05, 0.2, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0, 60.0, 180.0),
            registry=registry,
        )
        self.stage_duration_seconds = Histogram(
            "document_stage_duration_seconds",
            "문서 파이프라인 단계별 처리 지연 시간(초)",
            ["stage"],
            buckets=(0.01, 0.05, 0.2, 0.5, 1.0, 3.0, 10.0, 30.0, 60.0, 180.0),
            registry=registry,
        )
        self.worker_peak_rss_mb = Gauge(
            "document_worker_peak_rss_mb",
            "최근 완료 작업의 워커 피크 실제 메모리 점유량(MiB)",
            registry=registry,
        )
        self.in_flight_jobs = Gauge(
            "document_worker_in_flight_jobs",
            "현재 워커가 동시 처리 중인 문서 작업 수",
            registry=registry,
        )


_METRICS = MetricsBundle(METRICS_REGISTRY)
_TRACING_CONFIGURED = False


def get_metrics() -> MetricsBundle:
    """단일 Prometheus 메트릭 번들 인스턴스를 반환한다."""
    return _METRICS


def render_prometheus_metrics() -> tuple[bytes, str]:
    """Prometheus 스크래핑 응답 바이트와 Content-Type 헤더를 반환한다."""
    return generate_latest(METRICS_REGISTRY), CONTENT_TYPE_LATEST


def new_trace_id() -> str:
    """요청·큐·워커 전 구간을 관통하는 상관 추적 식별자를 생성한다."""
    return uuid.uuid4().hex


def configure_logging(service_name: str = "media-orchestrator", log_level: str = "INFO") -> None:  # ---- 2
    """Google Cloud Logging 및 온프레미스 수집기와 호환되는 단일 행 JSON 구조화 로깅을 설정한다."""
    global _TRACING_CONFIGURED
    level_value = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level_value, force=True)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            redact_sensitive_event,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    if not _TRACING_CONFIGURED:
        provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        trace.set_tracer_provider(provider)
        _TRACING_CONFIGURED = True


def get_logger(name: str) -> Any:
    """지정된 모듈 이름의 구조화 로거를 반환한다."""
    return structlog.get_logger(name)


def get_tracer(name: str) -> trace.Tracer:
    """지정된 컴포넌트 이름의 OpenTelemetry 트레이서를 반환한다."""
    return trace.get_tracer(name)


# ======== 노트 ========
# 1 이상 탐지 대응 메트릭 설계
#   설명: deploy/observability/prometheus/alerts.yml의 오류율·지연·DLQ 적체·보안 공격 탐지 규칙이 이 메트릭 이름과 1:1로 대응한다.
#   관련: deploy/observability/prometheus/alerts.yml
# 2 구조화 JSON 로깅
#   설명: Google Cloud Logging과 온프레미스 로그 수집기가 별도 정규식 파싱 없이 trace_id·job_id·error_code를 색인할 수 있게 JSON으로 출력한다.
