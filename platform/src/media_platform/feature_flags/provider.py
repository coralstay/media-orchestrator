# ---
# title: platform_feature_flags_provider
# description: CNCF OpenFeature AbstractProvider를 구현하는 $0/월 인프로세스 프로그래머블 규칙 평가 프로바이더
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 외부 유료 SaaS 피처 플래그 서비스 없이도 CNCF OpenFeature 표준 프로바이더 계약을 준수하면서
#   합성 규칙(ActivationRule) · 전역 오버라이드 · 역할/주체 권한을 결정론적 우선순위로 평가해야 한다.
#   향후 Unleash·flagd·LaunchDarkly 등 외부 백엔드로 전환할 때도 프로바이더 1개만 교체하면 비즈니스 코드는 무변경이다.
# [동작] ProgrammableOpenFeatureProvider(AbstractProvider)가 resolve_boolean_details / resolve_string_details 등
#   표준 메서드를 구현하고, 평가 우선순위(정의 규칙 → 전역 오버라이드[역할 경계 보호] → 역할/주체 권한)와
#   FlagMetadata·Reason·AuditTelemetryHook을 OpenFeature 표준 형식으로 반환한다.
# [확인] tests/unit/test_openfeature_oop.py 및 tests/unit/test_feature_capabilities.py로 검증한다.
# [한계] 인프로세스 메모리 저장소이므로 분산 멀티 리비전 실시간 핫리로드가 필요해지면 외부 OpenFeature Provider로 교체한다.
"""CNCF OpenFeature AbstractProvider 기반 프로그래머블 규칙 평가 프로바이더."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from openfeature.evaluation_context import EvaluationContext
from openfeature.exception import ErrorCode
from openfeature.flag_evaluation import FlagMetadata, FlagResolutionDetails, FlagValueType, Reason
from openfeature.hook import Hook
from openfeature.provider import AbstractProvider, Metadata

from media_platform.feature_flags.definitions import DEFAULT_FLAG_DEFINITIONS, FeatureFlagDefinition
from media_platform.feature_flags.hooks import AuditTelemetryHook

__all__ = ["ProgrammableOpenFeatureProvider"]


def _build_flag_metadata(definition: FeatureFlagDefinition, *, matched_rule: str) -> FlagMetadata:
    metadata: dict[str, bool | int | float | str] = {
        "category": definition.category.value,
        "owner": definition.owner,
        "matched_rule": matched_rule,
    }
    if definition.expires_at is not None:
        metadata["expires_at"] = definition.expires_at.isoformat()
    return metadata


class ProgrammableOpenFeatureProvider(AbstractProvider):
    """$0/월 인프로세스 객체지향 규칙 평가 OpenFeature 프로바이더."""

    def __init__(
        self,
        *,
        definitions: Mapping[str, FeatureFlagDefinition] | None = None,
        global_overrides: Mapping[str, bool] | None = None,
        entitlements: Mapping[str, Mapping[str, bool]] | None = None,
        hooks: Sequence[Hook] | None = None,
        provider_name: str = "media-orchestrator-programmable-provider",
    ) -> None:
        super().__init__()
        source_defs = DEFAULT_FLAG_DEFINITIONS if definitions is None else definitions
        self._definitions: dict[str, FeatureFlagDefinition] = dict(source_defs)
        self._global_overrides: dict[str, bool] = dict(global_overrides or {})
        self._entitlements: dict[str, dict[str, bool]] = {
            k: dict(v) for k, v in (entitlements or {}).items()
        }
        self._hooks: list[Hook] = list(hooks) if hooks is not None else [AuditTelemetryHook()]
        self._metadata = Metadata(name=provider_name)

    def get_metadata(self) -> Metadata:
        return self._metadata

    def get_provider_hooks(self) -> list[Hook]:
        return list(self._hooks)

    @property
    def definitions(self) -> Mapping[str, FeatureFlagDefinition]:
        return MappingProxyType(self._definitions)

    def register_definition(self, definition: FeatureFlagDefinition) -> None:
        """런타임/테스트에서 새로운 1급 피처 플래그 정의 객체를 등록하거나 교체한다."""
        self._definitions[definition.key] = definition

    def _resolve_entitlement_override(
        self,
        flag_key: str,
        context: EvaluationContext,
    ) -> tuple[bool, str] | None:
        role = str(context.attributes.get("role", "")).strip()
        principal = (context.targeting_key or str(context.attributes.get("principal", ""))).strip()
        resolved: tuple[bool, str] | None = None
        for lookup_key in (role, f"role:{role}" if role else "", principal):
            if not lookup_key:
                continue
            scoped = self._entitlements.get(lookup_key)
            if scoped is not None and flag_key in scoped:
                resolved = (scoped[flag_key], f"entitlement:{lookup_key}")
        return resolved

    def _evaluate_boolean_policy(
        self,
        definition: FeatureFlagDefinition,
        context: EvaluationContext,
    ) -> tuple[bool, Reason, str]:
        role = str(context.attributes.get("role", "")).strip()
        decision = definition.default_rule.evaluate(definition.key, context)
        value = decision.matched
        reason = decision.reason
        rule_name = decision.rule_name

        if definition.key in self._global_overrides and definition.is_role_allowed(role):
            value = self._global_overrides[definition.key]
            reason = Reason.STATIC
            rule_name = "global_override"

        entitlement = self._resolve_entitlement_override(definition.key, context)
        if entitlement is not None:
            value, rule_name = entitlement
            reason = Reason.TARGETING_MATCH

        return value, reason, rule_name

    def resolve_boolean_details(
        self,
        flag_key: str,
        default_value: bool,
        evaluation_context: EvaluationContext | None = None,
    ) -> FlagResolutionDetails[bool]:
        definition = self._definitions.get(flag_key)
        if definition is None:
            return FlagResolutionDetails(
                value=default_value,
                reason=Reason.ERROR,
                error_code=ErrorCode.FLAG_NOT_FOUND,
                error_message=f"미등록 피처 플래그 키: {flag_key}",
            )
        ctx = evaluation_context or EvaluationContext()
        value, reason, matched_rule = self._evaluate_boolean_policy(definition, ctx)
        variant = definition.enabled_variant if value else definition.disabled_variant
        return FlagResolutionDetails(
            value=value,
            variant=variant,
            reason=reason,
            flag_metadata=_build_flag_metadata(definition, matched_rule=matched_rule),
        )

    def resolve_string_details(
        self,
        flag_key: str,
        default_value: str,
        evaluation_context: EvaluationContext | None = None,
    ) -> FlagResolutionDetails[str]:
        definition = self._definitions.get(flag_key)
        if definition is None:
            return FlagResolutionDetails(
                value=default_value,
                reason=Reason.ERROR,
                error_code=ErrorCode.FLAG_NOT_FOUND,
                error_message=f"미등록 문자열 피처 플래그 키: {flag_key}",
            )
        ctx = evaluation_context or EvaluationContext()
        enabled, reason, matched_rule = self._evaluate_boolean_policy(definition, ctx)
        chosen_key = definition.enabled_variant if enabled else definition.disabled_variant
        resolved_value = definition.variants.get(chosen_key, chosen_key or definition.default_variant or default_value)
        return FlagResolutionDetails(
            value=resolved_value,
            variant=chosen_key,
            reason=reason,
            flag_metadata=_build_flag_metadata(definition, matched_rule=matched_rule),
        )

    def resolve_integer_details(
        self,
        flag_key: str,
        default_value: int,
        evaluation_context: EvaluationContext | None = None,
    ) -> FlagResolutionDetails[int]:
        _ = (flag_key, evaluation_context)
        return FlagResolutionDetails(value=default_value, reason=Reason.DEFAULT)

    def resolve_float_details(
        self,
        flag_key: str,
        default_value: float,
        evaluation_context: EvaluationContext | None = None,
    ) -> FlagResolutionDetails[float]:
        _ = (flag_key, evaluation_context)
        return FlagResolutionDetails(value=default_value, reason=Reason.DEFAULT)

    def resolve_object_details(
        self,
        flag_key: str,
        default_value: Sequence[FlagValueType] | Mapping[str, FlagValueType],
        evaluation_context: EvaluationContext | None = None,
    ) -> FlagResolutionDetails[Sequence[FlagValueType] | Mapping[str, FlagValueType]]:
        _ = (flag_key, evaluation_context)
        return FlagResolutionDetails(value=default_value, reason=Reason.DEFAULT)
