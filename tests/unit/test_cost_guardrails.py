# ---
# title: test_cost_guardrails
# description: deploy/gcp/check_cost_guardrails.py 오프라인 정적 비용 가드레일 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Infracost API 키 없이도 과금 폭주 Terraform 변경(상시 기동, GPU·Cloud SQL 추가, 예산 상한 완화)이
#   CI에서 확실히 차단되는지 밀리초 단위 테스트로 보증한다.
# [동작] 실제 deploy/gcp 통과 여부와 변조된 임시 Terraform 디렉터리 위반 차단 여부를 단언한다.
# [확인] make test-unit 실행으로 검증한다.
# [한계] 실제 Terraform 계획(plan)의 동적 변수 주입(-var)은 terraform test 및 Infracost가 병행 검증한다.
"""오프라인 Terraform 비용 가드레일 검사기 단위 테스트."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_GCP_DIR = _ROOT / "deploy" / "gcp"
if str(_GCP_DIR) not in sys.path:
    sys.path.insert(0, str(_GCP_DIR))


@pytest.mark.unit
def test_real_gcp_terraform_passes_static_cost_guardrails() -> None:
    from check_cost_guardrails import check_terraform_dir

    assert check_terraform_dir(_GCP_DIR) == []


@pytest.mark.unit
def test_cost_guardrails_reject_scale_budget_and_gpu_violations(tmp_path: Path) -> None:
    from check_cost_guardrails import check_terraform_dir

    for tf_file in _GCP_DIR.glob("*.tf"):
        shutil.copy2(tf_file, tmp_path / tf_file.name)

    main_path = tmp_path / "main.tf"
    vars_path = tmp_path / "variables.tf"
    main_path.write_text(
        main_path.read_text(encoding="utf-8").replace("min_instance_count = 0", "min_instance_count = 2")
        + '\nresource "google_sql_database_instance" "oops" {}\n# guest_accelerator\n',
        encoding="utf-8",
    )
    vars_path.write_text(
        vars_path.read_text(encoding="utf-8").replace('default     = "14000"', 'default     = "50000"'),
        encoding="utf-8",
    )

    errors = check_terraform_dir(tmp_path)
    joined = "\n".join(errors)
    assert "min_instance_count" in joined
    assert "Cloud SQL" in joined
    assert "GPU" in joined
    assert "14000 KRW" in joined
