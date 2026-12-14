#!/usr/bin/env python3
# ---
# title: deploy/gcp/check_cost_guardrails
# description: Infracost API 키 없이도 과금 폭주 Terraform 변경을 차단하는 오프라인 정적 비용 가드레일 검사기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 외부 Infracost API 키가 없는 로컬·Pull Request 환경에서도 Cloud Run 상시 기동(min>0),
#   고비용 리소스(Cloud SQL·GKE·GPU) 추가, 월 10달러(14,000 KRW) 예산 상한 해제를 즉시 차단해야 한다.
# [동작] deploy/gcp/*.tf를 정적 파싱해 deploy_mode·Cloud Run 상한·cpu_idle·고비용 리소스 금지·
#   수명주기 규칙·google_billing_budget 상한을 검증하고 위반 시 종료 코드 1을 반환한다.
# [확인] tests/unit/test_cost_guardrails.py 단위 테스트와 GitHub Actions cost.yml·ci.yml 통과로 검증한다.
# [한계] 동적 트래픽 기반 송신(egress) 요금과 실시간 청구액은 Cloud Billing Budget 경보 및 make pricing으로 병행 감시한다.
"""media-orchestrator Google Cloud Platform Terraform 오프라인 정적 비용 가드레일 검사기."""
from __future__ import annotations

import pathlib
import re
import sys

MAX_CLOUD_RUN_INSTANCES = 1
MAX_BUDGET_KRW = 14000
MAX_BUDGET_USD = 10
MAX_GCS_DELETE_AGE_DAYS = 90
MAX_GCS_MULTIPART_AGE_DAYS = 7
MAX_AR_KEEP_COUNT = 10


def check_terraform_dir(tf_dir: pathlib.Path) -> list[str]:  # ---- 1
    """Terraform 디렉터리의 .tf 파일을 정적 검사해 비용 가드레일 위반 메시지 목록을 반환한다."""
    variables_path = tf_dir / "variables.tf"
    main_path = tf_dir / "main.tf"
    if not variables_path.is_file() or not main_path.is_file():
        return [f"필수 Terraform 파일 누락: {tf_dir}"]

    variables_tf = variables_path.read_text(encoding="utf-8")
    main_tf = main_path.read_text(encoding="utf-8")
    all_tf = "\n".join(p.read_text(encoding="utf-8") for p in sorted(tf_dir.glob("*.tf")))

    errors: list[str] = []
    _check_variables(variables_tf, errors)
    _check_cloud_run_and_forbidden(main_tf, all_tf, errors)
    _check_storage_and_budget(main_tf, errors)
    return errors


def _check_variables(variables_tf: str, errors: list[str]) -> None:
    mode_match = re.search(r'variable\s+"deploy_mode"[^}]*default\s*=\s*"([^"]+)"', variables_tf, re.DOTALL)
    if not mode_match or mode_match.group(1) != "managed":
        found = mode_match.group(1) if mode_match else "<missing>"
        errors.append(f"deploy_mode default '{found}' must stay 'managed' (scale-to-zero Cloud Run)")

    max_inst_match = re.search(r'variable\s+"cloud_run_max_instances"[^}]*default\s*=\s*(\d+)', variables_tf, re.DOTALL)
    if not max_inst_match or int(max_inst_match.group(1)) > MAX_CLOUD_RUN_INSTANCES:
        found = max_inst_match.group(1) if max_inst_match else "<missing>"
        errors.append(f"cloud_run_max_instances default '{found}' exceeds {MAX_CLOUD_RUN_INSTANCES}")

    currency_match = re.search(r'variable\s+"monthly_budget_currency"[^}]*default\s*=\s*"([^"]+)"', variables_tf, re.DOTALL)
    units_match = re.search(r'variable\s+"monthly_budget_units"[^}]*default\s*=\s*"(\d+)"', variables_tf, re.DOTALL)
    currency = currency_match.group(1) if currency_match else ""
    units = int(units_match.group(1)) if units_match else -1
    if currency == "KRW":
        if units <= 0 or units > MAX_BUDGET_KRW:
            errors.append(f"monthly_budget_units '{units} KRW' exceeds {MAX_BUDGET_KRW} KRW (~$10 USD) cap")
    elif currency == "USD":
        if units <= 0 or units > MAX_BUDGET_USD:
            errors.append(f"monthly_budget_units '{units} USD' exceeds ${MAX_BUDGET_USD} USD cap")
    else:
        errors.append(f"monthly_budget_currency '{currency or '<missing>'}' must be KRW (<=14000) or USD (<=10)")


