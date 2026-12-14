# ---
# title: platform_features
# description: 환경별 임시 출시 플래그(Release Flag)와 주체·역할별 영구 기능 권한(Entitlement)을 계산하는 순수 피처 플래그 레지스트리
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-15'
# ---
# [왜] 단일 수동 배포 산출물 위에서 외부 공개 화면·기능과 개발 중 확인 화면·유저별 맞춤 기능을 안전하게 분리하려면
#   프론트엔드 숨김에 의존하지 않는 서버 측 단일 정본 피처 평가 엔진이 필요하다.
# [동작] 환경(production/development), 역할(anonymous/client/admin/developer), 주체별 권한(principal_entitlements),
#   전역 오버라이드(feature_overrides)를 결정론적 우선순위로 합산해 기능별 활성화 맵(CapabilitiesSnapshot)을 산출한다.
# [확인] tests/unit/test_feature_capabilities.py 단위·슬라이스 테스트와 ruff check로 검증한다.
# [한계] 런타임 환경 변수 기반 정적·반동적 평가 모델이며 실시간 데이터베이스 기반 관리자 콘솔 토글은 추후 확장 영역이다.
"""단일 배포 산출물 기반 환경·주체별 피처 플래그 및 기능 권한(Capabilities) 평가기."""
from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from media_platform.settings import PlatformSettings

__all__ = [
    "FEATURE_CATALOG",
    "CapabilitiesSnapshot",
    "FeatureCategory",
    "FeatureSpec",
    "is_feature_enabled",
    "is_production_environment",
    "resolve_capabilities",
]


class FeatureCategory(StrEnum):
    """피처 플래그 수명 분류(영구 권한 vs 정식 출시 후 제거 대상 임시 플래그)."""

    ENTITLEMENT = "entitlement"
    RELEASE = "release"


@dataclass(frozen=True)
class FeatureSpec:
    """단일 기능의 기본 노출 정책 및 허용 역할 메타데이터."""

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


FEATURE_CATALOG: Final[dict[str, FeatureSpec]] = {
    "document_studio": FeatureSpec(
        key="document_studio",
        category=FeatureCategory.ENTITLEMENT,
        default_prod=True,
        default_dev=True,
        description="PDF 문서 업로드 및 포터블 마크다운 변환 기본 스튜디오",
    ),
    "job_history": FeatureSpec(
        key="job_history",
        category=FeatureCategory.ENTITLEMENT,
        default_prod=True,
        default_dev=True,
        description="최근 처리 작업 목록 및 이력 조회 화면",
    ),
    "admin_redrive": FeatureSpec(
        key="admin_redrive",
        category=FeatureCategory.ENTITLEMENT,
        default_prod=True,
        default_dev=True,
        allowed_roles=("admin", "developer"),
        description="실패·보관 큐(DLQ) 작업 재투입 관리자 기능",
    ),
    "experimental_vlm_preview": FeatureSpec(
        key="experimental_vlm_preview",
        category=FeatureCategory.RELEASE,
        default_prod=False,
        default_dev=True,
        description="개발 중인 2단계 시각 언어 모델 추출 미리보기(운영 기본 비활성)",
    ),
    "dev_diagnostics_panel": FeatureSpec(
        key="dev_diagnostics_panel",
        category=FeatureCategory.RELEASE,
        default_prod=False,
        default_dev=True,
        description="개발·프리뷰 환경 전용 런타임 진단 배너 및 진단 엔드포인트(운영 기본 비활성)",
    ),
}

_TRUTHY_VALUES: Final[frozenset[str]] = frozenset({"1", "true", "on", "yes"})
_FALSY_VALUES: Final[frozenset[str]] = frozenset({"0", "false", "off", "no"})


def is_production_environment(environment: str) -> bool:
    """실행 환경 문자열이 외부 운영 환경(`prod` / `production`)인지 판정한다."""
    return environment.strip().lower() in {"prod", "production"}


def _parse_feature_overrides(raw: str) -> dict[str, bool]:
    overrides: dict[str, bool] = {}
    for entry in raw.split(","):
        cleaned = entry.strip()
        if not cleaned or "=" not in cleaned:
            continue
        key, value = cleaned.split("=", 1)
        flag_key = key.strip()
        val_lower = value.strip().lower()
        if flag_key not in FEATURE_CATALOG:
            continue
        if val_lower in _TRUTHY_VALUES:
            overrides[flag_key] = True
        elif val_lower in _FALSY_VALUES:
            overrides[flag_key] = False
    return overrides


def _apply_entitlement_entry(features: dict[str, bool], entry: object) -> None:
    if isinstance(entry, list):
        for item in entry:
            if isinstance(item, str) and item in FEATURE_CATALOG:
                features[item] = True
    elif isinstance(entry, dict):
        features.update(
            {
                key: value
                for key, value in entry.items()
                if isinstance(key, str) and key in FEATURE_CATALOG and isinstance(value, bool)
            }
        )


def _parse_entitlements_json(raw: str) -> dict[str, object]:
    stripped = raw.strip()
    if not stripped:
        return {}
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def resolve_capabilities(
    settings: PlatformSettings,
    *,
    principal: str,
    role: str,
) -> CapabilitiesSnapshot:
    """실행 환경, 역할, 전역 오버라이드, 주체별 기능 권한을 합산해 최종 기능 맵을 반환한다."""
    is_prod = is_production_environment(settings.environment)
    features: dict[str, bool] = {}
    for key, spec in FEATURE_CATALOG.items():
        if spec.allowed_roles and role not in spec.allowed_roles:
            features[key] = False
            continue
        features[key] = spec.default_prod if is_prod else spec.default_dev

    for key, enabled in _parse_feature_overrides(settings.feature_overrides).items():
        spec = FEATURE_CATALOG[key]
        if spec.allowed_roles and role not in spec.allowed_roles:
            continue
        features[key] = enabled

    entitlements = _parse_entitlements_json(settings.principal_entitlements)
    for lookup_key in (role, f"role:{role}", principal):
        if lookup_key in entitlements:
            _apply_entitlement_entry(features, entitlements[lookup_key])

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
    """특정 기능 키가 주어진 환경과 주체에 대해 활성화되어 있는지 판정한다."""
    snapshot = resolve_capabilities(settings, principal=principal, role=role)
    return bool(snapshot.features.get(feature_key, False))
