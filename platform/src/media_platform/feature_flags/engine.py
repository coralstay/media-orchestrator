# ---
# title: platform_feature_flags_engine
# description: 도메인 격리된 CNCF OpenFeature API/Client 수명주기와 설정 바인딩·전략 라우터·수명 감사를 통합하는 FeatureFlagEngine 파사드
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 테스트와 다중 설정 인스턴스가 전역 단일 OpenFeature 프로바이더를 덮어쓰지 않도록 도메인 격리된
#   OpenFeatureAPI/Client 조립과 설정 파싱·전략 라우터 생성·수명 감사를 일관된 진입점(FeatureFlagEngine)으로 캡슐화한다.
# [동작] FeatureFlagEngine.from_settings(PlatformSettings)가 오버라이드·권한 JSON을 안전 파싱하고
#   ProgrammableOpenFeatureProvider + AuditTelemetryHook을 openfeature.api 도메인에 바인딩해 OpenFeatureClient를 제공한다.
# [확인] tests/unit/test_openfeature_oop.py, tests/unit/test_feature_capabilities.py 및 gateway 슬라이스 테스트로 검증한다.
# [한계] 동적 도메인 인스턴스는 프로세스당 설정 조합 캐시 상한(32개) 안에서 재사용해 메모리 누수를 방지한다.
"""CNCF OpenFeature 도메인 격리 피처 플래그 엔진 파사드."""
from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Final

from openfeature import api as openfeature_api
from openfeature.client import OpenFeatureClient
from openfeature.evaluation_context import EvaluationContext
from openfeature.flag_evaluation import FlagEvaluationDetails
from openfeature.hook import Hook

from media_platform.feature_flags.definitions import (
    DEFAULT_FLAG_DEFINITIONS,
    DIAGNOSTICS_MODE_FLAG_KEY,
    FeatureFlagDefinition,
)
from media_platform.feature_flags.hooks import AuditTelemetryHook
from media_platform.feature_flags.lifecycle import FlagAuditViolation, FlagLifecycleAuditor
from media_platform.feature_flags.provider import ProgrammableOpenFeatureProvider
from media_platform.feature_flags.router import (
    DetailedDiagnosticsStrategy,
    DiagnosticsPayloadStrategy,
    FeatureStrategyRouter,
    StandardDiagnosticsStrategy,
)
from media_platform.settings import PlatformSettings

__all__ = [
    "FeatureFlagEngine",
    "parse_entitlements_json",
    "parse_feature_overrides",
]

_TRUTHY_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "on", "yes"})
_FALSY_VALUES: Final[frozenset[str]] = frozenset({"0", "false", "off", "no"})


def parse_feature_overrides(
    raw: str,
    known_keys: Mapping[str, FeatureFlagDefinition] = DEFAULT_FLAG_DEFINITIONS,
) -> dict[str, bool]:
    """쉼표 구분 `flag=on|off` 환경 변수 문자열을 검증된 불리언 사전으로 파싱한다."""
    overrides: dict[str, bool] = {}
    for entry in raw.split(","):
        cleaned = entry.strip()
        if not cleaned or "=" not in cleaned:
            continue
        key, value = cleaned.split("=", 1)
        flag_key = key.strip()
        val_lower = value.strip().lower()
        if flag_key not in known_keys:
            continue
        if val_lower in _TRUTHY_VALUES:
            overrides[flag_key] = True
        elif val_lower in _FALSY_VALUES:
            overrides[flag_key] = False
    return overrides


def _normalize_entitlement_entry(
    entry: object,
    known_keys: Mapping[str, FeatureFlagDefinition],
) -> dict[str, bool]:
    if isinstance(entry, list):
        return {item: True for item in entry if isinstance(item, str) and item in known_keys}
    if isinstance(entry, dict):
        return {
            key: value
            for key, value in entry.items()
            if isinstance(key, str) and key in known_keys and isinstance(value, bool)
        }
    return {}


def parse_entitlements_json(
    raw: str,
    known_keys: Mapping[str, FeatureFlagDefinition] = DEFAULT_FLAG_DEFINITIONS,
) -> dict[str, dict[str, bool]]:
    """주체/역할별 JSON 기능 권한 문자열을 안전하게 정규화한다(손상된 JSON은 fail-safe 무시)."""
    stripped = raw.strip()
    if not stripped:
        return {}
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    normalized: dict[str, dict[str, bool]] = {}
    for scope_key, entry in parsed.items():
        if not isinstance(scope_key, str):
            continue
        flag_map = _normalize_entitlement_entry(entry, known_keys)
        if flag_map:
            normalized[scope_key] = flag_map
    return normalized