def _check_cloud_run_and_forbidden(main_tf: str, all_tf: str, errors: list[str]) -> None:
    if not re.search(r"min_instance_count\s*=\s*0\b", main_tf):
        errors.append("Cloud Run min_instance_count must stay 0 (scale-to-zero)")
    if not re.search(r'cpu\s*=\s*"1"', main_tf):
        errors.append('Cloud Run CPU limit must stay "1"')
    if not re.search(r'memory\s*=\s*"1Gi"', main_tf):
        errors.append('Cloud Run memory limit must stay "1Gi"')
    if not re.search(r"cpu_idle\s*=\s*true\b", main_tf):
        errors.append("Cloud Run cpu_idle must stay true (request-based billing)")

    forbidden_patterns = (
        (r'resource\s+"google_sql_database_instance"', "Cloud SQL instance forbidden under $10 Cloud Run cap"),
        (r'resource\s+"google_container_cluster"', "GKE cluster forbidden under $10 Cloud Run cap"),
        (r'resource\s+"google_container_node_pool"', "GKE node pool forbidden under $10 Cloud Run cap"),
        (r"\bguest_accelerator\b|\bnvidia\.com/gpu\b", "GPU accelerator forbidden under $10 monthly cost gate"),
    )
    for pattern, reason in forbidden_patterns:
        if re.search(pattern, all_tf):
            errors.append(reason)


def _check_storage_and_budget(main_tf: str, errors: list[str]) -> None:
    if not re.search(r'resource\s+"google_billing_budget"\s+"monthly_cap"', main_tf):
        errors.append("google_billing_budget.monthly_cap resource must remain defined")

    keep_match = re.search(r"keep_count\s*=\s*(\d+)", main_tf)
    if not keep_match or int(keep_match.group(1)) > MAX_AR_KEEP_COUNT:
        found = keep_match.group(1) if keep_match else "<missing>"
        errors.append(f"Artifact Registry keep_count '{found}' exceeds {MAX_AR_KEEP_COUNT}")

    if 'type = "AbortIncompleteMultipartUpload"' not in main_tf:
        errors.append("Cloud Storage bucket must define AbortIncompleteMultipartUpload lifecycle rule")

    lifecycle_blocks = re.findall(
        r"lifecycle_rule\s*\{\s*condition\s*\{([^}]*)\}\s*action\s*\{([^}]*)\}\s*\}",
        main_tf,
        re.DOTALL,
    )
    delete_ages: list[int] = []
    abort_ages: list[int] = []
    for cond_body, action_body in lifecycle_blocks:
        age_match = re.search(r"\bage\s*=\s*(\d+)", cond_body)
        if not age_match:
            continue
        age_days = int(age_match.group(1))
        if 'type = "Delete"' in action_body:
            delete_ages.append(age_days)
        if 'type = "AbortIncompleteMultipartUpload"' in action_body:
            abort_ages.append(age_days)

    if not delete_ages or min(delete_ages) > MAX_GCS_DELETE_AGE_DAYS:
        errors.append(f"Cloud Storage bucket Delete lifecycle age must be <= {MAX_GCS_DELETE_AGE_DAYS} days")
    if not abort_ages or min(abort_ages) > MAX_GCS_MULTIPART_AGE_DAYS:
        errors.append(f"AbortIncompleteMultipartUpload age must be <= {MAX_GCS_MULTIPART_AGE_DAYS} days")


def main(argv: list[str] | None = None) -> int:
    tf_dir = pathlib.Path(argv[0]) if argv else pathlib.Path(__file__).resolve().parent
    errors = check_terraform_dir(tf_dir)
    if errors:
        for err in errors:
            print(f"[COST GATE FAIL] {err}", file=sys.stderr)
        return 1
    print(
        "[COST GATE PASS] Terraform static guardrails verified "
        "(managed Cloud Run min=0/max=1/1vCPU/1Gi/cpu_idle=true, no SQL/GKE/GPU, 14,000 KRW budget, GCS/AR cleanup)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))


# ======== 노트 ========
# 1 정적 비용 가드레일(check_terraform_dir)
#   설명: settlebook/infra/terraform/check_cost_guardrails.py와 동일한 오프라인 무키 차단 패턴을 Cloud Run 아키텍처에 맞게 구현한다.
