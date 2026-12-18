# ---
# title: test_openfeature_oop
# description: CNCF OpenFeature 프로바이더·합성 규칙·단조 비율 버킷팅·AuditTelemetryHook·전략 라우터·수명 감사기 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] CNCF OpenFeature 기반 객체지향 피처 플래그 설계(Specification/Composite 규칙, 단조 SHA-256 비율,
#   Hook 횡단 관측, Strategy 패턴 라우터, 임시 플래그 만료 감사)가 회귀 없이 동작함을 증명해야 한다.
# [동작] 규칙 조합(&, |, ~), 1->5->25->50->100% 단조성, OpenFeatureClient 표준 평가·오류코드·메타데이터,
#   AuditTelemetryHook 4단계 호출, FeatureStrategyRouter 다형성, FlagLifecycleAuditor 만료 위반 탐지를 단언한다.
# [확인] .venv/bin/pytest -v -m unit tests/unit/test_openfeature_oop.py, ruff check, mypy로 검증한다.
# [한계] 외부 네트워크형 OpenFeature 프로바이더(flagd/Unleash) 연동은 실제 프로바이더 교체 시 통합 테스트로 확장한다.
"""CNCF OpenFeature 객체지향 피처 플래그 단위·계약 테스트."""
from __future__ import annotations

from datetime import date

import pytest
from openfeature.evaluation_context import EvaluationContext
from openfeature.exception import ErrorCode
from openfeature.flag_evaluation import Reason

from media_platform.feature_flags import (
    DEFAULT_FLAG_DEFINITIONS,
    DIAGNOSTICS_MODE_FLAG_KEY,
    AlwaysRule,
    AttributeEqualsRule,
    AuditTelemetryHook,
    DetailedDiagnosticsStrategy,
    EnvironmentRule,
    FeatureCategory,
    FeatureFlagDefinition,
    FeatureFlagEngine,
    FeatureStrategyRouter,
    FlagLifecycleAuditor,
    NeverRule,
    PercentageRolloutRule,
    PrincipalAllowlistRule,
    ProgrammableOpenFeatureProvider,
    RoleRule,
    StandardDiagnosticsStrategy,
    compute_rollout_bucket,
)
from media_platform.features import is_feature_enabled
from media_platform.settings import AuthMode, PlatformSettings


@pytest.mark.unit
def test_activation_rule_boolean_algebra_and_attribute_composition() -> None:
    rule = (
        EnvironmentRule.production()
        & (RoleRule.of("admin") | PrincipalAllowlistRule.of(["client:vip-1"]))
        & ~AttributeEqualsRule.of("tier", "blocked")
    )

    vip_ctx = EvaluationContext(
        targeting_key="client:vip-1",
        attributes={"environment": "production", "role": "client", "tier": "pro"},
    )
    blocked_vip_ctx = EvaluationContext(
        targeting_key="client:vip-1",
        attributes={"environment": "production", "role": "client", "tier": "blocked"},
    )
    admin_ctx = EvaluationContext(
        targeting_key="admin:ops-1",
        attributes={"environment": "prod", "role": "admin", "tier": "internal"},
    )
    regular_ctx = EvaluationContext(
        targeting_key="client:user-2",
        attributes={"environment": "production", "role": "client", "tier": "pro"},
    )
    dev_ctx = EvaluationContext(
        targeting_key="admin:ops-1",
        attributes={"environment": "development", "role": "admin"},
    )

    assert rule.evaluate("demo", vip_ctx).matched is True
    assert rule.evaluate("demo", admin_ctx).matched is True
    assert rule.evaluate("demo", blocked_vip_ctx).matched is False
    assert rule.evaluate("demo", regular_ctx).matched is False
    assert rule.evaluate("demo", dev_ctx).matched is False

    assert AlwaysRule().evaluate("demo", vip_ctx).reason == Reason.STATIC
    assert NeverRule().evaluate("demo", vip_ctx).matched is False
    assert (~AlwaysRule()).evaluate("demo", vip_ctx).matched is False


@pytest.mark.unit
def test_percentage_rollout_is_deterministic_and_monotonic_across_canary_steps() -> None:
    with pytest.raises(ValueError, match=r"0\.\.100"):
        PercentageRolloutRule(-1)
    with pytest.raises(ValueError, match=r"0\.\.100"):
        PercentageRolloutRule(101)

    no_key_ctx = EvaluationContext(attributes={"environment": "production"})
    assert PercentageRolloutRule(50).evaluate("vlm_v2", no_key_ctx).matched is False
    assert PercentageRolloutRule(0).evaluate("vlm_v2", EvaluationContext(targeting_key="u1")).matched is False
    assert PercentageRolloutRule(100).evaluate("vlm_v2", EvaluationContext(targeting_key="u1")).matched is True

    principals = [f"client:user-{idx:04d}" for idx in range(500)]
    steps = (1, 5, 25, 50, 100)
    previous_enabled: set[str] = set()
    for pct in steps:
        rule = PercentageRolloutRule(pct)
        current_enabled = {
            p
            for p in principals
            if rule.evaluate("gradual_vlm_v2", EvaluationContext(targeting_key=p)).matched
        }
        # 단조성 불변식: 비율을 늘릴 때 기존 활성 사용자는 절대 비활성으로 되돌아가면 안 된다.
        assert previous_enabled.issubset(current_enabled)
        previous_enabled = current_enabled

    assert len(previous_enabled) == len(principals)
    # 동일 주체·플래그 키는 항상 동일 버킷, 다른 플래그 키는 독립 염(salt)
    b1 = compute_rollout_bucket("flag_a", "client:user-0042")
    b2 = compute_rollout_bucket("flag_a", "client:user-0042")
    assert b1 == b2
    assert 0 <= b1 < 100