class FeatureFlagEngine:
    """CNCF OpenFeature API · Provider · Hook · StrategyRouter를 묶는 객체지향 파사드."""

    def __init__(
        self,
        *,
        environment: str = "production",
        definitions: Mapping[str, FeatureFlagDefinition] | None = None,
        global_overrides: Mapping[str, bool] | None = None,
        entitlements: Mapping[str, Mapping[str, bool]] | None = None,
        hooks: Sequence[Hook] | None = None,
        domain: str | None = None,
    ) -> None:
        self._environment = environment
        self._domain = domain or f"media-orchestrator:{uuid.uuid4().hex[:12]}"
        self._audit_hook = AuditTelemetryHook()
        active_hooks: list[Hook] = list(hooks) if hooks is not None else [self._audit_hook]
        self._provider = ProgrammableOpenFeatureProvider(
            definitions=definitions,
            global_overrides=global_overrides,
            entitlements=entitlements,
            hooks=active_hooks,
        )
        openfeature_api.set_provider(self._provider, domain=self._domain)
        self._client: OpenFeatureClient = openfeature_api.get_client(domain=self._domain, version="0.2.0")
        self._auditor = FlagLifecycleAuditor()

    @classmethod
    def from_settings(
        cls,
        settings: PlatformSettings,
        *,
        definitions: Mapping[str, FeatureFlagDefinition] | None = None,
        domain: str | None = None,
    ) -> FeatureFlagEngine:
        active_defs = DEFAULT_FLAG_DEFINITIONS if definitions is None else definitions
        return cls(
            environment=settings.environment,
            definitions=active_defs,
            global_overrides=parse_feature_overrides(settings.feature_overrides, active_defs),
            entitlements=parse_entitlements_json(settings.principal_entitlements, active_defs),
            domain=domain,
        )

    @property
    def domain(self) -> str:
        return self._domain

    @property
    def environment(self) -> str:
        return self._environment

    @property
    def client(self) -> OpenFeatureClient:
        return self._client

    @property
    def provider(self) -> ProgrammableOpenFeatureProvider:
        return self._provider

    @property
    def audit_hook(self) -> AuditTelemetryHook:
        return self._audit_hook

    def build_context(
        self,
        *,
        principal: str,
        role: str,
        environment: str | None = None,
        extra_attributes: Mapping[str, bool | int | float | str] | None = None,
    ) -> EvaluationContext:
        attrs: dict[str, bool | int | float | str] = {
            "environment": environment or self._environment,
            "principal": principal,
            "role": role,
        }
        if extra_attributes:
            attrs.update(extra_attributes)
        return EvaluationContext(targeting_key=principal, attributes=attrs)

    def is_enabled(
        self,
        flag_key: str,
        *,
        principal: str,
        role: str,
        default_value: bool = False,
        extra_attributes: Mapping[str, bool | int | float | str] | None = None,
    ) -> bool:
        ctx = self.build_context(principal=principal, role=role, extra_attributes=extra_attributes)
        return self._client.get_boolean_value(flag_key, default_value, ctx)

    def evaluate_boolean_details(
        self,
        flag_key: str,
        *,
        principal: str,
        role: str,
        default_value: bool = False,
        extra_attributes: Mapping[str, bool | int | float | str] | None = None,
    ) -> FlagEvaluationDetails[bool]:
        ctx = self.build_context(principal=principal, role=role, extra_attributes=extra_attributes)
        return self._client.get_boolean_details(flag_key, default_value, ctx)

    def evaluate_string_details(
        self,
        flag_key: str,
        *,
        principal: str,
        role: str,
        default_value: str = "standard",
        extra_attributes: Mapping[str, bool | int | float | str] | None = None,
    ) -> FlagEvaluationDetails[str]:
        ctx = self.build_context(principal=principal, role=role, extra_attributes=extra_attributes)
        return self._client.get_string_details(flag_key, default_value, ctx)

    def diagnostics_strategy_router(self) -> FeatureStrategyRouter[DiagnosticsPayloadStrategy]:
        """진단 응답 전략(Standard vs Detailed)을 선택하는 OpenFeature 전략 라우터를 반환한다."""
        return FeatureStrategyRouter[DiagnosticsPayloadStrategy](
            client=self._client,
            flag_key=DIAGNOSTICS_MODE_FLAG_KEY,
            strategies={
                "standard": StandardDiagnosticsStrategy(),
                "detailed": DetailedDiagnosticsStrategy(),
            },
            default_variant="standard",
        )

    def audit_lifecycle(self, *, today: date | None = None) -> list[FlagAuditViolation]:
        """등록된 모든 피처 플래그 정의의 소유권 및 만료일 위반을 감사한다."""
        return self._auditor.audit(self._provider.definitions.values(), today=today)
