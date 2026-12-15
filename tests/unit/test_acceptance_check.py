# ---
# title: test_acceptance_check
# description: 배포 사전 검수(acceptance_check.py)의 /v1/capabilities 환경 격리·X-Robots-Tag·403 차단 검증 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-15'
# updated_date: '2026-12-15'
# ---
# [왜] 운영(prod) 배포 후보가 실수로 개발 환경 설정을 노출하거나 개발(dev) 프리뷰가 noindex 헤더 없이
#   배포되는 사고를 트래픽 전환 전(0%)에 차단하는 acceptance_check.py 판정 로직을 결정적으로 검증한다.
# [동작] urllib.request.urlopen을 인메모리 응답으로 모의해 production 정상·development 정상·운영 환경 오설정
#   3가지 시나리오의 passed 판정과 capabilities_verified 필드를 단언한다.
# [확인] pytest -m unit tests/unit/test_acceptance_check.py 실행으로 검증한다.
# [한계] 실제 Cloud Run TLS 및 Secret Manager 키 주입은 deploy.yml 실배포 단계에서 검증한다.
"""배포 사전 검수 CLI 환경 격리 단위 테스트."""
from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "deploy" / "onprem"))
import acceptance_check  # noqa: E402


class _FakeResponse:
    def __init__(self, body: str, *, status: int = 200, headers: dict[str, str] | None = None) -> None:
        self._body = body.encode("utf-8")
        self.status = status
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> bool:
        return False


class _FakeAcceptanceServer:
    def __init__(self, *, env_name: str, dev_enabled: bool, robots_header: str, diag_status: int) -> None:
        self.env_name = env_name
        self.dev_enabled = dev_enabled
        self.robots_header = robots_header
        self.diag_status = diag_status

    def _capabilities_response(self) -> _FakeResponse:
        headers = {"X-Robots-Tag": self.robots_header} if self.robots_header else {}
        payload = {
            "environment": self.env_name,
            "features": {
                "document_studio": True,
                "job_history": True,
                "admin_redrive": False,
                "experimental_vlm_preview": self.dev_enabled,
                "dev_diagnostics_panel": self.dev_enabled,
            },
        }
        return _FakeResponse(json.dumps(payload), headers=headers)

    def _protected_response(self, req: Any, url: str) -> _FakeResponse:
        api_key = req.headers.get("X-api-key") or req.headers.get("X-API-Key")
        if url.endswith("/v1/preview/diagnostics"):
            if self.diag_status >= 400:
                raise urllib.error.HTTPError(url, self.diag_status, "Forbidden", {}, io.BytesIO(b"{}"))
            return _FakeResponse(json.dumps({"diagnostics": "ok"}), status=self.diag_status)
        if not api_key:
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))
        if url.endswith("/metrics"):
            return _FakeResponse("document_jobs_submitted_total 1\n")
        return _FakeResponse(json.dumps({"items": []}))

    def __call__(self, req: Any, timeout: float = 15) -> _FakeResponse:
        _ = timeout
        url = req.full_url
        if url.endswith("/v1/capabilities"):
            return self._capabilities_response()
        if url.endswith(("/v1/preview/diagnostics", "/metrics")) or (
            url.endswith("/v1/documents/jobs") and req.get_method() == "GET"
        ):
            return self._protected_response(req, url)
        if url.endswith("/v1/documents/jobs") and req.get_method() == "POST":
            is_bad = b"accept_bad.pdf" in (req.data or b"")
            return _FakeResponse(json.dumps({"job_id": "job-bad" if is_bad else "job-ok"}))
        static_routes = {
            "/v1/health": json.dumps({"status": "ok"}),
            "/readyz": json.dumps({"ready": True}),
            "/v1/documents/jobs/job-ok": json.dumps({"job_id": "job-ok", "state": "succeeded"}),
            "/v1/documents/jobs/job-bad": json.dumps(
                {"job_id": "job-bad", "state": "rejected", "has_repro_bundle": True}
            ),
            "/artifacts/portable_markdown": '---\npmd_version: "pmd.v1"\n---\nbody\n',
        }
        for suffix, body in static_routes.items():
            if url.endswith(suffix):
                return _FakeResponse(body)
        raise AssertionError(f"Unexpected URL: {url}")


@pytest.mark.unit
def test_acceptance_passes_for_isolated_production_and_development_envs() -> None:
    prod_fn = _FakeAcceptanceServer(env_name="production", dev_enabled=False, robots_header="", diag_status=403)
    with mock.patch("urllib.request.urlopen", side_effect=prod_fn):
        prod_report = acceptance_check.run_acceptance(
            "https://prod.example.com",
            api_key="client-key",
            admin_api_key="admin-key",
            expected_env="production",
        )
    assert prod_report["passed"] is True
    assert prod_report["capabilities_verified"]["ok"] is True
    assert prod_report["capabilities_verified"]["preview_diagnostics_status"] == 403

    dev_fn = _FakeAcceptanceServer(
        env_name="development",
        dev_enabled=True,
        robots_header="noindex, nofollow",
        diag_status=200,
    )
    with mock.patch("urllib.request.urlopen", side_effect=dev_fn):
        dev_report = acceptance_check.run_acceptance(
            "https://dev.example.com",
            api_key="client-key",
            admin_api_key="admin-key",
            expected_env="development",
        )
    assert dev_report["passed"] is True
    assert dev_report["capabilities_verified"]["ok"] is True
    assert dev_report["capabilities_verified"]["preview_diagnostics_status"] == 200


@pytest.mark.unit
def test_acceptance_blocks_misconfigured_production_exposing_dev_flags() -> None:
    leaked_fn = _FakeAcceptanceServer(env_name="production", dev_enabled=True, robots_header="", diag_status=200)
    with mock.patch("urllib.request.urlopen", side_effect=leaked_fn):
        report = acceptance_check.run_acceptance(
            "https://prod.example.com",
            api_key="client-key",
            admin_api_key="admin-key",
            expected_env="production",
        )
    assert report["passed"] is False
    assert report["capabilities_verified"]["ok"] is False
