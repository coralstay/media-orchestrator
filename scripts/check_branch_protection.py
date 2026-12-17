#!/usr/bin/env python3
# ---
# title: check_branch_protection
# description: GitHub main 브랜치 보호 설정(필수 상태 검사 9종·enforce_admins·서명 강제·직선 이력·강제 푸시 차단) 드리프트를 검증하는 CLI
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-17'
# updated_date: '2026-12-17'
# ---
# [왜] 워크플로 파일이 완벽해도 GitHub 저장소 설정에서 필수 상태 검사·관리자 적용(enforce_admins)·
#   커밋 서명 강제가 풀려 있으면 실패한 풀 리퀘스트도 우회 병합될 수 있으므로 서버 설정 드리프트를 검증해야 한다.
# [동작] gh api로 대상 저장소의 main 브랜치 보호 JSON을 조회한 뒤 순수 평가 함수로 필수 검사 9종(비용 게이트 포함),
#   strict 최신화, enforce_admins, required_signatures, required_linear_history, 강제 푸시/삭제 차단을 대조한다.
# [확인] tests/unit/test_check_branch_protection.py 단위 테스트 및 실제 coralstay/media-orchestrator 라이브 조회로 검증한다.
# [한계] 읽기 전용 감시 도구이며, 보호 규칙 변경은 저장소 관리자 권한으로 별도 적용해야 한다.
"""GitHub main 브랜치 보호 정책 드리프트 점검 CLI."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from typing import Any

DEFAULT_REPO = "coralstay/media-orchestrator"
DEFAULT_BRANCH = "main"
EXPECTED_REQUIRED_CHECKS: tuple[str, ...] = (
    "fast-gates",
    "coverage",
    "integration-and-e2e",
    "secret-and-sast",
    "iac-and-container-scan",
    "frontend",
    "sonar",
    "Source Header (YAML header + [왜][동작][확인][한계] strict lint)",
    "Terraform Cost Policy & Infracost ($10 Monthly Gate)",
)


def evaluate_branch_protection(
    protection: dict[str, Any],
    *,
    expected_checks: tuple[str, ...] = EXPECTED_REQUIRED_CHECKS,
) -> dict[str, Any]:
    """GitHub 브랜치 보호 응답 JSON이 필수 보안·품질 정책을 모두 강제하는지 평가한다."""
    failures: list[str] = []

    rsc = protection.get("required_status_checks") or {}
    if not bool(rsc.get("strict")):
        failures.append("required_status_checks.strict가 false입니다(병합 전 main 최신화 미강제).")

    actual_contexts = set(rsc.get("contexts") or [])
    for check in rsc.get("checks") or []:
        if isinstance(check, dict) and check.get("context"):
            actual_contexts.add(str(check["context"]))

    missing_checks = [name for name in expected_checks if name not in actual_contexts]
    if missing_checks:
        failures.append(f"필수 상태 검사 누락({len(missing_checks)}건): {', '.join(missing_checks)}")

    if not bool((protection.get("enforce_admins") or {}).get("enabled")):
        failures.append("enforce_admins.enabled가 false입니다(관리자 우회 병합 허용 상태).")
    if not bool((protection.get("required_signatures") or {}).get("enabled")):
        failures.append("required_signatures.enabled가 false입니다(서명 없는 커밋 허용 상태).")
    if not bool((protection.get("required_linear_history") or {}).get("enabled")):
        failures.append("required_linear_history.enabled가 false입니다(직선 이력 미강제).")
    if bool((protection.get("allow_force_pushes") or {}).get("enabled")):
        failures.append("allow_force_pushes.enabled가 true입니다(강제 푸시 허용 상태).")
    if bool((protection.get("allow_deletions") or {}).get("enabled")):
        failures.append("allow_deletions.enabled가 true입니다(브랜치 삭제 허용 상태).")

    return {
        "overall_status": "FAIL" if failures else "PASS",
        "expected_checks_count": len(expected_checks),
        "actual_checks_count": len(actual_contexts),
        "missing_checks": missing_checks,
        "enforce_admins": bool((protection.get("enforce_admins") or {}).get("enabled")),
        "required_signatures": bool((protection.get("required_signatures") or {}).get("enabled")),
        "required_linear_history": bool((protection.get("required_linear_history") or {}).get("enabled")),
        "strict": bool(rsc.get("strict")),
        "failures": failures,
    }


def fetch_branch_protection(repo: str, branch: str) -> dict[str, Any]:
    """gh api를 사용해 GitHub 브랜치 보호 설정 JSON을 읽기 전용으로 조회한다."""
    gh_bin = shutil.which("gh")
    if not gh_bin:
        raise RuntimeError("gh CLI를 찾을 수 없습니다.")
    proc = subprocess.run(  # noqa: S603
        [gh_bin, "api", f"repos/{repo}/branches/{branch}/protection"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"gh api 브랜치 보호 조회 실패: {proc.stderr.strip()}")
    parsed = json.loads(proc.stdout)
    if not isinstance(parsed, dict):
        raise RuntimeError("브랜치 보호 응답이 JSON 객체가 아닙니다.")
    return parsed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GitHub main 브랜치 보호 정책 드리프트 점검 도구")
    parser.add_argument("--repo", default=DEFAULT_REPO, help="owner/repo 이름")
    parser.add_argument("--branch", default=DEFAULT_BRANCH, help="점검할 보호 브랜치 이름")
    parser.add_argument("--json", action="store_true", help="JSON 형식으로 출력")
    args = parser.parse_args(argv)

    try:
        raw = fetch_branch_protection(args.repo, args.branch)
    except RuntimeError as exc:
        print(f"[BRANCH PROTECTION ERROR] {exc}", file=sys.stderr)
        return 2

    report = evaluate_branch_protection(raw)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report["overall_status"] == "PASS":
        print(
            f"[BRANCH PROTECTION PASS] {args.repo}:{args.branch} — "
            f"필수 검사 {report['expected_checks_count']}종 · strict · enforce_admins · 서명 · 직선 이력 모두 활성"
        )
    else:
        print(f"[BRANCH PROTECTION FAIL] {args.repo}:{args.branch}", file=sys.stderr)
        for item in report["failures"]:
            print(f"  - {item}", file=sys.stderr)
    return 0 if report["overall_status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
