# ---
# title: platform_feature_flags_hooks
# description: CNCF OpenFeature 평가 생명주기(before/after/error/finally_after)에 구조화 감사 로그와 메트릭을 결합하는 Hook 구현체
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 비즈니스 도메인 코드마다 로그·감사 추적을 직접 심으면 결합도가 높아지고 누락이 생긴다.
#   CNCF OpenFeature 공식 Hook 인터페이스로 모든 플래그 평가의 이유·변형·오류를 횡단 관심사로 일괄 기록한다.
# [동작] AuditTelemetryHook이 before/after/error/finally_after를 구현해 structlog 이벤트 출력과
#   스레드 안전 최근 평가 이력(유한 deque) 및 플래그별 평가 횟수 집계를 제공한다.
# [확인] tests/unit/test_openfeature_oop.py에서 OpenFeatureClient를 통한 실제 Hook 호출·오류 추적을 단언한다.
# [한계] 프로세스 내 유한 버퍼(max_records)만 유지하며, 장기 영구 감사는 stdout JSON 로그 수집기(Cloud Logging)에 위임한다.
"""CNCF OpenFeature 공식 Hook 기반 감사·관측성 횡단 관심사 구현."""
from __future__ import annotations

import threading
from collections import Counter, deque
from dataclasses import dataclass

from openfeature.evaluation_context import EvaluationContext
from openfeature.flag_evaluation import FlagEvaluationDetails, FlagValueType
from openfeature.hook import Hook, HookContext, HookHints

from media_platform.observability import get_logger

__all__ = ["AuditRecord", "AuditTelemetryHook"]


@dataclass(frozen=True)
class AuditRecord:
    """단일 OpenFeature 플래그 평가 감사 스냅샷."""

    flag_key: str
    value: object
    variant: str | None
    reason: str
    error_code: str | None
    targeting_key: str | None


class AuditTelemetryHook(Hook):
    """OpenFeature 평가 생명주기 4단계(before/after/error/finally_after) 감사 훅."""

    def __init__(self, *, max_records: int = 256, emit_logs: bool = True) -> None:
        self._max_records = max_records
        self._emit_logs = emit_logs
        self._lock = threading.Lock()
        self._records: deque[AuditRecord] = deque(maxlen=max_records)
        self._counts: Counter[tuple[str, str]] = Counter()
        self._error_count = 0
        self._finally_count = 0
        self._log = get_logger("media_platform.openfeature")

    def before(self, hook_context: HookContext, hints: HookHints) -> EvaluationContext | None:
        _ = (hook_context, hints)
        return None

    def after(
        self,
        hook_context: HookContext,
        details: FlagEvaluationDetails[FlagValueType],
        hints: HookHints,
    ) -> None:
        _ = hints
        reason_str = str(details.reason or "UNKNOWN")
        targeting_key = hook_context.evaluation_context.targeting_key
        record = AuditRecord(
            flag_key=details.flag_key,
            value=details.value,
            variant=details.variant,
            reason=reason_str,
            error_code=str(details.error_code) if details.error_code else None,
            targeting_key=targeting_key,
        )
        with self._lock:
            self._records.append(record)
            self._counts[(details.flag_key, reason_str)] += 1
        if self._emit_logs:
            self._log.debug(
                "feature_flag_evaluated",
                flag_key=record.flag_key,
                value=record.value,
                variant=record.variant,
                reason=record.reason,
                targeting_key=record.targeting_key,
            )

    def error(self, hook_context: HookContext, exception: Exception, hints: HookHints) -> None:
        _ = hints
        with self._lock:
            self._error_count += 1
        if self._emit_logs:
            self._log.warning(
                "feature_flag_evaluation_error",
                flag_key=hook_context.flag_key,
                error=str(exception),
            )

    def finally_after(
        self,
        hook_context: HookContext,
        details: FlagEvaluationDetails[FlagValueType],
        hints: HookHints,
    ) -> None:
        _ = (hook_context, details, hints)
        with self._lock:
            self._finally_count += 1

    def recent_records(self) -> tuple[AuditRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def evaluation_counts(self) -> dict[tuple[str, str], int]:
        with self._lock:
            return dict(self._counts)

    @property
    def error_count(self) -> int:
        with self._lock:
            return self._error_count

    @property
    def finally_count(self) -> int:
        with self._lock:
            return self._finally_count
