# ---
# title: platform_feature_flags_rules
# description: CNCF OpenFeature EvaluationContext 위에서 합성 가능한 객체지향 피처 활성화 규칙(Specification · Composite 패턴) 계층
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 단순 문자열 사전 조회와 중첩 if 분기는 역할·환경·주체·점진적 비율 조건이 결합될수록 조합 폭발과 유지보수 붕괴를 만든다.
#   규칙을 불변 객체와 불 대수 합성자(&, |, ~)로 모델링해 OpenFeature 프로바이더 내부 평가를 선언적이고 테스트 가능하게 만든다.
# [동작] ActivationRule 추상 기반 클래스와 Always/Never/Environment/Role/PrincipalAllowlist/PercentageRollout/AttributeEquals
#   규칙 및 And/Or/Not 합성 규칙을 제공하며, SHA-256 결정론적 단조 버킷팅(0..99)으로 비율 확장 시 사용자 플립을 방지한다.
# [확인] tests/unit/test_openfeature_oop.py, ruff check, mypy, source-header lint --strict로 검증한다.
# [한계] 시간 창(TimeWindow)이나 외부 실시간 데이터베이스 세그먼트 조회 규칙은 추후 ActivationRule 하위 클래스로 확장한다.
"""CNCF OpenFeature EvaluationContext용 합성 가능 객체지향 활성화 규칙 계층."""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass

from openfeature.evaluation_context import EvaluationContext
from openfeature.flag_evaluation import Reason

__all__ = [
    "ActivationRule",
    "AlwaysRule",
    "AndRule",
    "AttributeEqualsRule",
    "EnvironmentRule",
    "NeverRule",
    "NotRule",
    "OrRule",
    "PercentageRolloutRule",
    "PrincipalAllowlistRule",
    "RoleRule",
    "RuleDecision",
    "compute_rollout_bucket",
]


@dataclass(frozen=True)
class RuleDecision:
    """활성화 규칙 평가 결과(일치 여부, OpenFeature Reason, 감사 추적 설명)."""

    matched: bool
    reason: Reason
    rule_name: str


def compute_rollout_bucket(flag_key: str, targeting_key: str) -> int:
    """플래그 키와 주체 키의 SHA-256 해시로 결정론적·단조적 버킷(0..99)을 계산한다."""
    digest = hashlib.sha256(f"{flag_key}:{targeting_key}".encode()).digest()
    return int.from_bytes(digest[:8], "big") % 100


class ActivationRule(ABC):
    """Specification / Composite 패턴 기반 피처 활성화 규칙 추상 기반 클래스."""

    @abstractmethod
    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        """주어진 OpenFeature EvaluationContext에 대해 규칙 일치 여부를 평가한다."""

    def __and__(self, other: ActivationRule) -> ActivationRule:
        return AndRule(left=self, right=other)

    def __or__(self, other: ActivationRule) -> ActivationRule:
        return OrRule(left=self, right=other)

    def __invert__(self) -> ActivationRule:
        return NotRule(inner=self)


@dataclass(frozen=True)
class AlwaysRule(ActivationRule):
    """항상 활성(STATIC)으로 평가되는 상수 규칙."""

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        _ = (flag_key, context)
        return RuleDecision(matched=True, reason=Reason.STATIC, rule_name="always")


@dataclass(frozen=True)
class NeverRule(ActivationRule):
    """항상 비활성(STATIC)으로 평가되는 상수 규칙."""

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        _ = (flag_key, context)
        return RuleDecision(matched=False, reason=Reason.STATIC, rule_name="never")


@dataclass(frozen=True)
class EnvironmentRule(ActivationRule):
    """실행 환경 속성(`environment`)이 허용 집합에 속하는지 평가한다."""

    allowed_environments: frozenset[str]

    @classmethod
    def of(cls, *environments: str) -> EnvironmentRule:
        normalized = frozenset(env.strip().lower() for env in environments if env.strip())
        return cls(allowed_environments=normalized)

    @classmethod
    def production(cls) -> EnvironmentRule:
        return cls.of("prod", "production")

    @classmethod
    def non_production(cls) -> ActivationRule:
        return ~cls.production()

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        _ = flag_key
        raw_env = str(context.attributes.get("environment", "")).strip().lower()
        matched = raw_env in self.allowed_environments
        return RuleDecision(
            matched=matched,
            reason=Reason.TARGETING_MATCH if matched else Reason.DEFAULT,
            rule_name=f"environment({','.join(sorted(self.allowed_environments))})",
        )


@dataclass(frozen=True)
class RoleRule(ActivationRule):
    """접속 주체 역할 속성(`role`)이 허용 역할 집합에 속하는지 평가한다."""

    allowed_roles: frozenset[str]

    @classmethod
    def of(cls, *roles: str) -> RoleRule:
        return cls(allowed_roles=frozenset(r.strip().lower() for r in roles if r.strip()))

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        _ = flag_key
        role = str(context.attributes.get("role", "")).strip().lower()
        matched = role in self.allowed_roles
        return RuleDecision(
            matched=matched,
            reason=Reason.TARGETING_MATCH if matched else Reason.DEFAULT,
            rule_name=f"role({','.join(sorted(self.allowed_roles))})",
        )


