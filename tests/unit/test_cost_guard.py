# ---
# title: test_cost_guard
# description: scripts/cost_guard.py 월간 비용 상한(<= $10 USD) 판정 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Infracost 월간 비용 상한 가드 스크립트가 상한 이하 통과·초과 차단·프로젝트 합산 폴백을 정확히 판정하는지 보증한다.
# [동작] 임시 Infracost JSON 픽스처로 evaluate_infracost_report와 main 종료 코드를 검증한다.
# [확인] make test-unit 실행으로 검증한다.
# [한계] 실제 Infracost 클라우드 가격 조회는 INFRACOST_API_KEY가 등록된 환경에서 수행한다.
"""Infracost 비용 상한 가드 단위 테스트."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


@pytest.mark.unit
def test_cost_guard_passes_under_limit_and_blocks_over_limit(tmp_path: Path) -> None:
    from scripts.cost_guard import evaluate_infracost_report, main

    ok_file = tmp_path / "ok.json"
    ok_file.write_text(json.dumps({"totalMonthlyCost": "4.25"}), encoding="utf-8")
    assert evaluate_infracost_report(ok_file, max_monthly_usd=10.0) == (True, 4.25)
    assert main([str(ok_file), "--max-monthly-usd", "10.0"]) == 0

    over_file = tmp_path / "over.json"
    over_file.write_text(json.dumps({"totalMonthlyCost": "14.50"}), encoding="utf-8")
    assert evaluate_infracost_report(over_file, max_monthly_usd=10.0) == (False, 14.5)
    assert main([str(over_file), "--max-monthly-usd", "10.0"]) == 1

    fallback_file = tmp_path / "fallback.json"
    fallback_file.write_text(
        json.dumps({"projects": [{"breakdown": {"totalMonthlyCost": "3.20"}}, {"breakdown": {"totalMonthlyCost": "2.80"}}]}),
        encoding="utf-8",
    )
    ok, total = evaluate_infracost_report(fallback_file, max_monthly_usd=10.0)
    assert ok is True
    assert total == pytest.approx(6.0)

    # Infracost v2 `inspect --json` 형식(`monthly_cost`) 호환 검증
    v2_file = tmp_path / "v2.json"
    v2_file.write_text(json.dumps({"projects": 1, "monthly_cost": "0.7802", "currency": "USD"}), encoding="utf-8")
    v2_ok, v2_total = evaluate_infracost_report(v2_file, max_monthly_usd=10.0)
    assert v2_ok is True
    assert v2_total == pytest.approx(0.7802)

    # 빈 보고서는 Fail-Closed로 차단해야 한다.
    empty_file = tmp_path / "empty.json"
    empty_file.write_text(json.dumps({"projects": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        evaluate_infracost_report(empty_file, max_monthly_usd=10.0)
    assert main([str(empty_file), "--max-monthly-usd", "10.0"]) == 1

    # Step Summary 및 Pull Request 마크다운 요약 생성 검증
    res_file = tmp_path / "resources.json"
    res_file.write_text(
        json.dumps([{"columns": {"resource": "google_storage_bucket.documents"}, "cost": "0.308", "count": 1}]),
        encoding="utf-8",
    )
    summary_file = tmp_path / "summary.md"
    md_file = tmp_path / "comment.md"
    rc = main(
        [
            str(v2_file),
            "--max-monthly-usd",
            "10.0",
            "--mode",
            "v2",
            "--resources-json",
            str(res_file),
            "--step-summary",
            str(summary_file),
            "--markdown-out",
            str(md_file),
        ]
    )
    assert rc == 0
    comment_text = md_file.read_text(encoding="utf-8")
    assert "<!-- media-orchestrator-infracost-gate -->" in comment_text
    assert "$0.78 USD/월" in comment_text
    assert "google_storage_bucket.documents" in comment_text
    assert comment_text.strip() in summary_file.read_text(encoding="utf-8")
