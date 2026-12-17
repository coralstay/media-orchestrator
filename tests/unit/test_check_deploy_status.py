# ---
# title: test_check_deploy_status
# description: scripts/check_deploy_status.py의 서버리스 배포 정상·고아 과금 자원 차단·Zero Trust 격리·JSON/마크다운 출력 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-17'
# ---
# [왜] 외부 gcloud 네트워크 호출 없이도 고아 GKE·Cloud SQL·고정 IP·로드밸런서·VPC 커넥터·min_instances>0·
#   max_instances>1·버킷 누락·1분 스케줄러 탐지 로직이 회귀하지 않도록 오프라인 단위 테스트로 보장해야 한다.
# [동작] 모의 GCP JSON 스냅샷을 주입해 정상 서버리스 PASS, 고아 과금 자원별 FAIL 및 누수 금액 계산,
#   Cloud Run/버킷 정책 위반 FAIL, 1분 스케줄러 WARN, CLI JSON/마크다운 출력, --quiet API 미활성 폴백을 검증한다.
# [확인] pytest -m unit tests/unit/test_check_deploy_status.py 및 ruff check로 검증한다.
# [한계] 실제 Google Cloud 인증과 라이브 네트워크 응답은 scripts/check_deploy_status.py 직접 실행으로 보완한다.
"""scripts/check_deploy_status.py 단위 테스트."""
from __future__ import annotations

import copy
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _healthy_snapshot() -> dict[str, Any]:
    return {
        "checked_at_utc": "2026-12-17T09:50:00Z",
        "project_id": "media-orchestrator-coralstay",
        "region": "asia-northeast3",
        "service_name": "media-orchestrator-gateway",
        "docs_bucket": "media-orchestrator-coralstay-media-orchestrator-docs",
        "cloud_run_services": [
            {
                "metadata": {
                    "name": "media-orchestrator-gateway",
                    "annotations": {"run.googleapis.com/ingress": "all"},
                },
                "spec": {
                    "template": {
                        "metadata": {
                            "annotations": {
                                "autoscaling.knative.dev/minScale": "0",
                                "autoscaling.knative.dev/maxScale": "1",
                                "run.googleapis.com/cpu-throttling": "true",
                            }
                        }
                    }
                },
                "status": {
                    "url": "https://media-orchestrator-gateway-demo.a.run.app",
                    "latestReadyRevisionName": "media-orchestrator-gateway-00010-ok",
                    "conditions": [{"type": "Ready", "status": "True"}],
                },
            }
        ],
        "storage_buckets": [
            {
                "name": "media-orchestrator-coralstay-media-orchestrator-docs",
                "location": "ASIA-NORTHEAST3",
                "storage_class": "STANDARD",
            }
        ],
        "gke_clusters": [],
        "cloud_sql_instances": [],
        "external_ips": [],
        "forwarding_rules": [],
        "vpc_connectors": [],
        "scheduler_jobs": [],
        "http_probes": [
            {"name": "web_root", "status_code": 200, "expected_statuses": [200], "latency_ms": 95.0, "ok": True},
            {"name": "health", "status_code": 200, "expected_statuses": [200], "latency_ms": 80.0, "ok": True},
            {"name": "readyz", "status_code": 200, "expected_statuses": [200], "latency_ms": 85.0, "ok": True},
            {"name": "metrics_admin_protected", "status_code": 401, "expected_statuses": [401, 403], "latency_ms": 60.0, "ok": True},
        ],
    }


@pytest.mark.unit
def test_healthy_serverless_snapshot_passes_with_zero_leak() -> None:
    from scripts.check_deploy_status import evaluate_deploy_status

    report = evaluate_deploy_status(_healthy_snapshot())
    assert report["overall_status"] == "PASS"
    assert report["estimated_orphan_leak_usd_per_month"] == 0.0
    assert report["failures"] == []
    assert report["warnings"] == []


@pytest.mark.unit
def test_orphan_cost_leaks_trigger_fail_and_sum_monthly_leak() -> None:
    from scripts.check_deploy_status import evaluate_deploy_status

    snap = copy.deepcopy(_healthy_snapshot())
    snap["gke_clusters"] = [{"name": "orphan-gke", "status": "RUNNING"}]
    snap["cloud_sql_instances"] = [{"name": "orphan-sql", "state": "RUNNABLE"}]
    snap["external_ips"] = [{"name": "orphan-ip", "address": "1.2.3.4", "status": "RESERVED"}]
    snap["forwarding_rules"] = [{"name": "orphan-fr"}]
    snap["vpc_connectors"] = [{"name": "orphan-vpc"}]

    report = evaluate_deploy_status(snap)
    assert report["overall_status"] == "FAIL"
    assert report["estimated_orphan_leak_usd_per_month"] == pytest.approx(122.91 + 15.0 + 10.95 + 18.0 + 15.0, abs=0.01)
    assert len(report["failures"]) == 5


@pytest.mark.unit
def test_cloud_run_cap_and_bucket_violations_fail_closed() -> None:
    from scripts.check_deploy_status import evaluate_deploy_status

    snap = copy.deepcopy(_healthy_snapshot())
    ann = snap["cloud_run_services"][0]["spec"]["template"]["metadata"]["annotations"]
    ann["autoscaling.knative.dev/minScale"] = "1"
    ann["autoscaling.knative.dev/maxScale"] = "5"
    ann["run.googleapis.com/cpu-throttling"] = "false"
    snap["storage_buckets"] = []

    report = evaluate_deploy_status(snap)
    assert report["overall_status"] == "FAIL"
    joined = "\n".join(report["failures"])
    for needle in ("min_instances=1", "max_instances=5", "cpu_throttling=false", "산출물 버킷 누락"):
        assert needle in joined


@pytest.mark.unit
def test_minute_scheduler_triggers_warn_and_cli_renders_json_and_markdown() -> None:
    from scripts import check_deploy_status as cds

    snap = copy.deepcopy(_healthy_snapshot())
    snap["scheduler_jobs"] = [{"name": "projects/p/locations/r/jobs/ping-every-min", "schedule": "* * * * *", "state": "ENABLED"}]
    report = cds.evaluate_deploy_status(snap)
    assert report["overall_status"] == "WARN"
    assert any("ping-every-min" in w for w in report["warnings"])

    with mock.patch.object(cds, "collect_live_snapshot", return_value=_healthy_snapshot()):
        buf_json = io.StringIO()
        with redirect_stdout(buf_json):
            rc = cds.main(["--json"])
        assert rc == 0
        assert json.loads(buf_json.getvalue())["overall_status"] == "PASS"

        buf_md = io.StringIO()
        with redirect_stdout(buf_md):
            rc_md = cds.main([])
        assert rc_md == 0
        rendered = buf_md.getvalue()
        assert "고아 과금 자원 점검" in rendered
        assert "`PASS`" in rendered


@pytest.mark.unit
def test_run_gcloud_json_passes_quiet_and_handles_disabled_api() -> None:
    from scripts import check_deploy_status as cds

    fake_proc = mock.Mock(returncode=1, stdout="", stderr="ERROR: API [vpcaccess.googleapis.com] not enabled on project")
    with (
        mock.patch.object(cds.shutil, "which", return_value="/usr/bin/gcloud"),
        mock.patch.object(cds.subprocess, "run", return_value=fake_proc) as run_mock,
    ):
        result = cds._run_gcloud_json(["compute", "networks", "vpc-access", "connectors", "list"], allow_api_disabled=True)
    assert result == []
    assert "--quiet" in run_mock.call_args.args[0]
    assert run_mock.call_args.kwargs.get("stdin") == cds.subprocess.DEVNULL
