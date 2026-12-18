# ---
# title: platform_features
# description: CNCF OpenFeature 기반 객체지향 피처 플래그 엔진(FeatureFlagEngine)을 기존 Capabilities 계약과 연결하는 호환 파사드
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-18'
# ---
# [왜] 단일 수동 배포 산출물 위에서 외부 공개 화면·기능과 개발 중 확인 화면·유저별 맞춤 기능을 안전하게 분리하면서
#   기존 /v1/capabilities 및 enforce_feature() 호환성을 유지한 채 내부 평가를 CNCF OpenFeature 표준으로 통합한다.
# [동작] PlatformSettings별 도메인 격리 FeatureFlagEngine(ProgrammableOpenFeatureProvider + AuditTelemetryHook)을
#   캐시 재사용해 resolve_capabilities()와 is_feature_enabled()를 OpenFeature Client로 평가한다.
# [확인] tests/unit/test_feature_capabilities.py 및 tests/unit/test_openfeature_oop.py로 검증한다.
# [한계] 환경 변수 설정 조합당 최대 32개 도메인 엔진을 캐시하며 실시간 DB 핫리로드는 외부 OpenFeature Provider로 확장한다.
"""CNCF OpenFeature 엔진 기반 환경·주체별 피처 플래그 및 기능 권한(Capabilities) 파사드."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from media_platform.feature_flags.definitions import (
    DEFAULT_FLAG_DEFINITIONS,
    FeatureCategory,
    FeatureFlagDefinition,
)
from media_platform.feature_flags.engine import (
    FeatureFlagEngine,
    parse_entitlements_json,
    parse_feature_overrides,
)
from media_platform.settings import PlatformSettings

__all__ = [
    "FEATURE_CATALOG",
    "CapabilitiesSnapshot",
    "FeatureCategory",
    "FeatureSpec",
    "get_feature_engine",
    "is_feature_enabled",
    "is_production_environment",
    "resolve_capabilities",
]


@dataclass(frozen=True)
class FeatureSpec:
    """단일 기능의 기본 노출 정책 및 허용 역할 메타데이터(하위 호환 뷰)."""

    key: str
    category: FeatureCategory
    default_prod: bool
    default_dev: bool
    allowed_roles: tuple[str, ...] = ()
    description: str = ""


@dataclass(frozen=True)
class CapabilitiesSnapshot:
    """특정 접속 주체와 실행 환경에 대해 계산된 기능 노출 스냅샷."""

    environment: str
    principal: str
    role: str
    features: dict[str, bool]
    release_flags: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "environment": self.environment,
            "principal": self.principal,
            "role": self.role,
            "features": dict(self.features),
            "release_flags": list(self.release_flags),
        }


def _to_feature_spec(definition: FeatureFlagDefinition) -> FeatureSpec:
    return FeatureSpec(
        key=definition.key,
        category=definition.category,
        default_prod=definition.default_prod,
        default_dev=definition.default_dev,
        allowed_roles=definition.required_roles,
        description=definition.description,
    )


FEATURE_CATALOG: Final[dict[str, FeatureSpec]] = {
    key: _to_feature_spec(definition)
    for key, definition in DEFAULT_FLAG_DEFINITIONS.items()
    if definition.expose_in_capabilities
}


def is_production_environment(environment: str) -> bool:
    """실행 환경 문자열이 외부 운영 환경(`prod` / `production`)인지 판정한다."""
    return environment.strip().lower() in {"prod", "production"}


@lru_cache(maxsize=32)
def _cached_feature_engine(
    environment: str,
    feature_overrides: str,
    principal_entitlements: str,
) -> FeatureFlagEngine:
    return FeatureFlagEngine(
        environment=environment,
        definitions=DEFAULT_FLAG_DEFINITIONS,
        global_overrides=parse_feature_overrides(feature_overrides, DEFAULT_FLAG_DEFINITIONS),
        entitlements=parse_entitlements_json(principal_entitlements, DEFAULT_FLAG_DEFINITIONS),
    )


def get_feature_engine(settings: PlatformSettings) -> FeatureFlagEngine:
    """주어진 PlatformSettings에 바인딩된 CNCF OpenFeature FeatureFlagEngine을 반환한다."""
    return _cached_feature_engine(
        settings.environment,
        settings.feature_overrides,
        settings.principal_entitlements,
    )


def resolve_capabilities(
    settings: PlatformSettings,
    *,
    principal: str,
    role: str,
) -> CapabilitiesSnapshot:
    """CNCF OpenFeature 클라이언트를 통해 실행 환경·역할·주체별 기능 맵을 계산한다."""
    engine = get_feature_engine(settings)
    features = {
        key: engine.is_enabled(key, principal=principal, role=role, default_value=False)
        for key in FEATURE_CATALOG
    }
    release_flags = tuple(
        key for key, spec in FEATURE_CATALOG.items() if spec.category == FeatureCategory.RELEASE
    )
    return CapabilitiesSnapshot(
        environment=settings.environment,
        principal=principal,
        role=role,
        features=features,
        release_flags=release_flags,
    )


def is_feature_enabled(
    settings: PlatformSettings,
    feature_key: str,
    *,
    principal: str,
    role: str,
) -> bool:
    """특정 기능 키가 주어진 환경과 주체에 대해 활성화되어 있는지 OpenFeature로 판정한다."""
    if feature_key not in DEFAULT_FLAG_DEFINITIONS:
        return False
    engine = get_feature_engine(settings)
    return engine.is_enabled(feature_key, principal=principal, role=role, default_value=False)
