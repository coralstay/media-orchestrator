# ---
# title: test_verification_reports
# description: scripts/generate_verification_reports.py 원시 도구 출력 파서 및 SHA-256 무결성 검증 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 기계 생성 리포트 파서가 각 도구의 네이티브 XML/JSON/JSONL 출력을 정확히 집계하고 수동 변조를 차단하는지 보증한다.
# [동작] 도구별 샘플 원시 파일 픽스처로 파싱 함수·마크다운 렌더링·SHA-256 변조 차단(--check)을 검증한다.
# [확인] make test-unit 실행으로 검증한다.
# [한계] 실제 외부 도구 바이너리 호출은 make report 및 GitHub Actions CI 워크플로에서 검증한다.
"""기계 생성 실측 리포트 파서·무결성 단위 테스트."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


@pytest.mark.unit
def test_parsers_extract_exact_metrics_from_native_tool_outputs(tmp_path: Path) -> None:
    from scripts.generate_verification_reports import (
        parse_actionlint_json,
        parse_coverage_json,
        parse_gitleaks_json,
        parse_junit_xml,
        parse_kubeconform_json,
        parse_mutation_json,
        parse_ruff_json,
        parse_terraform_test_jsonl,
        parse_trivy_config_json,
        parse_vitest_json,
    )

    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuites><testsuite tests="10" failures="0" errors="0" skipped="1" time="1.25"/></testsuites>', encoding="utf-8")
    assert parse_junit_xml(junit) == {"tests": 10, "passed": 9, "failures": 0, "errors": 0, "skipped": 1, "duration_s": 1.25}

    cov = tmp_path / "cov.json"
    cov.write_text(json.dumps({"totals": {"num_statements": 100, "covered_lines": 90, "num_branches": 20, "covered_branches": 16, "percent_covered": 88.33}}), encoding="utf-8")
    assert parse_coverage_json(cov)["combined_percent"] == 88.33
    assert parse_coverage_json(cov)["line_percent"] == 90.0
    assert parse_coverage_json(cov)["branch_percent"] == 80.0

    mut = tmp_path / "mut.json"
    mut.write_text(
        json.dumps(
            {
                "min_score_percent": 75.0,
                "target_files": ["preflight.py"],
                "summary": {"total_candidates": 16, "killed": 16, "survived": 0, "mutation_score_percent": 100.0},
            }
        ),
        encoding="utf-8",
    )
    assert parse_mutation_json(mut)["score_percent"] == 100.0
    assert parse_mutation_json(mut)["total_mutants"] == 16

    ruff = tmp_path / "ruff.json"
    ruff.write_text(json.dumps([{"code": "S603"}, {"code": "F401"}]), encoding="utf-8")
    assert parse_ruff_json(ruff) == {"violations": 2, "security_s_violations": 1}

    gl = tmp_path / "gitleaks.json"
    gl.write_text("[]", encoding="utf-8")
    assert parse_gitleaks_json(gl) == {"findings": 0}

    trivy = tmp_path / "trivy.json"
    trivy.write_text(json.dumps({"Results": [{"MisconfSummary": {"Successes": 12}, "Misconfigurations": [{"Severity": "LOW"}]}]}), encoding="utf-8")
    assert parse_trivy_config_json(trivy) == {"passed_checks": 12, "critical": 0, "high": 0, "medium": 0, "low": 1}

    kc = tmp_path / "kc.json"
    kc.write_text(json.dumps({"resources": [{"status": "statusValid"}, {"status": "statusSkipped"}, {"status": "statusInvalid"}]}), encoding="utf-8")
    assert parse_kubeconform_json(kc) == {"resources": 3, "valid": 1, "skipped": 1, "invalid": 1}

    tf = tmp_path / "tf.jsonl"
    tf.write_text('{"type":"test_summary","test_summary":{"passed":4,"failed":0,"errored":0}}\n', encoding="utf-8")
    assert parse_terraform_test_jsonl(tf) == {"passed": 4, "failed": 0, "errored": 0}

    al = tmp_path / "al.json"
    al.write_text("[]", encoding="utf-8")
    assert parse_actionlint_json(al) == {"errors": 0}

    vt = tmp_path / "vt.json"
    vt.write_text(json.dumps({"numTotalTests": 8, "numPassedTests": 8, "numFailedTests": 0, "numTotalTestSuites": 2}), encoding="utf-8")
    assert parse_vitest_json(vt) == {"tests": 8, "passed": 8, "failed": 0, "suites": 2}


@pytest.mark.unit
def test_verify_existing_reports_detects_manual_tampering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.generate_verification_reports as mod

    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    out_dir = tmp_path / "docs" / "reports"
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True)
    raw_file = raw_dir / "ruff.json"
    raw_file.write_text("[]\n", encoding="utf-8")

    summary = {
        "schema_version": 1,
        "git_commit_sha": "abc1234",
        "generated_at_utc": "2026-12-14T00:00:00Z",
        "overall_status": "PASS",
        "passed_tools": 1,
        "total_tools": 1,
        "tools": [
            {
                "id": "ruff",
                "title": "Ruff",
                "version": "ruff 0.17.7",
                "command": "ruff check --output-format=json",
                "status": "PASS",
                "exit_code": 0,
                "elapsed_s": 0.1,
                "raw_file": "docs/reports/raw/ruff.json",
                "sha256": mod.sha256_file(raw_file),
                "metrics": {"violations": 0, "security_s_violations": 0},
            }
        ],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    report_md = out_dir / "VERIFICATION_REPORT.md"
    report_md.write_text(mod.render_markdown(summary), encoding="utf-8")

    assert mod.verify_existing_reports(out_dir) == 0

    # 수동으로 마크다운을 수정하면 --check가 즉시 차단해야 한다.
    report_md.write_text(report_md.read_text(encoding="utf-8") + "\n수동 변조\n", encoding="utf-8")
    assert mod.verify_existing_reports(out_dir) == 1

    # 원시 JSON이 변조되어도 SHA-256 검증으로 차단해야 한다.
    report_md.write_text(mod.render_markdown(summary), encoding="utf-8")
    raw_file.write_text("[{\"code\":\"E501\"}]\n", encoding="utf-8")
    assert mod.verify_existing_reports(out_dir) == 1


@pytest.mark.unit
def test_ci_summary_and_cost_guardrails_formatter(tmp_path: Path) -> None:
    from scripts.generate_verification_reports import format_metrics_summary, render_ci_summary

    junit = tmp_path / "junit.xml"
    junit.write_text('<testsuites><testsuite tests="70" failures="0" errors="0" skipped="0" time="4.2"/></testsuites>', encoding="utf-8")
    cov = tmp_path / "cov.json"
    cov.write_text(json.dumps({"totals": {"num_statements": 100, "covered_lines": 88, "num_branches": 20, "covered_branches": 15, "percent_covered": 85.83}}), encoding="utf-8")

    summary_md = render_ci_summary(junit_path=junit, coverage_path=cov)
    assert "70/70" in summary_md
    assert "85.83%" in summary_md
    assert "$10 오프라인 비용 가드레일 통과" in format_metrics_summary("cost_guardrails", {"exit_code": 0})


@pytest.mark.unit
def test_preserve_missing_keeps_valid_sha256_entries_and_drops_tampered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import scripts.generate_verification_reports as mod

    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)
    out_dir = tmp_path / "docs" / "reports"
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True)
    valid_raw = raw_dir / "source-header.json"
    valid_raw.write_text('{"exit_code": 0}\n', encoding="utf-8")
    tampered_raw = raw_dir / "mutation.json"
    tampered_raw.write_text("{}\n", encoding="utf-8")

    (out_dir / "summary.json").write_text(
        json.dumps(
            {
                "tools": [
                    {"id": "source_header", "raw_file": "docs/reports/raw/source-header.json", "sha256": mod.sha256_file(valid_raw)},
                    {"id": "mutation_l8", "raw_file": "docs/reports/raw/mutation.json", "sha256": "bad_hash"},
                ]
            }
        ),
        encoding="utf-8",
    )
    merged = mod._merge_preserved_tools(out_dir, [{"id": "ruff", "raw_file": "docs/reports/raw/ruff.json", "sha256": "x"}])
    ids = [t["id"] for t in merged]
    assert ids == ["ruff", "source_header"]
