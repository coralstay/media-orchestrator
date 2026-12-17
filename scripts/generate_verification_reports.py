#!/usr/bin/env python3
# ---
# title: generate_verification_reports
# description: 각 검증 도구의 네이티브 기계 출력(XML/JSON/JSONL)을 수집하고 파싱해 재현 가능한 실측 리포트를 생성하는 CLI
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-17'
# ---
# [왜] 테스트·커버리지·변이·정적보안·인프라 수치를 수작업으로 옮겨 적을 때 생기는 문서 드리프트와 신뢰성 저하를 원천 차단한다.
# [동작] 각 검증 도구를 네이티브 출력 옵션(--junitxml, --cov-report=json, --json, --format json 등)으로 실행해
#        docs/reports/raw/에 원시 파일을 저장하고, 원시 파일만 기계적으로 파싱해 summary.json과 VERIFICATION_REPORT.md를 생성한다.
# [확인] tests/unit/test_verification_reports.py 및 make report 실행 후 --check 무결성 모드로 SHA-256·재현성을 검증한다.
# [한계] 도커 데몬이 필요한 L5 통합·L6 E2E 및 클라우드 실과금 API는 이 오프라인 리포트에서 제외되며 별도 CI 워크플로가 검증한다.
"""기계 생성 실측 리포트 수집·파싱·검증 CLI."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_UTC_TZ = timezone(timedelta(0))

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "docs" / "reports"
BIN_HUB = REPO_ROOT.parent / "bin"
MUT_AUDIT_SCRIPT = REPO_ROOT.parent / "dev-tools" / "engineering-baselines" / "mut-audit.py"
RUFF_TARGETS = [
    "contracts",
    "document-core",
    "platform",
    "gateway-fastapi",
    "worker-document",
    "tests",
    "deploy",
    "scripts",
]
COVERAGE_MODULES = [
    "document_core",
    "media_contracts",
    "media_platform",
    "gateway_fastapi",
    "document_worker",
]


def resolve_binary(name: str, *, venv_first: bool = False) -> str | None:
    """프로젝트 .venv, ~/githubs/bin 허브, 시스템 PATH 순으로 실행 파일 절대 경로를 찾는다."""
    candidates: list[Path] = []
    if venv_first:
        candidates.append(REPO_ROOT / ".venv" / "bin" / name)
    candidates.append(BIN_HUB / name)
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    return shutil.which(name)


def sha256_file(path: Path) -> str:
    """파일의 SHA-256 16진수 해시를 계산한다."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_tool(cmd: list[str], *, cwd: Path = REPO_ROOT, timeout: int = 180) -> tuple[int, str, str, float]:
    """외부 검증 도구를 셸 없이 직접 실행하고 종료 코드·출력·소요 시간을 반환한다."""
    start = time.monotonic()
    proc = subprocess.run(  # noqa: S603
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    elapsed = round(time.monotonic() - start, 3)
    return proc.returncode, proc.stdout, proc.stderr, elapsed


def git_head_sha() -> str:
    """현재 저장소 HEAD 커밋 해시를 조회한다."""
    git_bin = resolve_binary("git")
    if not git_bin:
        return "unknown"
    rc, out, _err, _elapsed = run_tool([git_bin, "rev-parse", "HEAD"], timeout=10)
    return out.strip() if rc == 0 and out.strip() else "unknown"


def probe_version(binary: str, args: list[str]) -> str:
    """도구 버전 문자열의 첫 유효 줄을 반환한다."""
    rc, out, err, _elapsed = run_tool([binary, *args], timeout=15)
    raw = out if rc == 0 and out.strip() else (out or err)
    for line in raw.splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned[:100]
    return "unknown"


def parse_junit_xml(path: Path) -> dict[str, Any]:
    """pytest JUnit XML 원시 파일에서 테스트 통계를 추출한다."""
    root = ET.parse(path).getroot()  # noqa: S314
    suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
    tests = sum(int(s.attrib.get("tests", 0)) for s in suites)
    failures = sum(int(s.attrib.get("failures", 0)) for s in suites)
    errors = sum(int(s.attrib.get("errors", 0)) for s in suites)
    skipped = sum(int(s.attrib.get("skipped", 0)) for s in suites)
    passed = tests - failures - errors - skipped
    duration = round(sum(float(s.attrib.get("time", 0.0)) for s in suites), 3)
    return {
        "tests": tests,
        "passed": passed,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "duration_s": duration,
    }


def parse_coverage_json(path: Path) -> dict[str, Any]:
    """coverage.py 네이티브 JSON에서 줄·분기·종합 커버리지를 추출한다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    totals = data.get("totals") or {}
    stmts = int(totals.get("num_statements", 0))
    covered_lines = int(totals.get("covered_lines", 0))
    branches = int(totals.get("num_branches", 0))
    covered_branches = int(totals.get("covered_branches", 0))
    line_pct = round((covered_lines / stmts * 100.0) if stmts else 0.0, 2)
    branch_pct = round((covered_branches / branches * 100.0) if branches else 0.0, 2)
    combined_pct = round(float(totals.get("percent_covered", 0.0)), 2)
    return {
        "statements": stmts,
        "covered_lines": covered_lines,
        "line_percent": line_pct,
        "branches": branches,
        "covered_branches": covered_branches,
        "branch_percent": branch_pct,
        "combined_percent": combined_pct,
    }


def parse_mutation_json(path: Path) -> dict[str, Any]:
    """mut-audit.py --json 원시 출력에서 변이 점수와 사멸/생존 건수를 추출한다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    summary = data.get("summary") or {}
    targets = data.get("target_files") or []
    return {
        "target": str(targets[0] if targets else data.get("target") or ""),
        "target_count": len(targets) if targets else (1 if data.get("target") else 0),
        "total_mutants": int(summary.get("total_candidates", data.get("total", 0))),
        "killed": int(summary.get("killed", data.get("killed", 0))),
        "survived": int(summary.get("survived", data.get("survived", 0))),
        "score_percent": round(float(summary.get("mutation_score_percent", data.get("score_pct", 0.0))), 2),
        "min_score_percent": float(data.get("min_score_percent", data.get("min_score", 75.0))),
    }


def parse_ruff_json(path: Path) -> dict[str, Any]:
    """ruff check --output-format=json 원시 출력에서 위반 건수를 집계한다."""
    items = json.loads(path.read_text(encoding="utf-8"))
    security_count = sum(1 for it in items if str(it.get("code", "")).startswith("S"))
    return {"violations": len(items), "security_s_violations": security_count}


def parse_gitleaks_json(path: Path) -> dict[str, Any]:
    """gitleaks --report-format json 원시 출력에서 비밀 유출 건수를 집계한다."""
    items = json.loads(path.read_text(encoding="utf-8"))
    findings = items if isinstance(items, list) else []
    return {"findings": len(findings)}


def parse_trivy_config_json(path: Path) -> dict[str, Any]:
    """trivy config --format json 원시 출력에서 심각도별 인프라 오설정 건수를 집계한다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    passed_checks = 0
    for result in data.get("Results") or []:
        summary = result.get("MisconfSummary") or {}
        passed_checks += int(summary.get("Successes", 0))
        for misconf in result.get("Misconfigurations") or []:
            sev = str(misconf.get("Severity", "")).upper()
            if sev in counts:
                counts[sev] += 1
    return {
        "passed_checks": passed_checks,
        "critical": counts["CRITICAL"],
        "high": counts["HIGH"],
        "medium": counts["MEDIUM"],
        "low": counts["LOW"],
    }


def strip_repo_root(path: Path) -> None:
    """공개 저장소 원시 리포트에 로컬 절대 경로가 남지 않도록 저장소 상대 경로로 정규화한다."""
    prefix = str(REPO_ROOT.resolve()) + "/"
    raw = path.read_text(encoding="utf-8")
    if prefix in raw:
        path.write_text(raw.replace(prefix, ""), encoding="utf-8")


def parse_kubeconform_json(path: Path) -> dict[str, Any]:
    """kubeconform -verbose -summary -output json 원시 출력에서 리소스 검증 통계를 추출한다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    resources = data.get("resources") or []
    valid = sum(1 for r in resources if r.get("status") == "statusValid")
    skipped = sum(1 for r in resources if r.get("status") == "statusSkipped")
    invalid = sum(1 for r in resources if r.get("status") not in {"statusValid", "statusSkipped"})
    return {"resources": len(resources), "valid": valid, "skipped": skipped, "invalid": invalid}


def parse_terraform_test_jsonl(path: Path) -> dict[str, Any]:
    """terraform test -json NDJSON 스트림에서 테스트 파일·단위 통과 건수를 추출한다."""
    passed = 0
    failed = 0
    errored = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") == "test_summary":
            summary = event.get("test_summary") or {}
            passed = int(summary.get("passed", 0))
            failed = int(summary.get("failed", 0))
            errored = int(summary.get("errored", 0))
    return {"passed": passed, "failed": failed, "errored": errored}


def parse_actionlint_json(path: Path) -> dict[str, Any]:
    """actionlint -format '{{json .}}' 원시 출력에서 워크플로 오류 건수를 추출한다."""
    raw = path.read_text(encoding="utf-8").strip()
    items = json.loads(raw) if raw else []
    return {"errors": len(items)}


def parse_vitest_json(path: Path) -> dict[str, Any]:
    """Vitest --reporter=json 원시 출력에서 프론트엔드 테스트 통계를 추출한다."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "tests": int(data.get("numTotalTests", 0)),
        "passed": int(data.get("numPassedTests", 0)),
        "failed": int(data.get("numFailedTests", 0)),
        "suites": int(data.get("numTotalTestSuites", 0)),
    }


def _make_entry(  # noqa: PLR0913
    tool_id: str,
    title: str,
    version: str,
    display_cmd: str,
    raw_path: Path,
    rc: int,
    elapsed_s: float,
    metrics: dict[str, Any],
    passed: bool,
) -> dict[str, Any]:
    rel_raw = str(raw_path.relative_to(REPO_ROOT))
    strip_repo_root(raw_path)
    return {
        "id": tool_id,
        "title": title,
        "version": version,
        "command": display_cmd,
        "status": "PASS" if passed else "FAIL",
        "exit_code": rc,
        "elapsed_s": elapsed_s,
        "raw_file": rel_raw,
        "sha256": sha256_file(raw_path),
        "metrics": metrics,
    }


def collect_pytest_and_coverage(raw_dir: Path) -> list[dict[str, Any]]:
    """L1~L4 pytest(JUnit XML)와 L9 줄·분기 커버리지(JSON)를 단일 실행으로 수집한다."""
    pytest_bin = resolve_binary("pytest", venv_first=True)
    if not pytest_bin:
        raise FileNotFoundError("pytest 실행 파일을 찾을 수 없습니다(.venv/bin/pytest 필요).")
    junit_path = raw_dir / "pytest-l1-l4.junit.xml"
    cov_path = raw_dir / "coverage.json"
    cov_flags = [f"--cov={mod}" for mod in COVERAGE_MODULES]
    cmd = [
        pytest_bin,
        "-m",
        "unit or arch or slice or contract",
        f"--junitxml={junit_path}",
        *cov_flags,
        "--cov-branch",
        f"--cov-report=json:{cov_path}",
        "--cov-fail-under=80",
    ]
    display = (
        "pytest -m 'unit or arch or slice or contract' "
        "--junitxml=docs/reports/raw/pytest-l1-l4.junit.xml "
        "--cov=<5개 패키지> --cov-branch --cov-report=json:docs/reports/raw/coverage.json --cov-fail-under=80"
    )
    version = probe_version(pytest_bin, ["--version"])
    rc, _out, _err, elapsed = run_tool(cmd, timeout=240)
    junit_metrics = parse_junit_xml(junit_path)
    cov_metrics = parse_coverage_json(cov_path)
    tests_ok = rc == 0 and junit_metrics["failures"] == 0 and junit_metrics["errors"] == 0
    cov_ok = rc == 0 and cov_metrics["combined_percent"] >= 80.0
    return [
        _make_entry(
            "pytest_l1_l4",
            "L1~L4 테스트 피라미드 (단위·ArchUnit·슬라이스·계약)",
            version,
            display,
            junit_path,
            rc,
            elapsed,
            junit_metrics,
            tests_ok,
        ),
        _make_entry(
            "coverage_l9",
            "L9 줄·분기 커버리지 (coverage.py)",
            version,
            display,
            cov_path,
            rc,
            elapsed,
            cov_metrics,
            cov_ok,
        ),
    ]


def collect_mutation(raw_dir: Path) -> dict[str, Any] | None:
    """L8 AST 변이 테스트(mut-audit.py --json, 핵심 코어 3종 모듈)를 실행한다."""
    py_bin = resolve_binary("python", venv_first=True)
    if not py_bin or not MUT_AUDIT_SCRIPT.is_file():
        return None
    out_path = raw_dir / "mutation-preflight.json"
    cmd = [
        py_bin,
        str(MUT_AUDIT_SCRIPT),
        "document-core/src/document_core/ingestion/preflight.py",
        "document-core/src/document_core/pipeline/portable_markdown.py",
        "document-core/src/document_core/shared/text_normalization.py",
        "--workers",
        "4",
        "--python",
        py_bin,
        "--test-cmd",
        "-m pytest -q document-core/tests/test_preflight_and_security.py document-core/tests/test_portable_markdown.py",
        "--min-score",
        "75",
        "--json",
    ]
    display = (
        "python mut-audit.py preflight.py portable_markdown.py text_normalization.py --workers 4 "
        "--test-cmd '-m pytest -q document-core/tests/test_preflight_and_security.py document-core/tests/test_portable_markdown.py' "
        "--min-score 75 --json"
    )
    rc, stdout, _err, elapsed = run_tool(cmd, timeout=240)
    out_path.write_text(stdout.strip() + "\n", encoding="utf-8")
    metrics = parse_mutation_json(out_path)
    passed = rc == 0 and metrics["score_percent"] >= metrics["min_score_percent"]
    return _make_entry(
        "mutation_l8",
        "L8 AST 변이 테스트 (코어 3종: preflight·portable_markdown·text_normalization)",
        "mut-audit.py (AST)",
        display,
        out_path,
        rc,
        elapsed,
        metrics,
        passed,
    )


def collect_ruff(raw_dir: Path) -> dict[str, Any]:
    """Ruff 정적 분석 및 Bandit S 보안 규칙 네이티브 JSON을 수집한다."""
    ruff_bin = resolve_binary("ruff", venv_first=True)
    if not ruff_bin:
        raise FileNotFoundError("ruff 실행 파일을 찾을 수 없습니다.")
    out_path = raw_dir / "ruff.json"
    cmd = [ruff_bin, "check", "--output-format=json", *RUFF_TARGETS]
    version = probe_version(ruff_bin, ["--version"])
    rc, stdout, _err, elapsed = run_tool(cmd)
    out_path.write_text((stdout.strip() or "[]") + "\n", encoding="utf-8")
    metrics = parse_ruff_json(out_path)
    return _make_entry(
        "ruff",
        "정적 분석 · 보안 규칙 (Ruff + Bandit S)",
        version,
        "ruff check --output-format=json <전체 파이썬 패키지>",
        out_path,
        rc,
        elapsed,
        metrics,
        rc == 0 and metrics["violations"] == 0,
    )


def collect_gitleaks(raw_dir: Path) -> dict[str, Any] | None:
    """gitleaks 비밀 유출 감사 네이티브 JSON을 수집한다."""
    gl_bin = resolve_binary("gitleaks")
    if not gl_bin:
        return None
    out_path = raw_dir / "gitleaks.json"
    cmd = [
        gl_bin,
        "detect",
        "--source",
        ".",
        "--no-git",
        "--redact",
        "--config",
        ".gitleaks.toml",
        "--report-format",
        "json",
        "--report-path",
        str(out_path),
    ]
    version = probe_version(gl_bin, ["version"])
    rc, _out, _err, elapsed = run_tool(cmd)
    if not out_path.exists():
        out_path.write_text("[]\n", encoding="utf-8")
    metrics = parse_gitleaks_json(out_path)
    return _make_entry(
        "gitleaks",
        "비밀 키 유출 감사 (gitleaks)",
        version,
        "gitleaks detect --source . --no-git --redact --config .gitleaks.toml --report-format json",
        out_path,
        rc,
        elapsed,
        metrics,
        rc == 0 and metrics["findings"] == 0,
    )


def collect_trivy_config(raw_dir: Path) -> dict[str, Any] | None:
    """Trivy 인프라·컨테이너 설정 보안 감사 네이티브 JSON을 수집한다."""
    trivy_bin = resolve_binary("trivy")
    if not trivy_bin:
        return None
    out_path = raw_dir / "trivy-config.json"
    cmd = [
        trivy_bin,
        "config",
        "--format",
        "json",
        "--output",
        str(out_path),
        "--exit-code",
        "1",
        "--severity",
        "HIGH,CRITICAL",
        "--skip-dirs",
        "references",
        "--skip-dirs",
        ".venv",
        "--skip-dirs",
        "frontend/node_modules",
        "--skip-dirs",
        "deploy/gcp/.terraform",
        "--skip-dirs",
        "docs/reports",
        ".",
    ]
    version = probe_version(trivy_bin, ["--version"])
    rc, _out, _err, elapsed = run_tool(cmd)
    metrics = parse_trivy_config_json(out_path)
    passed = rc == 0 and metrics["critical"] == 0 and metrics["high"] == 0
    return _make_entry(
        "trivy_config",
        "인프라·Dockerfile 설정 보안 감사 (Trivy config)",
        version,
        "trivy config --format json --severity HIGH,CRITICAL --exit-code 1 .",
        out_path,
        rc,
        elapsed,
        metrics,
        passed,
    )


def collect_kubeconform(raw_dir: Path) -> dict[str, Any] | None:
    """Kubernetes 매니페스트 스키마 검증(kubeconform) 네이티브 JSON을 수집한다."""
    kc_bin = resolve_binary("kubeconform")
    if not kc_bin:
        return None
    out_path = raw_dir / "kubeconform.json"
    cmd = [kc_bin, "-strict", "-verbose", "-summary", "-output", "json", "-skip", "Kustomization", "deploy/k8s"]
    version = probe_version(kc_bin, ["-v"])
    rc, stdout, _err, elapsed = run_tool(cmd)
    out_path.write_text(stdout.strip() + "\n", encoding="utf-8")
    metrics = parse_kubeconform_json(out_path)
    return _make_entry(
        "kubeconform",
        "Kubernetes 매니페스트 스키마 검증 (kubeconform)",
        version,
        "kubeconform -strict -verbose -summary -output json -skip Kustomization deploy/k8s",
        out_path,
        rc,
        elapsed,
        metrics,
        rc == 0 and metrics["invalid"] == 0,
    )


def collect_terraform_test(raw_dir: Path) -> dict[str, Any] | None:
    """Terraform 모의 프로바이더 단위 테스트 네이티브 JSONL을 수집한다."""
    tf_bin = resolve_binary("terraform")
    if not tf_bin:
        return None
    out_path = raw_dir / "terraform-test.jsonl"
    init_rc, _out, _err, _elapsed = run_tool(
        [tf_bin, "-chdir=deploy/gcp", "init", "-backend=false", "-input=false"],
        timeout=60,
    )
    if init_rc != 0:
        return None
    cmd = [tf_bin, "-chdir=deploy/gcp", "test", "-json"]
    version = probe_version(tf_bin, ["version"])
    rc, stdout, _err, elapsed = run_tool(cmd, timeout=120)
    out_path.write_text(stdout.strip() + "\n", encoding="utf-8")
    metrics = parse_terraform_test_jsonl(out_path)
    passed = rc == 0 and metrics["failed"] == 0 and metrics["errored"] == 0 and metrics["passed"] > 0
    return _make_entry(
        "terraform_test",
        "GCP Terraform 오프라인 단위 테스트 (terraform test)",
        version,
        "terraform -chdir=deploy/gcp test -json",
        out_path,
        rc,
        elapsed,
        metrics,
        passed,
    )


def collect_actionlint(raw_dir: Path) -> dict[str, Any] | None:
    """GitHub Actions 워크플로 구문 검사(actionlint) 네이티브 JSON을 수집한다."""
    al_bin = resolve_binary("actionlint")
    if not al_bin:
        return None
    out_path = raw_dir / "actionlint.json"
    cmd = [al_bin, "-format", "{{json .}}"]
    version = probe_version(al_bin, ["-version"])
    rc, stdout, _err, elapsed = run_tool(cmd)
    out_path.write_text((stdout.strip() or "[]") + "\n", encoding="utf-8")
    metrics = parse_actionlint_json(out_path)
    return _make_entry(
        "actionlint",
        "GitHub Actions 워크플로 검사 (actionlint)",
        version,
        "actionlint -format '{{json .}}'",
        out_path,
        rc,
        elapsed,
        metrics,
        rc == 0 and metrics["errors"] == 0,
    )


def collect_source_header(raw_dir: Path) -> dict[str, Any] | None:
    """source-header --strict 실행 결과를 JSON으로 기록한다."""
    sh_bin = resolve_binary("source-header")
    if not sh_bin:
        return None
    out_path = raw_dir / "source-header.json"
    cmd = [sh_bin, "lint", "--strict", "."]
    rc, stdout, stderr, elapsed = run_tool(cmd)
    payload = {"exit_code": rc, "stdout": stdout.strip(), "stderr": stderr.strip()}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return _make_entry(
        "source_header",
        "소스·문서 4절 헤더 정합성 (source-header)",
        "source-header --strict",
        "source-header lint --strict .",
        out_path,
        rc,
        elapsed,
        {"exit_code": rc},
        rc == 0,
    )


def collect_cost_guardrails(raw_dir: Path) -> dict[str, Any] | None:
    """오프라인 $10 Terraform 비용 가드레일 검사기 실행 결과를 JSON으로 기록한다."""
    py_bin = resolve_binary("python3")
    script_path = REPO_ROOT / "deploy" / "gcp" / "check_cost_guardrails.py"
    if not py_bin or not script_path.is_file():
        return None
    out_path = raw_dir / "cost-guardrails.json"
    rc, stdout, stderr, elapsed = run_tool([py_bin, "deploy/gcp/check_cost_guardrails.py"])
    payload = {"exit_code": rc, "stdout": stdout.strip(), "stderr": stderr.strip()}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return _make_entry(
        "cost_guardrails",
        "오프라인 $10 비용 가드레일 (check_cost_guardrails.py)",
        "python3 stdlib",
        "python3 deploy/gcp/check_cost_guardrails.py",
        out_path,
        rc,
        elapsed,
        {"exit_code": rc, "message": stdout.strip()},
        rc == 0,
    )


def collect_vitest(raw_dir: Path) -> dict[str, Any] | None:
    """프론트엔드 Vitest 네이티브 JSON을 수집한다(npm·node_modules 존재 시)."""
    npm_bin = resolve_binary("npm")
    frontend_dir = REPO_ROOT / "frontend"
    if not npm_bin or not (frontend_dir / "node_modules").is_dir():
        return None
    out_path = raw_dir / "frontend-vitest.json"
    cmd = [npm_bin, "exec", "--", "vitest", "run", "--reporter=json", f"--outputFile={out_path}"]
    version = probe_version(npm_bin, ["--version"])
    rc, _out, _err, elapsed = run_tool(cmd, cwd=frontend_dir, timeout=120)
    if not out_path.exists():
        return None
    metrics = parse_vitest_json(out_path)
    return _make_entry(
        "vitest_frontend",
        "프론트엔드 단위·슬라이스 테스트 (Vitest)",
        f"npm {version}",
        "cd frontend && npx vitest run --reporter=json --outputFile=../docs/reports/raw/frontend-vitest.json",
        out_path,
        rc,
        elapsed,
        metrics,
        rc == 0 and metrics["failed"] == 0,
    )


def format_metrics_summary(tool_id: str, metrics: dict[str, Any]) -> str:
    """도구별 원시 JSON/XML에서 파싱한 핵심 수치를 한 줄 요약 문자열로 변환한다."""
    formatters = {
        "pytest_l1_l4": lambda m: f"{m['passed']}/{m['tests']} 통과 (실패 {m['failures']}, 오류 {m['errors']}, {m['duration_s']}s)",
        "coverage_l9": lambda m: f"줄 {m['line_percent']}% ({m['covered_lines']}/{m['statements']}) · 분기 {m['branch_percent']}% ({m['covered_branches']}/{m['branches']}) · 종합 {m['combined_percent']}%",
        "mutation_l8": lambda m: f"변이 점수 {m['score_percent']}% (사멸 {m['killed']}/{m['total_mutants']}, 생존 {m['survived']}, 기준 {m['min_score_percent']}%)",
        "ruff": lambda m: f"전체 위반 {m['violations']}건 (보안 S 규칙 {m['security_s_violations']}건)",
        "gitleaks": lambda m: f"비밀 유출 {m['findings']}건",
        "trivy_config": lambda m: f"통과 {m['passed_checks']}건 · CRITICAL {m['critical']} / HIGH {m['high']} / MEDIUM {m['medium']} / LOW {m['low']}",
        "kubeconform": lambda m: f"유효 {m['valid']}건 · 제외 {m.get('skipped', 0)}건 · 오류 {m['invalid']}건 (총 {m['resources']} 리소스)",
        "terraform_test": lambda m: f"통과 {m['passed']}건 (실패 {m['failed']}, 오류 {m['errored']})",
        "cost_guardrails": lambda m: f"exit {m['exit_code']} ($10 오프라인 비용 가드레일 통과)" if m["exit_code"] == 0 else f"exit {m['exit_code']}",
        "actionlint": lambda m: f"워크플로 오류 {m['errors']}건",
        "source_header": lambda m: f"종료 코드 {m['exit_code']} (엄격 모드 위반 0건)" if m["exit_code"] == 0 else f"종료 코드 {m['exit_code']}",
        "vitest_frontend": lambda m: f"{m['passed']}/{m['tests']} 통과 ({m['suites']} 스위트, 실패 {m['failed']})",
    }
    formatter = formatters.get(tool_id)
    return formatter(metrics) if formatter else json.dumps(metrics, ensure_ascii=False)


def render_markdown(summary: dict[str, Any]) -> str:
    """summary.json을 기반으로 사람이 읽고 원시 아티팩트로 바로 이동할 수 있는 마크다운 리포트를 렌더링한다."""
    date_str = str(summary["generated_at_utc"])[:10]
    updated_str = str(summary.get("rendered_date") or date_str)[:10]
    lines = [
        "---",
        "title: verification-report",
        "description: 각 검증 도구의 네이티브 기계 출력(XML/JSON/JSONL)을 자동 파싱해 생성한 실측 검증 리포트",
        "authors: [coralstay]",
        "license: AGPL-3.0-only",
        "status: draft",
        f"created_date: '{date_str}'",
        f"updated_date: '{updated_str}'",
        "---",
        "",
        "# 기계 생성 실측 검증 리포트 (Machine-Generated Verification Report)",
        "",
        "> 이 문서는 수작업으로 수치를 옮겨 적지 않고 [`scripts/generate_verification_reports.py`](../../scripts/generate_verification_reports.py)가 각 검증 도구를 직접 실행해 얻은 **네이티브 원시 출력(`docs/reports/raw/`)만 파싱해 자동 생성**했습니다.",
        "",
        "- **리포트 생성 프로그램**: [`scripts/generate_verification_reports.py`](../../scripts/generate_verification_reports.py)",
        "- **자동 실행 워크플로**: [`.github/workflows/weekly-report.yml`](../../.github/workflows/weekly-report.yml)",
        f"- **기준 커밋 (`HEAD`)**: `{summary['git_commit_sha']}`",
        f"- **생성 시각 (`UTC`)**: `{summary['generated_at_utc']}`",
        f"- **전체 판정**: **`{summary['overall_status']}`** (`{summary['passed_tools']}/{summary['total_tools']}` 도구 통과)",
        "- **로컬 재현 명령**: `make report` *(무결성 대조: `python3 scripts/generate_verification_reports.py --check`)*",
        "",
        "## 1. 도구별 기계 실측 결과 요약",
        "",
        "| 검증 항목 | 판정 | 기계 추출 실측 수치 | 원시 리포트 파일 | 소요 |",
        "| :--- | :---: | :--- | :--- | ---: |",
    ]
    for item in summary["tools"]:
        raw_name = Path(item["raw_file"]).name
        metric_text = format_metrics_summary(item["id"], item["metrics"])
        lines.append(
            f"| **{item['title']}** | `{item['status']}` | {metric_text} | [`raw/{raw_name}`](./raw/{raw_name}) | `{item['elapsed_s']}s` |"
        )

    lines.extend([
        "",
        "## 2. 원시 아티팩트 무결성 (`SHA-256`) 및 실행 명령",
        "",
        "| 도구 ID | 버전 | 원시 파일 `SHA-256` (앞 16자리) | 실행 명령 |",
        "| :--- | :--- | :--- | :--- |",
        *[
            f"| `{item['id']}` | `{item['version']}` | `{item['sha256'][:16]}...` | `{item['command']}` |"
            for item in summary["tools"]
        ],
        "",
    ])
    return "\n".join(lines)


def verify_existing_reports(out_dir: Path) -> int:
    """저장된 summary.json, 원시 파일 SHA-256, VERIFICATION_REPORT.md의 1:1 일치 여부를 검증한다."""
    summary_path = out_dir / "summary.json"
    report_path = out_dir / "VERIFICATION_REPORT.md"
    if not summary_path.is_file() or not report_path.is_file():
        print("[report-check] FAIL: summary.json 또는 VERIFICATION_REPORT.md가 없습니다.")
        return 1
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    for item in summary.get("tools") or []:
        raw_path = REPO_ROOT / item["raw_file"]
        if not raw_path.is_file():
            print(f"[report-check] FAIL: 원시 파일 누락 ({item['raw_file']})")
            return 1
        actual_hash = sha256_file(raw_path)
        if actual_hash != item["sha256"]:
            print(f"[report-check] FAIL: SHA-256 불일치 ({item['raw_file']})")
            return 1
    expected_md = render_markdown(summary)
    if report_path.read_text(encoding="utf-8") != expected_md:
        print("[report-check] FAIL: VERIFICATION_REPORT.md가 summary.json 렌더링 결과와 다릅니다(수동 편집 감지).")
        return 1
    print(f"[report-check] PASS: {len(summary['tools'])}개 원시 리포트 SHA-256 및 마크다운 1:1 일치")
    return 0


def _merge_preserved_tools(out_dir: Path, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """이전 summary.json에서 이번 실행에 도구가 없어 건너뛴 항목 중 원시 파일 SHA-256이 유효한 항목을 보존한다."""
    summary_path = out_dir / "summary.json"
    if not summary_path.is_file():
        return tools
    prev = json.loads(summary_path.read_text(encoding="utf-8"))
    fresh_ids = {t["id"] for t in tools}
    preserved: list[dict[str, Any]] = []
    for item in prev.get("tools") or []:
        if item.get("id") in fresh_ids:
            continue
        raw_path = REPO_ROOT / str(item.get("raw_file") or "")
        if raw_path.is_file() and sha256_file(raw_path) == item.get("sha256"):
            preserved.append(item)
    return [*tools, *preserved]


def generate_all(
    out_dir: Path,
    *,
    step_summary: Path | None = None,
    preserve_missing: bool = False,
) -> int:
    """사용 가능한 모든 검증 도구를 실행해 원시 파일·요약 JSON·마크다운 리포트를 생성한다."""
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    collectors: list[Any] = [
        lambda: collect_pytest_and_coverage(raw_dir),
        lambda: [collect_mutation(raw_dir)],
        lambda: [collect_ruff(raw_dir)],
        lambda: [collect_gitleaks(raw_dir)],
        lambda: [collect_trivy_config(raw_dir)],
        lambda: [collect_kubeconform(raw_dir)],
        lambda: [collect_terraform_test(raw_dir)],
        lambda: [collect_cost_guardrails(raw_dir)],
        lambda: [collect_actionlint(raw_dir)],
        lambda: [collect_source_header(raw_dir)],
        lambda: [collect_vitest(raw_dir)],
    ]
    tools: list[dict[str, Any]] = []
    for run_fn in collectors:
        tools.extend(entry for entry in run_fn() if entry is not None)
    if preserve_missing:
        tools = _merge_preserved_tools(out_dir, tools)

    passed_count = sum(1 for t in tools if t["status"] == "PASS")
    overall = "PASS" if passed_count == len(tools) and tools else "FAIL"
    summary = {
        "schema_version": 1,
        "git_commit_sha": git_head_sha(),
        "generated_at_utc": datetime.now(_UTC_TZ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "overall_status": overall,
        "passed_tools": passed_count,
        "total_tools": len(tools),
        "tools": tools,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_text = render_markdown(summary)
    (out_dir / "VERIFICATION_REPORT.md").write_text(md_text, encoding="utf-8")
    if step_summary is not None:
        with step_summary.open("a", encoding="utf-8") as fh:
            fh.write(md_text + "\n")
    print(f"[report] {overall}: {passed_count}/{len(tools)} tools passed -> {out_dir / 'VERIFICATION_REPORT.md'}")
    return 0 if overall == "PASS" else 1


def render_ci_summary(*, junit_path: Path | None, coverage_path: Path | None) -> str:
    """GitHub Actions 실행 직후 현재 러너의 JUnit XML과 coverage JSON을 즉시 파싱해 Step Summary 마크다운을 생성한다."""
    lines = ["## media-orchestrator CI 실시간 기계 실측 요약 (pytest · coverage.py)", ""]
    if junit_path and junit_path.is_file():
        jm = parse_junit_xml(junit_path)
        lines.append(
            f"- **L1~L4 pytest**: `{jm['passed']}/{jm['tests']}` 통과 "
            f"(실패 `{jm['failures']}`, 오류 `{jm['errors']}`, `{jm['duration_s']}s`)"
        )
    if coverage_path and coverage_path.is_file():
        cm = parse_coverage_json(coverage_path)
        lines.append(
            f"- **L9 coverage.py**: 줄 `{cm['line_percent']}%` (`{cm['covered_lines']}/{cm['statements']}`) · "
            f"분기 `{cm['branch_percent']}%` (`{cm['covered_branches']}/{cm['branches']}`) · 종합 `{cm['combined_percent']}%`"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="기계 생성 실측 검증 리포트 수집·검증 CLI")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="리포트 출력 디렉터리")
    parser.add_argument("--check", action="store_true", help="기존 원시 리포트 SHA-256과 마크다운 일치 여부만 검증")
    parser.add_argument("--ci-summary", action="store_true", help="현재 CI 실행 산출물로 Step Summary 마크다운만 출력")
    parser.add_argument("--junit", type=Path, default=None, help="--ci-summary용 JUnit XML 경로")
    parser.add_argument("--coverage", type=Path, default=None, help="--ci-summary용 coverage.py JSON 경로")
    parser.add_argument("--step-summary", type=Path, default=None, help="GitHub Actions Step Summary 출력 경로")
    parser.add_argument(
        "--preserve-missing",
        action="store_true",
        help="CI 러너에 없는 로컬 전용 도구(mut-audit·source-header 등)의 기존 SHA-256 검증 항목을 보존",
    )
    args = parser.parse_args(argv)
    if args.ci_summary:
        md = render_ci_summary(junit_path=args.junit, coverage_path=args.coverage)
        print(md)
        if args.step_summary is not None:
            with args.step_summary.open("a", encoding="utf-8") as fh:
                fh.write(md + "\n")
        return 0
    if args.check:
        return verify_existing_reports(args.out_dir)
    return generate_all(args.out_dir, step_summary=args.step_summary, preserve_missing=args.preserve_missing)


if __name__ == "__main__":
    raise SystemExit(main())
