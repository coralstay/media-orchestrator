# ---
# title: test_ops_report
# description: scripts/generate_ops_report.py 라이브 프로브·TLS 만료 임계치·실시간 단가·공급망·SHA-256 무결성 검증 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-17'
# ---
# [왜] 서비스 운영 기계 리포트 생성기가 TLS 만료 경보, 엔드포인트 실패 판정, 단가 예산 초과, 공급망 취약점 차단, 원시 파일 및 마크다운 수동 변조 감지를 오프라인에서 정확히 수행하는지 보증한다.
# [동작] 모의 프로브·단가·공급망·활동 페이로드로 평가 함수와 verify_existing() 변조 차단 및 --preserve-missing 보존 동작을 검증한다.
# [확인] pytest -m unit tests/unit/test_ops_report.py 및 ruff check로 검증한다.
# [한계] 실제 Cloud Run 라이브 엔드포인트 응답 및 서울 리전 실시간 단가 조회는 로컬 실측 실행과 weekly-ops-report.yml에서 병행 확인한다.
"""media-orchestrator 주간 서비스 운영 기계 리포트 단위 테스트."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


@pytest.mark.unit
def test_evaluators_classify_pass_warn_and_fail() -> None:
    from scripts.generate_ops_report import (
        evaluate_live_pricing,
        evaluate_live_probe,
        evaluate_ops_activity,
        evaluate_supply_chain,
    )

    ok_probe = {
        "tls": {"tls_version": "TLSv1.3", "days_remaining": 45},
        "endpoints": [
            {"name": "health", "ok": True, "latency_ms": 120.5, "security_headers": {"strict-transport-security": "max-age=31536000"}},
            {"name": "readyz", "ok": True, "latency_ms": 95.0, "security_headers": {}},
        ],
    }
    status, metrics = evaluate_live_probe(ok_probe)
    assert status == "PASS"
    assert metrics["endpoints_passed"] == 2
    assert metrics["max_latency_ms"] == 120.5

    warn_probe = {**ok_probe, "tls": {"tls_version": "TLSv1.3", "days_remaining": 10}}
    assert evaluate_live_probe(warn_probe)[0] == "WARN"

    fail_probe = {**ok_probe, "tls": {"tls_version": "TLSv1.3", "days_remaining": 0}}
    assert evaluate_live_probe(fail_probe)[0] == "FAIL"

    ok_pricing = {
        "region": "asia-northeast3",
        "quotes": {"cloud_run_cpu_sec": {}},
        "simulation_input": {"monthly_documents": 10000, "monthly_budget_usd": 10.0},
        "unit_economics": {"monthly_total_usd": 1.25, "marginal_cost_per_10k_documents_usd": 0.42, "max_documents_within_budget": 120000},
    }
    assert evaluate_live_pricing(ok_pricing)[0] == "PASS"
    over_pricing = {**ok_pricing, "unit_economics": {**ok_pricing["unit_economics"], "monthly_total_usd": 12.5}}
    assert evaluate_live_pricing(over_pricing)[0] == "FAIL"

    ok_sc = {
        "python_locked_packages": 80,
        "frontend_locked_packages": 120,
        "dependabot_ecosystems": ["uv", "docker", "terraform", "github-actions", "npm"],
        "frontend_npm_audit": {"audit_executed": True, "vulnerabilities": {"critical": 0, "high": 0}},
    }
    assert evaluate_supply_chain(ok_sc)[0] == "PASS"
    bad_sc = {**ok_sc, "frontend_npm_audit": {"audit_executed": True, "vulnerabilities": {"critical": 0, "high": 1}}}
    assert evaluate_supply_chain(bad_sc)[0] == "FAIL"

    act = {
        "commits_last_7d": 5,
        "commits_last_30d": 20,
        "weekly_review_files_count": 2,
        "remote": {"remote_collected": True, "recent_runs_total": 10, "recent_runs_success": 10, "open_weekly_prs": []},
    }
    assert evaluate_ops_activity(act)[0] == "PASS"
    act_warn = {**act, "remote": {**act["remote"], "open_weekly_prs": [{"number": 9}]}}
    assert evaluate_ops_activity(act_warn)[0] == "WARN"


@pytest.mark.unit
def test_render_verify_and_tamper_detection_and_preserve(tmp_path: Path) -> None:
    from scripts.generate_ops_report import (
        _run_or_preserve,
        render_ops_markdown,
        sha256_file,
        verify_existing,
    )

    out_dir = tmp_path / "docs" / "ops-reports"
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True)
    raw_probe = raw_dir / "live-probe.json"
    raw_probe.write_text(json.dumps({"ok": True}) + "\n", encoding="utf-8")

    summary = {
        "schema_version": 1,
        "repository": "coralstay/media-orchestrator",
        "license": "AGPL-3.0-only",
        "service_url": "https://example.run.app",
        "git_commit_sha": "a" * 40,
        "generated_at_utc": "2026-12-14T02:15:00Z",
        "overall_status": "PASS",
        "passed_checks": 1,
        "total_checks": 1,
        "checks": [
            {
                "id": "live_probe",
                "title": "라이브 가용성 · TLS 만료 · 보안 헤더",
                "status": "PASS",
                "source": "live",
                "raw_file": "docs/ops-reports/raw/live-probe.json",
                "sha256": sha256_file(raw_probe),
                "metrics": {
                    "endpoints_passed": 4,
                    "endpoints_total": 4,
                    "tls_version": "TLSv1.3",
                    "tls_days_remaining": 60,
                    "max_latency_ms": 140.0,
                    "hsts_present": True,
                },
            }
        ],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path = out_dir / "OPS_REPORT.md"
    md_path.write_text(render_ops_markdown(summary), encoding="utf-8")
    assert verify_existing(out_dir, repo_root=tmp_path) == 0

    # --preserve-missing은 수집기 실패 시 검증된 기존 스냅샷을 유지해야 한다
    def _boom() -> dict[str, object]:
        raise RuntimeError("offline")

    preserved = _run_or_preserve(
        out_dir=out_dir,
        repo_root=tmp_path,
        check_id="live_probe",
        title="라이브 가용성 · TLS 만료 · 보안 헤더",
        filename="live-probe.json",
        collector=_boom,
        evaluator=lambda _: ("PASS", {}),
        preserve_missing=True,
    )
    assert preserved["source"] == "preserved"

    # 마크다운 수동 변조 감지
    md_path.write_text(md_path.read_text(encoding="utf-8") + "\nmanual\n", encoding="utf-8")
    assert verify_existing(out_dir, repo_root=tmp_path) == 1

    # 원시 JSON 변조 감지
    md_path.write_text(render_ops_markdown(summary), encoding="utf-8")
    raw_probe.write_text('{"ok": false}\n', encoding="utf-8")
    assert verify_existing(out_dir, repo_root=tmp_path) == 1


@pytest.mark.unit
def test_generator_metadata_and_markdown_provenance() -> None:
    from scripts.generate_ops_report import (
        build_generator_metadata,
        render_ops_markdown,
    )

    local_meta = build_generator_metadata(environ={})
    assert local_meta["program"] == "scripts/generate_ops_report.py"
    assert local_meta["workflow"] == ".github/workflows/weekly-ops-report.yml"
    assert len(local_meta["program_sha256"]) == 64
    assert local_meta["trigger"] == "로컬 CLI 직접 실행"

    ci_meta = build_generator_metadata(
        environ={
            "GITHUB_ACTIONS": "true",
            "GITHUB_WORKFLOW": "Weekly Service Operations Report",
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_RUN_ID": "99999",
        }
    )
    assert "GitHub Actions" in ci_meta["trigger"]
    assert "run_id=99999" in ci_meta["trigger"]

    rendered = render_ops_markdown(
        {
            "schema_version": 1,
            "repository": "coralstay/media-orchestrator",
            "license": "AGPL-3.0-only",
            "service_url": "https://example.run.app",
            "git_commit_sha": "c" * 40,
            "generated_at_utc": "2026-12-17T09:40:00Z",
            "generator": ci_meta,
            "overall_status": "PASS",
            "passed_checks": 1,
            "total_checks": 1,
            "checks": [
                {
                    "id": "live_pricing",
                    "title": "서울 리전 실시간 단가 · 문서당 단위 원가",
                    "status": "PASS",
                    "source": "live",
                    "collector_program": ci_meta["collectors"]["live_pricing"],
                    "raw_file": "docs/ops-reports/raw/live-pricing.json",
                    "sha256": "d" * 64,
                    "metrics": {
                        "region": "asia-northeast3",
                        "sku_count": 9,
                        "monthly_documents": 5000,
                        "monthly_total_usd": 1.29,
                        "marginal_cost_per_10k_documents_usd": 2.26,
                        "budget_usd": 10.0,
                    },
                }
            ],
        }
    )
    assert "**리포트 생성 프로그램**: [`scripts/generate_ops_report.py`](../../scripts/generate_ops_report.py)" in rendered
    assert ci_meta["program_sha256"][:16] in rendered
    assert ".github/workflows/weekly-ops-report.yml" in rendered
    assert "| 수집 프로그램 |" in rendered
    assert "scripts/live_pricing.py (Google Cloud Billing Catalog API)" in rendered
