# ---
# title: test_feature_capabilities
# description: 환경별 임시 출시 플래그·주체별 영구 기능 권한 평가·서버 측 403 차단·X-Robots-Tag noindex 헤더 단위·슬라이스 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-15'
# ---
# [왜] 단일 수동 배포 산출물 위에서 외부 운영 사용자와 개발자·권한 부여 사용자의 화면·API 접근이
#   서버 측 단일 정본으로 안전하게 분리되는지(프론트엔드 숨김 우회 차단 포함) 자동 검증한다.
# [동작] production 기본 프로파일, development 프로파일, 주체·역할별 entitlement 오버라이드,
#   잘못된 키 401 차단, 미허용 기능 호출 시 RFC 9457 403 차단, 비운영 X-Robots-Tag 헤더를 검증한다.
# [확인] pytest -v -m unit tests/unit/test_feature_capabilities.py 및 ruff check로 검증한다.
# [한계] 실제 Cloud Run --tag=dev 배포 주소의 네트워크 응답은 workflow_dispatch(dev) 실행으로 병행 검증한다.
"""환경·주체별 피처 플래그 및 기능 권한(Capabilities) 단위·게이트웨이 슬라이스 테스트."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gateway_fastapi.app import create_app
from gateway_fastapi.routes.documents import GatewayContainer
from gateway_fastapi.task_dispatcher import InMemoryTaskDispatcher
from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.features import is_feature_enabled, is_production_environment, resolve_capabilities
from media_platform.settings import AuthMode, PlatformSettings
from media_platform.storage import LocalFilesystemStorage


def _build_test_client(tmp_path: Path, settings: PlatformSettings) -> TestClient:
    repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
    repo.ensure_schema()
    container = GatewayContainer(
        settings=settings,
        repo=repo,
        storage=LocalFilesystemStorage(tmp_path / "storage"),
        dispatcher=InMemoryTaskDispatcher(),
    )
    return TestClient(create_app(container))


@pytest.mark.unit
def test_feature_resolution_across_prod_dev_overrides_and_principal_entitlements() -> None:
    assert is_production_environment("production") is True
    assert is_production_environment("prod") is True
    assert is_production_environment("development") is False

    # 1) 외부 운영 환경 기본값: 임시 출시 플래그는 모두 OFF, 일반 클라이언트는 admin_redrive 불가
    prod_settings = PlatformSettings(environment="production")
    prod_public = resolve_capabilities(prod_settings, principal="anonymous", role="anonymous")
    assert prod_public.features["document_studio"] is True
    assert prod_public.features["job_history"] is True
    assert prod_public.features["admin_redrive"] is False
    assert prod_public.features["experimental_vlm_preview"] is False
    assert prod_public.features["dev_diagnostics_panel"] is False
    assert "dev_diagnostics_panel" in prod_public.release_flags

    # 2) 개발 환경 기본값: 임시 출시 플래그 모두 ON
    dev_settings = PlatformSettings(environment="development")
    dev_snap = resolve_capabilities(dev_settings, principal="anonymous-dev", role="developer")
    assert dev_snap.features["experimental_vlm_preview"] is True
    assert dev_snap.features["dev_diagnostics_panel"] is True
    assert dev_snap.features["admin_redrive"] is True

    # 3) 전역 오버라이드 + 역할/주체별 기능 권한(유저 A vs 유저 B 분기)
    entitlements = {
        "role:client": {"job_history": False},
        "client:user_a": ["experimental_vlm_preview"],
        "client:user_b": {"job_history": True, "dev_diagnostics_panel": True},
    }
    custom_settings = PlatformSettings(
        environment="production",
        feature_overrides="experimental_vlm_preview=off,unknown_flag=on,badformat,admin_redrive=on",
        principal_entitlements=json.dumps(entitlements),
    )
    assert is_feature_enabled(custom_settings, "job_history", principal="client:user_a", role="client") is False
    assert is_feature_enabled(custom_settings, "experimental_vlm_preview", principal="client:user_a", role="client") is True
    assert is_feature_enabled(custom_settings, "dev_diagnostics_panel", principal="client:user_a", role="client") is False
    assert is_feature_enabled(custom_settings, "admin_redrive", principal="client:user_a", role="client") is False

    assert is_feature_enabled(custom_settings, "job_history", principal="client:user_b", role="client") is True
    assert is_feature_enabled(custom_settings, "dev_diagnostics_panel", principal="client:user_b", role="client") is True

    # 손상된 JSON entitlement 설정은 안전하게 무시(fail-safe)되어야 한다
    broken_settings = PlatformSettings(environment="production", principal_entitlements="{broken-json")
    assert is_feature_enabled(broken_settings, "dev_diagnostics_panel", principal="client:x", role="client") is False


@pytest.mark.unit
def test_gateway_capabilities_server_side_403_guard_and_noindex_header(tmp_path: Path) -> None:
    user_a_key = "client-key-alpha-1234"
    user_b_key = "client-key-beta-5678"
    admin_key = "admin-key-ops-9999"
    user_b_fp = hashlib.sha256(user_b_key.encode("utf-8")).hexdigest()[:8]

    prod_settings = PlatformSettings(
        environment="production",
        database_url="sqlite:///:memory:",
        auth_mode=AuthMode.REQUIRED,
        client_api_keys=f"{user_a_key},{user_b_key}",
        admin_api_keys=admin_key,
        principal_entitlements=json.dumps({f"client:{user_b_fp}": ["dev_diagnostics_panel"]}),
    )
    with _build_test_client(tmp_path, prod_settings) as client:
        # 운영 환경 응답에는 X-Robots-Tag noindex가 붙지 않아야 한다
        anon_resp = client.get("/v1/capabilities")
        assert anon_resp.status_code == 200
        assert "X-Robots-Tag" not in anon_resp.headers
        assert anon_resp.json()["role"] == "anonymous"
        assert anon_resp.json()["features"]["dev_diagnostics_panel"] is False

        # 잘못된 API 키는 401로 즉시 거부
        bad_key_resp = client.get("/v1/capabilities", headers={"X-API-Key": "wrong-key"})
        assert bad_key_resp.status_code == 401
        assert bad_key_resp.json()["error_code"] == "AUTH_INVALID_CREDENTIALS"

        # 유저 A는 dev_diagnostics_panel 권한이 없으므로 서버가 403 FEATURE_NOT_ENABLED 차단
        blocked = client.get("/v1/preview/diagnostics", headers={"X-API-Key": user_a_key})
        assert blocked.status_code == 403
        assert blocked.json()["error_code"] == "FEATURE_NOT_ENABLED"

        # 유저 B는 동일 운영 배포에서 개별 권한을 부여받아 200 허용
        allowed_b = client.get("/v1/preview/diagnostics", headers={"X-API-Key": user_b_key})
        assert allowed_b.status_code == 200
        assert allowed_b.json()["principal"] == f"client:{user_b_fp}"
        assert "dev_diagnostics_panel" in allowed_b.json()["enabled_features"]

        # 관리자 키는 admin 역할과 admin_redrive 권한을 획득
        admin_cap = client.get("/v1/capabilities", headers={"X-API-Key": admin_key})
        assert admin_cap.status_code == 200
        assert admin_cap.json()["role"] == "admin"
        assert admin_cap.json()["features"]["admin_redrive"] is True

    # 개발/프리뷰 환경에서는 X-Robots-Tag: noindex, nofollow가 자동 부착되고 dev_diagnostics_panel이 열린다
    dev_settings = PlatformSettings(
        environment="development",
        database_url="sqlite:///:memory:",
        auth_mode=AuthMode.OPTIONAL,
    )
    with _build_test_client(tmp_path, dev_settings) as dev_client:
        cap_dev = dev_client.get("/v1/capabilities")
        assert cap_dev.status_code == 200
        assert cap_dev.headers.get("X-Robots-Tag") == "noindex, nofollow"
        assert cap_dev.json()["features"]["dev_diagnostics_panel"] is True

        diag_dev = dev_client.get("/v1/preview/diagnostics")
        assert diag_dev.status_code == 200
        assert diag_dev.json()["environment"] == "development"
