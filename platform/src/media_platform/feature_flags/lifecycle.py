# ---
# title: platform_feature_flags_lifecycle
# description: 임시 피처 플래그(RELEASE · EXPERIMENT)의 소유자 누락과 만료일 경과를 지속적 통합 단계에서 차단하는 수명 감사기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 임시 출시·실험 플래그가 정리되지 않고 코드베이스에 방치되면 Knight Capital 사고 유형의 좀비 분기와
#   테스트 조합 폭발이 발생한다. 만료일과 소유자 존재를 기계적으로 감사해 기술 부채를 차단한다.
# [동작] FlagLifecycleAuditor.audit()이 전체 FeatureFlagDefinition 목록을 검사해 소유자 공백,
#   단기 수명 플래그 만료일 누락, 기준 일자 대비 만료 초과 위반(FlagAuditViolation) 목록을 반환한다.
# [확인] tests/unit/test_openfeature_oop.py의 수명 감사 단위·정책 테스트로 검증한다.
# [한계] 만료 연장 자체는 PR 리뷰로 승인해야 하며, 실제 운영 트래픽 잔존 여부는 AuditTelemetryHook 로그로 확인한다.
"""임시 피처 플래그 만료·소유권 자동 감사기(FlagLifecycleAuditor)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from media_platform.feature_flags.definitions import FeatureFlagDefinition

__all__ = ["FlagAuditViolation", "FlagLifecycleAuditor"]


@dataclass(frozen=True)
class FlagAuditViolation:
    """피처 플래그 수명 정책 위반 항목."""

    flag_key: str
    code: str
    message: str


class FlagLifecycleAuditor:
    """피처 플래그 정의 집합의 소유권·만료일 불변식을 검증하는 감사기."""

    def audit(
        self,
        definitions: Iterable[FeatureFlagDefinition],
        *,
        today: date | None = None,
    ) -> list[FlagAuditViolation]:
        reference_date = today or datetime.now(tz=UTC).date()
        violations: list[FlagAuditViolation] = []
        for definition in definitions:
            if not definition.owner.strip():
                violations.append(
                    FlagAuditViolation(
                        flag_key=definition.key,
                        code="FLAG_MISSING_OWNER",
                        message=f"플래그 '{definition.key}'에 책임 소유자(owner)가 지정되지 않았습니다.",
                    )
                )
            if definition.category.requires_expiration:
                if definition.expires_at is None:
                    violations.append(
                        FlagAuditViolation(
                            flag_key=definition.key,
                            code="TEMP_FLAG_MISSING_EXPIRATION",
                            message=(
                                f"임시 플래그 '{definition.key}'({definition.category.value})는 "
                                "반드시 만료일(expires_at)을 선언해야 합니다."
                            ),
                        )
                    )
                elif definition.expires_at < reference_date:
                    violations.append(
                        FlagAuditViolation(
                            flag_key=definition.key,
                            code="TEMP_FLAG_EXPIRED",
                            message=(
                                f"임시 플래그 '{definition.key}'의 만료일({definition.expires_at.isoformat()})이 "
                                f"기준일({reference_date.isoformat()})을 초과했습니다. 정리하거나 정식 승격하세요."
                            ),
                        )
                    )
        return violations
