# ---
# title: platform_feature_flags_init
# description: CNCF OpenFeature 객체지향 피처 플래그 패키지 공개 API
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 호출자가 내부 모듈 경로 대신 media_platform.feature_flags 단일 네임스페이스에서 규칙·정의·프로바이더·훅·라우터·엔진을 일관되게 가져오게 한다.
# [동작] OpenFeature 표준 구현체와 합성 규칙·전략 라우터·수명 감사기 공개 심볼을 재노출한다.
# [확인] tests/unit/test_openfeature_oop.py 및 tests/architecture/test_architecture_fitness.py로 검증한다.
# [한계] 하위 호환 함수(resolve_capabilities, is_feature_enabled)는 media_platform.features 모듈에서 제공한다.
"""CNCF OpenFeature 기반 객체지향 피처 플래그 서브패키지."""
from __future__ import annotations

from media_platform.feature_flags.definitions import (
    DEFAULT_FLAG_DEFINITIONS,
    DIAGNOSTICS_MODE_FLAG_KEY,
    FeatureCategory,
    FeatureFlagDefinition,
)
from media_platform.feature_flags.engine import FeatureFlagEngine
from media_platform.feature_flags.hooks import AuditRecord, AuditTelemetryHook
from media_platform.feature_flags.lifecycle import FlagAuditViolation, FlagLifecycleAuditor
from media_platform.feature_flags.provider import ProgrammableOpenFeatureProvider
from media_platform.feature_flags.router import (
    DetailedDiagnosticsStrategy,
    DiagnosticsInput,
    DiagnosticsPayloadStrategy,
    FeatureStrategyRouter,
    StandardDiagnosticsStrategy,
)
from media_platform.feature_flags.rules import (
    ActivationRule,
    AlwaysRule,
    AndRule,
    AttributeEqualsRule,
    EnvironmentRule,
    NeverRule,
    NotRule,
    OrRule,
    PercentageRolloutRule,
    PrincipalAllowlistRule,
    RoleRule,
    RuleDecision,
    compute_rollout_bucket,
)

__all__ = [
    "DEFAULT_FLAG_DEFINITIONS",
    "DIAGNOSTICS_MODE_FLAG_KEY",
    "ActivationRule",
    "AlwaysRule",
    "AndRule",
    "AttributeEqualsRule",
    "AuditRecord",
    "AuditTelemetryHook",
    "DetailedDiagnosticsStrategy",
    "DiagnosticsInput",
    "DiagnosticsPayloadStrategy",
    "EnvironmentRule",
    "FeatureCategory",
    "FeatureFlagDefinition",
    "FeatureFlagEngine",
    "FeatureStrategyRouter",
    "FlagAuditViolation",
    "FlagLifecycleAuditor",
    "NeverRule",
    "NotRule",
    "OrRule",
    "PercentageRolloutRule",
    "PrincipalAllowlistRule",
    "ProgrammableOpenFeatureProvider",
    "RoleRule",
    "RuleDecision",
    "StandardDiagnosticsStrategy",
    "compute_rollout_bucket",
]
