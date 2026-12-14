#!/usr/bin/env python3
# ---
# title: cost_guard
# description: Infracost JSON 산출물에서 월간 추정 비용이 예산 상한(기본 $10 USD) 이하인지 검사하는 가드 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Pull Request 단계에서 인프라 변경이 월간 비용 상한($10 USD)을 초과하기 전에 자동 차단한다.
# [동작] Infracost breakdown/diff JSON 파일을 읽어 프로젝트별·총 월간 비용을 검증하고 초과 시 종료 코드 1을 반환한다.
# [확인] tests/unit/test_cost_guard.py 및 .github/workflows/cost.yml에서 검증한다.
# [한계] 실제 트래픽 급증 시 실시간 과금 상한은 Cloud Run 물리 제한(min=0, max=1)과 Billing Budget이 담당한다.
"""Infracost JSON 월간 비용 상한 검증 CLI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def evaluate_infracost_report(report_path: Path, *, max_monthly_usd: float) -> tuple[bool, float]:
    """Infracost v0.10/v2 JSON 파일의 총 월간 추정 비용을 파싱하고 상한 초과 여부를 반환한다(빈 보고서는 Fail-Closed)."""
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Infracost 보고서 최상위는 JSON 객체여야 합니다.")
    raw_total = payload.get("totalMonthlyCost")
    if raw_total in (None, ""):
        raw_total = payload.get("monthly_cost")
    if raw_total not in (None, ""):
        total = float(raw_total)
    else:
        projects = payload.get("projects")
        project_details = payload.get("project_details")
        if isinstance(projects, list) and projects:
            total = sum(float((p.get("breakdown") or {}).get("totalMonthlyCost") or 0.0) for p in projects)
        elif isinstance(project_details, list) and project_details:
            total = sum(float(p.get("monthly_cost") or 0.0) for p in project_details)
        else:
            raise ValueError("Infracost 보고서에 유효한 월간 비용 항목이 없습니다(Fail-Closed).")
    return total <= max_monthly_usd, total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Infracost 월간 비용 상한 가드")
    parser.add_argument("report", type=Path, help="Infracost breakdown/diff JSON 파일 경로")
    parser.add_argument("--max-monthly-usd", type=float, default=10.0, help="허용 월간 최대 비용(USD)")
    args = parser.parse_args(argv)

    try:
        ok, total = evaluate_infracost_report(args.report, max_monthly_usd=args.max_monthly_usd)
    except ValueError as exc:
        print(f"[cost-guard] INVALID: {exc}")
        return 1
    status = "PASS" if ok else "EXCEEDED"
    print(f"[cost-guard] {status}: estimated=${total:.2f}/month (limit=${args.max_monthly_usd:.2f}/month)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
