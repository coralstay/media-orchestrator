# ---
# title: platform_feature_flags_definitions
# description: 1급 도메인 객체 FeatureFlagDefinition과 Pete Hodgson 4종 분류(FeatureCategory) 및 기본 플래그 카탈로그
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 피처 플래그를 원시 문자열 키 대신 소유자·수명 분류·만료일·활성화 규칙 객체·전략 변형(variant)을 품은
#   1급 도메인 객체로 모델링해야 기술 부채 누적과 보안 역할 누수를 정적으로 방지할 수 있다.
# [동작] FeatureCategory(ENTITLEMENT/RELEASE/EXPERIMENT/OPS_KILL_SWITCH), FeatureFlagDefinition 불변 데이터 클래스,
#   media-orchestrator 기본 플래그 정의 카탈로그(DEFAULT_FLAG_DEFINITIONS)를 제공한다.
# [확인] tests/unit/test_openfeature_oop.py, tests/unit/test_feature_capabilities.py 및 FlagLifecycleAuditor로 검증한다.
# [한계] 신규 기능 추가 시 이 카탈로그에 소유자·분류·규칙(임시 플래그는 만료일 필수)을 함께 등록해야 한다.
"""1급 피처 플래그 도메인 정의 객체 및 기본 카탈로그."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final

from media_platform.feature_flags.rules import ActivationRule, AlwaysRule, EnvironmentRule, RoleRule

__all__ = [
    "DEFAULT_FLAG_DEFINITIONS",
    "DIAGNOSTICS_MODE_FLAG_KEY",
    "FeatureCategory",
    "FeatureFlagDefinition",
]


class FeatureCategory(StrEnum):
    """피처 플래그 수명 분류(Martin Fowler / Pete Hodgson 4종 분류)."""

    ENTITLEMENT = "entitlement"
    RELEASE = "release"
    EXPERIMENT = "experiment"
    OPS_KILL_SWITCH = "ops_kill_switch"

    @property
    def requires_expiration(self) -> bool:
        """단기 수명 플래그(출시·실험)는 반드시 만료일을 선언해야 한다."""
        return self in {FeatureCategory.RELEASE, FeatureCategory.EXPERIMENT}


@dataclass(frozen=True)
class FeatureFlagDefinition:
    """단일 피처 플래그의 소유권·수명·활성화 규칙·변형을 표현하는 1급 도메인 객체."""

    key: str
    category: FeatureCategory
    owner: str
    default_rule: ActivationRule
    expires_at: date | None = None
    required_roles: tuple[str, ...] = ()
    default_prod: bool = False
    default_dev: bool = True
    enabled_variant: str = "on"
    disabled_variant: str = "off"
    variants: dict[str, str] = field(default_factory=dict)
    default_variant: str = "standard"
    description: str = ""
    expose_in_capabilities: bool = True

    def is_role_allowed(self, role: str) -> bool:
        """전역 오버라이드로부터 보호해야 하는 최소 역할 경계를 판정한다."""
        if not self.required_roles:
            return True
        return role.strip().lower() in {r.lower() for r in self.required_roles}


DIAGNOSTICS_MODE_FLAG_KEY: Final[str] = "diagnostics_payload_mode"

DEFAULT_FLAG_DEFINITIONS: Final[dict[str, FeatureFlagDefinition]] = {
    "document_studio": FeatureFlagDefinition(
        key="document_studio",
        category=FeatureCategory.ENTITLEMENT,
        owner="media-platform",
        default_rule=AlwaysRule(),
        default_prod=True,
        default_dev=True,
        description="PDF 문서 업로드 및 포터블 마크다운 변환 기본 스튜디오",
    ),
    "job_history": FeatureFlagDefinition(
        key="job_history",
        category=FeatureCategory.ENTITLEMENT,
        owner="media-platform",
        default_rule=AlwaysRule(),
        default_prod=True,
        default_dev=True,
        description="최근 처리 작업 목록 및 이력 조회 화면",
    ),
    "admin_redrive": FeatureFlagDefinition(
        key="admin_redrive",
        category=FeatureCategory.ENTITLEMENT,
        owner="media-platform",
        default_rule=RoleRule.of("admin", "developer"),
        required_roles=("admin", "developer"),
        default_prod=True,
        default_dev=True,
        description="실패·보관 큐(DLQ) 작업 재투입 관리자 기능",
    ),
    "experimental_vlm_preview": FeatureFlagDefinition(
        key="experimental_vlm_preview",
        category=FeatureCategory.RELEASE,
        owner="media-platform",
        expires_at=date(2027, 3, 31),
        default_rule=EnvironmentRule.non_production(),
        default_prod=False,
        default_dev=True,
        description="개발 중인 2단계 시각 언어 모델 추출 미리보기(운영 기본 비활성)",
    ),
    "dev_diagnostics_panel": FeatureFlagDefinition(
        key="dev_diagnostics_panel",
        category=FeatureCategory.RELEASE,
        owner="media-platform",
        expires_at=date(2027, 3, 31),
        default_rule=EnvironmentRule.non_production(),
        default_prod=False,
        default_dev=True,
        description="개발·프리뷰 환경 전용 런타임 진단 배너 및 진단 엔드포인트(운영 기본 비활성)",
    ),
    DIAGNOSTICS_MODE_FLAG_KEY: FeatureFlagDefinition(
        key=DIAGNOSTICS_MODE_FLAG_KEY,
        category=FeatureCategory.EXPERIMENT,
        owner="media-platform",
        expires_at=date(2027, 3, 31),
        default_rule=EnvironmentRule.non_production() | RoleRule.of("admin", "developer"),
        default_prod=False,
        default_dev=True,
        enabled_variant="detailed",
        disabled_variant="standard",
        variants={"standard": "standard", "detailed": "detailed"},
        default_variant="standard",
        description="진단 응답 전략 라우터 변형(standard vs detailed, Strategy 패턴 선택자)",
        expose_in_capabilities=False,
    ),
}
