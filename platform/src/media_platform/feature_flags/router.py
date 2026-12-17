# ---
# title: platform_feature_flags_router
# description: Martin Fowler Toggle Router + GoF Strategy 패턴을 CNCF OpenFeature 클라이언트에 결합한 객체지향 전략 라우터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-18'
# ---
# [왜] 비즈니스·컨트롤러 코드 곳곳에 `if is_feature_enabled(...):` 조건문을 흩뿌리면
#   단일 책임 원칙과 개방-폐쇄 원칙이 무너진다. OpenFeature 클라이언트로 변형(variant)을 판정한 뒤
#   구체 전략 객체(Strategy)를 다형성으로 반환하는 Toggle Router로 분기를 격리한다.
# [동작] 제네릭 FeatureStrategyRouter[T](문자열 다변형 및 불리언 2분기 팩토리 지원)와
#   /v1/preview/diagnostics용 구체 전략 구현체(StandardDiagnosticsStrategy / DetailedDiagnosticsStrategy)를 제공한다.
# [확인] tests/unit/test_openfeature_oop.py 및 tests/unit/test_feature_capabilities.py로 검증한다.
# [한계] 런타임 중 전략 객체 자체를 동적 코드 로딩하지 않으며 사전에 등록된 전략 맵 안에서만 선택한다(안전 폴백).
"""CNCF OpenFeature 기반 제네릭 전략 라우터(Toggle Router + Strategy 패턴)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from openfeature.client import OpenFeatureClient
from openfeature.evaluation_context import EvaluationContext

__all__ = [
    "DetailedDiagnosticsStrategy",
    "DiagnosticsInput",
    "DiagnosticsPayloadStrategy",
    "FeatureStrategyRouter",
    "StandardDiagnosticsStrategy",
]


class FeatureStrategyRouter[T]:
    """OpenFeature 클라이언트로 전략 변형을 평가하고 다형성 전략 객체를 반환하는 토글 라우터."""

    def __init__(
        self,
        *,
        client: OpenFeatureClient,
        flag_key: str,
        strategies: Mapping[str, T],
        default_variant: str,
        boolean_mode: bool = False,
        enabled_variant: str = "on",
        disabled_variant: str = "off",
    ) -> None:
        if default_variant not in strategies:
            raise ValueError(f"default_variant '{default_variant}'가 전략 맵에 존재하지 않습니다.")
        self._client = client
        self._flag_key = flag_key
        self._strategies: dict[str, T] = dict(strategies)
        self._default_variant = default_variant
        self._boolean_mode = boolean_mode
        self._enabled_variant = enabled_variant
        self._disabled_variant = disabled_variant

    @classmethod
    def for_boolean(
        cls,
        *,
        client: OpenFeatureClient,
        flag_key: str,
        when_enabled: T,
        when_disabled: T,
        default_enabled: bool = False,
    ) -> FeatureStrategyRouter[T]:
        """불리언 플래그 1개로 두 전략 객체 사이를 전환하는 라우터를 생성한다."""
        return cls(
            client=client,
            flag_key=flag_key,
            strategies={"on": when_enabled, "off": when_disabled},
            default_variant="on" if default_enabled else "off",
            boolean_mode=True,
        )

    def resolve_variant(self, context: EvaluationContext | None = None) -> tuple[str, T]:
        """선택된 변형 이름과 해당 전략 객체를 함께 반환한다."""
        if self._boolean_mode:
            default_bool = self._default_variant == self._enabled_variant
            enabled = self._client.get_boolean_value(self._flag_key, default_bool, context)
            key = self._enabled_variant if enabled else self._disabled_variant
        else:
            key = self._client.get_string_value(self._flag_key, self._default_variant, context)
        selected_key = key if key in self._strategies else self._default_variant
        return selected_key, self._strategies[selected_key]

    def resolve(self, context: EvaluationContext | None = None) -> T:
        """OpenFeature 평가 결과에 해당하는 전략 객체를 반환한다."""
        _, strategy = self.resolve_variant(context)
        return strategy


@dataclass(frozen=True)
class DiagnosticsInput:
    """진단 응답 전략에 전달되는 불변 입력 값 객체."""

    environment: str
    principal: str
    dispatch_mode: str
    storage_backend: str
    enabled_features: tuple[str, ...]
    release_flags: tuple[str, ...]
    provider_name: str


class DiagnosticsPayloadStrategy(Protocol):
    """/v1/preview/diagnostics 응답 조립을 위한 GoF Strategy 인터페이스."""

    def build_payload(self, data: DiagnosticsInput) -> dict[str, object]:
        """주어진 진단 입력으로부터 직렬화 가능한 응답 사전을 생성한다."""


class StandardDiagnosticsStrategy:
    """외부 권한 부여 사용자용 최소 진단 응답 전략."""

    def build_payload(self, data: DiagnosticsInput) -> dict[str, object]:
        return {
            "environment": data.environment,
            "principal": data.principal,
            "dispatch_mode": data.dispatch_mode,
            "storage_backend": data.storage_backend,
            "enabled_features": list(data.enabled_features),
        }


class DetailedDiagnosticsStrategy:
    """개발·관리자용 확장 진단 응답 전략(OpenFeature 프로바이더·임시 출시 플래그 메타 포함)."""

    def build_payload(self, data: DiagnosticsInput) -> dict[str, object]:
        return {
            "environment": data.environment,
            "principal": data.principal,
            "dispatch_mode": data.dispatch_mode,
            "storage_backend": data.storage_backend,
            "enabled_features": list(data.enabled_features),
            "feature_engine": "openfeature",
            "feature_provider": data.provider_name,
            "release_flags": list(data.release_flags),
        }