@pytest.mark.unit
def test_openfeature_client_provider_metadata_hooks_and_error_handling() -> None:
    hook = AuditTelemetryHook(emit_logs=False)
    rollout_flag = FeatureFlagDefinition(
        key="canary_ocr_v2",
        category=FeatureCategory.EXPERIMENT,
        owner="doc-ai",
        expires_at=date(2027, 6, 30),
        default_rule=EnvironmentRule.production() & PercentageRolloutRule(50),
        enabled_variant="v2-enabled",
        disabled_variant="v1-control",
    )
    defs = {**DEFAULT_FLAG_DEFINITIONS, rollout_flag.key: rollout_flag}
    engine = FeatureFlagEngine(environment="production", definitions=defs, hooks=[hook])

    # 1) OpenFeature 표준 FlagEvaluationDetails & FlagMetadata 검증
    details = engine.evaluate_boolean_details(
        "canary_ocr_v2",
        principal="client:user-0001",
        role="client",
    )
    assert details.flag_key == "canary_ocr_v2"
    assert details.reason == Reason.SPLIT
    assert details.variant in {"v2-enabled", "v1-control"}
    assert details.flag_metadata["owner"] == "doc-ai"
    assert details.flag_metadata["category"] == "experiment"
    assert details.flag_metadata["expires_at"] == "2027-06-30"

    # 2) 미등록 플래그는 OpenFeature FLAG_NOT_FOUND + 기본값 폴백
    missing = engine.evaluate_boolean_details(
        "non_existent_flag",
        principal="client:user-0001",
        role="client",
        default_value=False,
    )
    assert missing.value is False
    assert missing.error_code == ErrorCode.FLAG_NOT_FOUND
    assert missing.reason == Reason.ERROR

    # 3) 숫자·객체·문자열 표준 프로바이더 인터페이스 기본 폴백 확인
    ctx = engine.build_context(principal="client:user-0001", role="client")
    assert engine.client.get_integer_value("max_pages", 42, ctx) == 42
    assert engine.client.get_float_value("ocr_threshold", 0.85, ctx) == pytest.approx(0.85)
    assert engine.client.get_object_value("extra_cfg", {"mode": "safe"}, ctx) == {"mode": "safe"}
    assert engine.client.get_string_value("missing_str", "fallback", ctx) == "fallback"

    # 4) AuditTelemetryHook이 모든 평가를 횡단 기록했는지 검증
    assert hook.finally_count >= 6
    assert any(rec.flag_key == "canary_ocr_v2" for rec in hook.recent_records())
    assert hook.evaluation_counts()

    # 5) 런타임 register_definition 동적 등록 검증
    dynamic_flag = FeatureFlagDefinition(
        key="kill_switch_vlm",
        category=FeatureCategory.OPS_KILL_SWITCH,
        owner="sre",
        default_rule=AlwaysRule(),
    )
    engine.provider.register_definition(dynamic_flag)
    assert engine.is_enabled("kill_switch_vlm", principal="client:x", role="client") is True
    assert is_feature_enabled(PlatformSettings(environment="production"), "unknown_flag_key", principal="p", role="r") is False


@pytest.mark.unit
def test_feature_strategy_router_selects_polymorphic_strategies_without_domain_if_else() -> None:
    engine = FeatureFlagEngine(environment="production")
    router = engine.diagnostics_strategy_router()

    client_ctx = engine.build_context(principal="client:abc12345", role="client")
    admin_ctx = engine.build_context(principal="admin:ops99999", role="admin")

    client_variant, client_strategy = router.resolve_variant(client_ctx)
    admin_variant, admin_strategy = router.resolve_variant(admin_ctx)

    assert client_variant == "standard"
    assert isinstance(client_strategy, StandardDiagnosticsStrategy)
    assert admin_variant == "detailed"
    assert isinstance(admin_strategy, DetailedDiagnosticsStrategy)

    # 불리언 2분기 팩토리 및 알 수 없는 변형 안전 폴백 검증
    bool_router = FeatureStrategyRouter.for_boolean(
        client=engine.client,
        flag_key="admin_redrive",
        when_enabled="ADMIN_PIPELINE",
        when_disabled="READ_ONLY_PIPELINE",
    )
    assert bool_router.resolve(admin_ctx) == "ADMIN_PIPELINE"
    assert bool_router.resolve(client_ctx) == "READ_ONLY_PIPELINE"

    fallback_router = FeatureStrategyRouter[str](
        client=engine.client,
        flag_key=DIAGNOSTICS_MODE_FLAG_KEY,
        strategies={"standard": "STD_ONLY"},
        default_variant="standard",
    )
    assert fallback_router.resolve(admin_ctx) == "STD_ONLY"

    with pytest.raises(ValueError, match="default_variant"):
        FeatureStrategyRouter[str](
            client=engine.client,
            flag_key=DIAGNOSTICS_MODE_FLAG_KEY,
            strategies={"standard": "STD"},
            default_variant="missing",
        )


