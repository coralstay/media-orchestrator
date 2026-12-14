#!/usr/bin/env python3
# ---
# title: cost_guard
# description: Infracost JSON 산출물에서 월간 추정 비용이 예산 상한(기본 $10 USD) 이하인지 검사하고 마크다운 요약을 생성하는 가드 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Pull Request와 main 푸시 단계에서 인프라 변경이 월간 비용 상한($10 USD)을 초과하기 전에 자동 차단하고,
#   Infracost v2/v0.10 결과를 Step Summary와 Pull Request 코멘트로 투명하게 노출한다.
# [동작] Infracost breakdown/inspect JSON 파일을 파싱해 월간 비용·상한 초과 여부를 판정하고,
#   옵션(--step-summary, --markdown-out, --resources-json) 지정 시 리소스별 과금 요약표를 마크다운으로 기록한다.
# [확인] tests/unit/test_cost_guard.py 및 .github/workflows/cost.yml에서 검증한다.
# [한계] 실제 트래픽 급증 시 실시간 과금 상한은 Cloud Run 물리 제한(min=0, max=1)과 Billing Budget이 담당한다.
"""Infracost JSON 월간 비용 상한 검증 및 마크다운 요약 CLI."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

COMMENT_MARKER = "<!-- media-orchestrator-infracost-gate -->"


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


def _extract_paid_resources(resources_path: Path | None) -> list[tuple[str, float, int]]:
    if resources_path is None or not resources_path.is_file():
        return []
    raw = json.loads(resources_path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return []
    rows: list[tuple[str, float, int]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        cost = float(item.get("cost") or 0.0)
        if cost <= 0.0:
            continue
        cols: dict[str, Any] = item.get("columns") or {}
        name = str(cols.get("resource") or item.get("resource") or "unknown")
        count = int(item.get("count") or 1)
        rows.append((name, cost, count))
    rows.sort(key=lambda r: (-r[1], r[0]))
    return rows


def render_cost_summary_markdown(
    *,
    ok: bool,
    total_usd: float,
    max_monthly_usd: float,
    mode: str,
    paid_resources: list[tuple[str, float, int]] | None = None,
) -> str:
    """GitHub Step Summary 및 Pull Request 코멘트용 마크다운 비용 요약표를 생성한다."""
    verdict = "PASS" if ok else "EXCEEDED"
    lines = [
        COMMENT_MARKER,
        "### Terraform 비용 게이트 (`media-orchestrator` · 월 상한 `$10.00 USD`)",
        "",
        "| 항목 | 실측 결과 |",
        "| :--- | :--- |",
        f"| **최종 판정** | **`{verdict}`** |",
        f"| **추정 월간 비용** | **`${total_usd:.2f} USD/월`** |",
        f"| **월간 예산 상한** | `${max_monthly_usd:.2f} USD/월` |",
        f"| **조회 모드** | `{mode}` |",
    ]
    if paid_resources:
        lines.extend(
            [
                "",
                "| 유료 Terraform 리소스 | 수량 | 추정 월간 비용 (USD) |",
                "| :--- | ---: | ---: |",
            ]
        )
        for name, cost, count in paid_resources[:10]:
            lines.append(f"| `{name}` | {count} | `${cost:.4f}` |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Infracost 월간 비용 상한 가드")
    parser.add_argument("report", type=Path, help="Infracost breakdown/diff JSON 파일 경로")
    parser.add_argument("--max-monthly-usd", type=float, default=10.0, help="허용 월간 최대 비용(USD)")
    parser.add_argument("--resources-json", type=Path, default=None, help="infracost inspect --group-by resource --json 경로")
    parser.add_argument("--mode", default="infracost", help="비용 조회 모드 표기 (예: v2, v1)")
    parser.add_argument("--step-summary", type=Path, default=None, help="GitHub Actions GITHUB_STEP_SUMMARY 경로")
    parser.add_argument("--markdown-out", type=Path, default=None, help="Pull Request 코멘트용 마크다운 출력 경로")
    args = parser.parse_args(argv)

    try:
        ok, total = evaluate_infracost_report(args.report, max_monthly_usd=args.max_monthly_usd)
    except ValueError as exc:
        print(f"[cost-guard] INVALID: {exc}")
        return 1

    paid_resources = _extract_paid_resources(args.resources_json)
    markdown = render_cost_summary_markdown(
        ok=ok,
        total_usd=total,
        max_monthly_usd=args.max_monthly_usd,
        mode=args.mode,
        paid_resources=paid_resources,
    )
    if args.step_summary is not None:
        with args.step_summary.open("a", encoding="utf-8") as handle:
            handle.write("\n" + markdown)
    if args.markdown_out is not None:
        args.markdown_out.write_text(markdown, encoding="utf-8")

    status = "PASS" if ok else "EXCEEDED"
    print(f"[cost-guard] {status}: estimated=${total:.2f}/month (limit=${args.max_monthly_usd:.2f}/month)")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