@dataclass(frozen=True)
class PrincipalAllowlistRule(ActivationRule):
    """OpenFeature targeting_key(또는 principal 속성)가 명시적 허용 목록에 포함되는지 평가한다."""

    allowed_principals: frozenset[str]

    @classmethod
    def of(cls, principals: Iterable[str]) -> PrincipalAllowlistRule:
        return cls(allowed_principals=frozenset(p.strip() for p in principals if p.strip()))

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        _ = flag_key
        principal = context.targeting_key or str(context.attributes.get("principal", ""))
        matched = principal in self.allowed_principals
        return RuleDecision(
            matched=matched,
            reason=Reason.TARGETING_MATCH if matched else Reason.DEFAULT,
            rule_name="principal_allowlist",
        )


@dataclass(frozen=True)
class PercentageRolloutRule(ActivationRule):
    """결정론적 SHA-256 단조 버킷팅 기반 점진적 비율 노출 규칙(0..100%)."""

    percentage: int

    def __post_init__(self) -> None:
        if not 0 <= self.percentage <= 100:
            raise ValueError(f"percentage는 0..100 정수여야 합니다: {self.percentage}")

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        if self.percentage == 0:
            return RuleDecision(matched=False, reason=Reason.SPLIT, rule_name="percentage(0%)")
        if self.percentage == 100:
            return RuleDecision(matched=True, reason=Reason.SPLIT, rule_name="percentage(100%)")
        targeting_key = (context.targeting_key or str(context.attributes.get("principal", ""))).strip()
        if not targeting_key:
            return RuleDecision(matched=False, reason=Reason.DEFAULT, rule_name=f"percentage({self.percentage}%:no-key)")
        bucket = compute_rollout_bucket(flag_key, targeting_key)
        matched = bucket < self.percentage
        return RuleDecision(
            matched=matched,
            reason=Reason.SPLIT,
            rule_name=f"percentage({self.percentage}%:bucket={bucket})",
        )


@dataclass(frozen=True)
class AttributeEqualsRule(ActivationRule):
    """임의의 EvaluationContext 속성 값이 허용 집합과 일치하는지 평가하는 범용 확장 규칙."""

    attribute: str
    allowed_values: frozenset[str]

    @classmethod
    def of(cls, attribute: str, *values: str) -> AttributeEqualsRule:
        return cls(attribute=attribute, allowed_values=frozenset(values))

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        _ = flag_key
        actual = context.attributes.get(self.attribute)
        matched = actual is not None and str(actual) in self.allowed_values
        return RuleDecision(
            matched=matched,
            reason=Reason.TARGETING_MATCH if matched else Reason.DEFAULT,
            rule_name=f"attr({self.attribute})",
        )


@dataclass(frozen=True)
class AndRule(ActivationRule):
    """두 규칙이 모두 참일 때만 활성화하는 논리곱 합성 규칙."""

    left: ActivationRule
    right: ActivationRule

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        left_res = self.left.evaluate(flag_key, context)
        if not left_res.matched:
            return RuleDecision(matched=False, reason=left_res.reason, rule_name=f"({left_res.rule_name} AND ...)")
        right_res = self.right.evaluate(flag_key, context)
        reason = Reason.SPLIT if Reason.SPLIT in (left_res.reason, right_res.reason) else right_res.reason
        return RuleDecision(
            matched=right_res.matched,
            reason=reason,
            rule_name=f"({left_res.rule_name} AND {right_res.rule_name})",
        )


@dataclass(frozen=True)
class OrRule(ActivationRule):
    """두 규칙 중 하나라도 참이면 활성화하는 논리합 합성 규칙."""

    left: ActivationRule
    right: ActivationRule

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        left_res = self.left.evaluate(flag_key, context)
        if left_res.matched:
            return RuleDecision(matched=True, reason=left_res.reason, rule_name=f"({left_res.rule_name} OR ...)")
        right_res = self.right.evaluate(flag_key, context)
        return RuleDecision(
            matched=right_res.matched,
            reason=right_res.reason,
            rule_name=f"({left_res.rule_name} OR {right_res.rule_name})",
        )


@dataclass(frozen=True)
class NotRule(ActivationRule):
    """하위 규칙의 판정을 반전하는 논리부정 합성 규칙."""

    inner: ActivationRule

    def evaluate(self, flag_key: str, context: EvaluationContext) -> RuleDecision:
        res = self.inner.evaluate(flag_key, context)
        matched = not res.matched
        reason = Reason.STATIC if res.reason == Reason.STATIC else (Reason.TARGETING_MATCH if matched else Reason.DEFAULT)
        return RuleDecision(matched=matched, reason=reason, rule_name=f"NOT({res.rule_name})")