@pytest.mark.unit
def test_flag_lifecycle_auditor_enforces_owners_and_expiration_on_temporary_flags() -> None:
    engine = FeatureFlagEngine(environment="production")
    # 기본 카탈로그는 2026-12-17 기준 위반 0건이어야 한다.
    assert engine.audit_lifecycle(today=date(2026, 12, 17)) == []

    bad_definitions = [
        FeatureFlagDefinition(
            key="orphan_flag",
            category=FeatureCategory.ENTITLEMENT,
            owner="   ",
            default_rule=AlwaysRule(),
        ),
        FeatureFlagDefinition(
            key="forever_release_flag",
            category=FeatureCategory.RELEASE,
            owner="media-platform",
            expires_at=None,
            default_rule=NeverRule(),
        ),
        FeatureFlagDefinition(
            key="stale_experiment",
            category=FeatureCategory.EXPERIMENT,
            owner="media-platform",
            expires_at=date(2026, 12, 1),
            default_rule=PercentageRolloutRule(10),
        ),
    ]
    violations = FlagLifecycleAuditor().audit(bad_definitions, today=date(2026, 12, 17))
    codes = {(v.flag_key, v.code) for v in violations}
    assert codes == {
        ("orphan_flag", "FLAG_MISSING_OWNER"),
        ("forever_release_flag", "TEMP_FLAG_MISSING_EXPIRATION"),
        ("stale_experiment", "TEMP_FLAG_EXPIRED"),
    }


@pytest.mark.unit
def test_programmable_provider_error_hook_invoked_on_broken_rule() -> None:
    class _ExplodingRule(AlwaysRule):
        def evaluate(self, flag_key: str, context: EvaluationContext):  # type: ignore[override]
            raise RuntimeError(f"boom:{flag_key}:{context.targeting_key}")

    hook = AuditTelemetryHook(emit_logs=False)
    broken = FeatureFlagDefinition(
        key="broken_flag",
        category=FeatureCategory.OPS_KILL_SWITCH,
        owner="sre",
        default_rule=_ExplodingRule(),
    )
    provider = ProgrammableOpenFeatureProvider(definitions={"broken_flag": broken}, hooks=[hook])
    assert provider.get_metadata().name == "media-orchestrator-programmable-provider"
    engine = FeatureFlagEngine(environment="production", definitions={"broken_flag": broken}, hooks=[hook])
    details = engine.evaluate_boolean_details("broken_flag", principal="u1", role="client", default_value=False)
    assert details.value is False
    assert details.reason == Reason.ERROR
    assert hook.error_count >= 1
    assert hook.finally_count >= 1


@pytest.mark.slice
def test_gateway_preview_diagnostics_routes_standard_vs_detailed_strategy_via_openfeature(tmp_path) -> None:
    import hashlib
    import json

    from fastapi.testclient import TestClient

    from gateway_fastapi.app import create_app
    from gateway_fastapi.routes.documents import GatewayContainer
    from gateway_fastapi.task_dispatcher import InMemoryTaskDispatcher
    from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
    from media_platform.storage import LocalFilesystemStorage

    client_key = "client-key-strat-1111"
    admin_key = "admin-key-strat-9999"
    client_fp = hashlib.sha256(client_key.encode("utf-8")).hexdigest()[:8]
    admin_fp = hashlib.sha256(admin_key.encode("utf-8")).hexdigest()[:8]

    settings = PlatformSettings(
        environment="production",
        database_url="sqlite:///:memory:",
        auth_mode=AuthMode.REQUIRED,
        client_api_keys=client_key,
        admin_api_keys=admin_key,
        principal_entitlements=json.dumps(
            {
                f"client:{client_fp}": ["dev_diagnostics_panel"],
                f"admin:{admin_fp}": ["dev_diagnostics_panel"],
            }
        ),
    )
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    container = GatewayContainer(
        settings=settings,
        repo=repo,
        storage=LocalFilesystemStorage(tmp_path / "storage"),
        dispatcher=InMemoryTaskDispatcher(),
    )
    with TestClient(create_app(container)) as client:
        client_resp = client.get("/v1/preview/diagnostics", headers={"X-API-Key": client_key})
        assert client_resp.status_code == 200
        assert "feature_engine" not in client_resp.json()

        admin_resp = client.get("/v1/preview/diagnostics", headers={"X-API-Key": admin_key})
        assert admin_resp.status_code == 200
        body = admin_resp.json()
        assert body["feature_engine"] == "openfeature"
        assert body["feature_provider"] == "media-orchestrator-programmable-provider"
        assert "dev_diagnostics_panel" in body["release_flags"]

