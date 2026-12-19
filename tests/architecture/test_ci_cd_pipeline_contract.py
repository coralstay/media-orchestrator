# ---
# title: test_ci_cd_pipeline_contract
# description: GitHub Actions CI/CD·보안·비용·주간 리포트 워크플로와 Dependabot 정책의 상향 통일 불변 조건을 검증하는 아키텍처 피트니스 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-19'
# ---
# [왜] 워크플로 파일이 수동 편집이나 의존성 변경 과정에서 러너 드리프트(ubuntu-latest), 액션 구버전 회귀,
#   보안·비용 게이트 누락, 주간 리포트 스케줄 깨짐으로 퇴행하는 것을 L2 아키텍처 테스트 단계에서 즉시 차단한다.
# [동작] .github/workflows/*.yml과 .github/dependabot.yml을 PyYAML로 파싱해 러너·타임아웃·동시성·최소 권한·
#   고정 액션 버전·보안/비용/롤백/주간 스케줄·로컬 스크립트 실존 여부를 단언한다.
# [확인] make test-arch (.venv/bin/pytest -m arch) 및 GitHub Actions ci.yml fast-gates 잡에서 자동 실행한다.
# [한계] 실제 GitHub Actions 원격 런타임 동작은 actionlint 및 workflow_dispatch 라이브 실행으로 병행 검증한다.
"""GitHub Actions CI/CD · 보안 · 비용 · 주간 리포트 파이프라인 계약 테스트."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
DEPENDABOT_PATH = REPO_ROOT / ".github" / "dependabot.yml"

EXPECTED_WORKFLOWS = {
    "ci.yml",
    "deploy.yml",
    "rollout-control.yml",
    "canary-watchdog.yml",
    "security.yml",
    "cost.yml",
    "sonar.yml",
    "weekly-report.yml",
    "weekly-ops-report.yml",
    "weekly-copilot-review.yml",
    "weekly-tech-stack-link-check.yml",
}

_IMMUTABLE_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _load_yaml(path: Path) -> dict[str, Any]:
    parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict), f"{path.name} YAML 루트가 매핑이 아닙니다."
    return parsed


def _iter_all_steps(wf: dict[str, Any]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for job in (wf.get("jobs") or {}).values():
        if isinstance(job, dict):
            steps.extend(step for step in (job.get("steps") or []) if isinstance(step, dict))
    return steps


@pytest.mark.arch
def test_all_expected_workflows_enforce_runner_timeout_concurrency_permissions_and_pinned_actions() -> None:
    actual_files = {p.name for p in WORKFLOWS_DIR.glob("*.yml")}
    assert EXPECTED_WORKFLOWS.issubset(actual_files), f"누락된 워크플로: {EXPECTED_WORKFLOWS - actual_files}"

    seen_action_refs: dict[str, set[str]] = {}
    for name in sorted(EXPECTED_WORKFLOWS):
        wf = _load_yaml(WORKFLOWS_DIR / name)
        assert wf.get("permissions"), f"{name}: 최상위 permissions(최소 권한) 누락"
        assert wf.get("concurrency"), f"{name}: 최상위 concurrency 설정 누락"

        jobs = wf.get("jobs") or {}
        assert jobs, f"{name}: jobs 정의 누락"
        for job_id, job in jobs.items():
            if "uses" in job:
                continue  # reusable workflow caller job
            assert job.get("runs-on") == "ubuntu-24.04", f"{name}:{job_id}는 ubuntu-24.04로 고정해야 합니다."
            timeout = job.get("timeout-minutes")
            assert isinstance(timeout, int) and 1 <= timeout <= 35, f"{name}:{job_id} timeout-minutes 누락/범위 초과"

        for step in _iter_all_steps(wf):
            uses = str(step.get("uses") or "")
            if not uses or uses.startswith("./"):
                continue
            if uses.startswith("astral-sh/setup-uv@"):
                step_with = step.get("with") or {}
                assert step_with.get("version"), f"{name}: astral-sh/setup-uv는 raw.githubusercontent.com 조회 장애를 막기 위해 version을 고정해야 합니다."
            assert "@" in uses, f"{name}: 액션 버전 참조 누락 ({uses})"
            action_name, ref = uses.rsplit("@", 1)
            assert _IMMUTABLE_SHA_RE.match(ref), f"{name}: 모든 외부 액션은 40자리 불변 커밋 SHA로 고정해야 합니다 ({uses})"
            seen_action_refs.setdefault(action_name, set()).add(ref)

    for action_name, refs in sorted(seen_action_refs.items()):
        assert len(refs) == 1, f"워크플로 간 액션 버전 불일치({action_name}): {sorted(refs)}"


@pytest.mark.arch
def test_canary_rollout_and_terraform_traffic_contract() -> None:
    """카나리·롤아웃 3분할 워크플로·매니페스트(S13/S14)·Terraform traffic 보호(S12) 계약을 검증한다."""
    rollout_ctrl_text = (WORKFLOWS_DIR / "rollout-control.yml").read_text(encoding="utf-8")
    rollout_ctrl_wf = _load_yaml(WORKFLOWS_DIR / "rollout-control.yml")
    assert "push" not in (rollout_ctrl_wf.get("on") or rollout_ctrl_wf.get(True) or {})
    assert rollout_ctrl_wf["jobs"]["rollout-advance-promote"].get("environment") == "production"
    assert rollout_ctrl_wf["jobs"]["rollout-emergency-rollback"].get("environment") == "production-rollback"
    deploy_wf = _load_yaml(WORKFLOWS_DIR / "deploy.yml")
    assert "production" in str(deploy_wf["jobs"]["deploy-gcp"].get("environment") or "")
    for required in (
        "coralstay/canary-rollout-lab",
        "2d801cc4d86bc4e79bd6151cab74896bca72e79c",
        "set -euo pipefail",
        "deploy/rollout.json",
        "advance",
        "promote",
        "rollback",
        "rollout-media-orchestrator",
    ):
        assert required in rollout_ctrl_text, f"rollout-control.yml 필수 제어 항목 누락: {required}"
    assert rollout_ctrl_text.count("set -euo pipefail") >= 3, "rollout-control.yml 모든 제어 잡에 pipefail이 필요합니다."

    watchdog_text = (WORKFLOWS_DIR / "canary-watchdog.yml").read_text(encoding="utf-8")
    for required in (
        "*/30 * * * *",
        "coralstay/canary-rollout-lab",
        "2d801cc4d86bc4e79bd6151cab74896bca72e79c",
        "set -euo pipefail",
        "deploy/rollout.json",
        "observe",
    ):
        assert required in watchdog_text, f"canary-watchdog.yml 필수 감시 항목 누락: {required}"

    tf_text = (REPO_ROOT / "deploy" / "gcp" / "main.tf").read_text(encoding="utf-8")
    ignore_blocks = re.findall(r"ignore_changes\s*=\s*\[(.*?)\n\s*\]", tf_text, re.DOTALL)
    assert len(ignore_blocks) == 1, "Cloud Run gateway는 ignore_changes 블록을 선언해야 합니다."
    for attr in (
        "template[0].containers[0].image",
        "scaling",
        "traffic",
        "client",
        "client_version",
        "template[0].revision",
    ):
        assert attr in ignore_blocks[0], f"deploy/gcp/main.tf ignore_changes 필수 항목 누락: {attr}"
    assert "roles/monitoring.viewer" in tf_text
    assert "roles/iam.workloadIdentityPoolViewer" in tf_text

    drift_text = (WORKFLOWS_DIR / "drift-check.yml").read_text(encoding="utf-8")
    for required in ("-detailed-exitcode", "-lock=false", "scripts/check_deploy_status.py"):
        assert required in drift_text, f"drift-check.yml 필수 검증 항목 누락: {required}"
    assert "terraform apply" not in drift_text, "drift-check.yml은 읽기 전용(알림 전용)이어야 합니다."

    rollout_manifest = yaml.safe_load((REPO_ROOT / "deploy" / "rollout.json").read_text(encoding="utf-8"))
    assert rollout_manifest["require_immutable_digest"] is True
    assert rollout_manifest["default_steps"] == [1, 5, 25, 50]
    for tier in rollout_manifest["tiers"]:
        for probe in tier["probes"]:
            assert probe["method"] in {"GET", "HEAD"}, f"쓰기 합성 프로브 금지(S13): {probe}"


@pytest.mark.arch
def test_cost_deploy_security_and_weekly_report_invariants() -> None:
    cost_text = (WORKFLOWS_DIR / "cost.yml").read_text(encoding="utf-8")
    cost_wf = _load_yaml(WORKFLOWS_DIR / "cost.yml")
    cost_on = cost_wf.get("on") or cost_wf.get(True) or {}
    assert {"workflow_dispatch", "pull_request", "push"}.issubset(set(cost_on.keys()))
    cost_pr = cost_on.get("pull_request")
    assert not (isinstance(cost_pr, dict) and cost_pr.get("paths")), (
        "cost.yml pull_request 트리거에는 paths 필터를 두지 않아야 main 필수 상태 검사로 강제할 수 있습니다."
    )
    for required in (
        "deploy/gcp/check_cost_guardrails.py",
        "INFRACOST_CLI_AUTHENTICATION_TOKEN",
        "INFRACOST_API_KEY",
        "sha256sum -c -",
        "scripts/cost_guard.py",
        "--max-monthly-usd 10.0",
        "$GITHUB_STEP_SUMMARY",
        "<!-- media-orchestrator-infracost-gate -->",
    ):
        assert required in cost_text, f"cost.yml 필수 가드 누락: {required}"

    deploy_text = (WORKFLOWS_DIR / "deploy.yml").read_text(encoding="utf-8")
    deploy_wf = _load_yaml(WORKFLOWS_DIR / "deploy.yml")
    deploy_on = deploy_wf.get("on") or deploy_wf.get(True) or {}
    assert "push" not in deploy_on, "deploy.yml은 무인 자동 배포를 금지하고 사람 수동 실행(workflow_dispatch) 전용이어야 합니다."
    assert "workflow_dispatch" in deploy_on, "deploy.yml은 workflow_dispatch 입력을 선언해야 합니다."
    assert deploy_wf["jobs"]["ci"]["uses"] == "./.github/workflows/ci.yml"
    deploy_needs = deploy_wf["jobs"]["deploy-gcp"]["needs"]
    assert "ci" in (deploy_needs if isinstance(deploy_needs, list) else [deploy_needs])
    for required in (
        "deploy_env:",
        "canary_steps:",
        "refs/heads/main",
        'exit-code: "1"',
        "format: cyclonedx",
        "actions/attest-build-provenance@",
        "--no-traffic",
        "DEPLOY_IMAGE_DIGEST",
        "coralstay/canary-rollout-lab",
        "deploy/rollout.json",
        "deploy/onprem/acceptance_check.py",
        "if: (failure() || cancelled())",
    ):
        assert required in deploy_text, f"deploy.yml 필수 배포·보안·카나리·롤백 가드 누락: {required}"

    dockerfile_text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "ghcr.io/astral-sh/uv:0.12.9" in dockerfile_text, "Dockerfile의 uv 버전은 CI 워크플로(0.12.9)와 일치해야 합니다."

    sec_text = (WORKFLOWS_DIR / "security.yml").read_text(encoding="utf-8")
    for required in (
        "schedule:",
        "scan-type: config",
        "npm audit --audit-level=high",
        "github/codeql-action/upload-sarif@",
        "format: cyclonedx",
    ):
        assert required in sec_text, f"security.yml 필수 보안 게이트 누락: {required}"

    ci_text = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
    ci_wf = _load_yaml(WORKFLOWS_DIR / "ci.yml")
    ci_on = ci_wf.get("on") or ci_wf.get(True) or {}
    ci_push_ignored = ((ci_on.get("push") or {}).get("branches-ignore") or [])
    assert "main" not in ci_push_ignored, "수동 배포 전환 후에도 main 푸시 시 ci.yml 검증은 계속 실행되어야 합니다."
    for required in (
        "chore/weekly-*",
        "_staging/**",
        "uvx mypy==",
        "actionlint",
        "scripts/generate_verification_reports.py --check",
        "scripts/generate_ops_report.py --check",
        "scripts/weekly_copilot_review.py --check",
    ):
        assert required in ci_text, f"ci.yml 필수 게이트 누락: {required}"

    weekly_text = (WORKFLOWS_DIR / "weekly-report.yml").read_text(encoding="utf-8")
    weekly_wf = _load_yaml(WORKFLOWS_DIR / "weekly-report.yml")
    weekly_on = weekly_wf.get("on") or weekly_wf.get(True) or {}
    crons = [item.get("cron") for item in (weekly_on.get("schedule") or [])]
    assert "0 0 * * 1" in crons, "weekly-report.yml은 매주 월요일 09:00 KST(0 0 * * 1 UTC)에 실행되어야 합니다."
    assert weekly_wf.get("permissions") == {"contents": "read"}, "weekly-report.yml 최상위 권한은 contents: read여야 합니다."
    for required in (
        "dry_run",
        "fetch-depth: 0",
        "sha256sum -c -",
        "--preserve-missing",
        "--check",
        "weekly-verification-reports",
        "actions/create-github-app-token@",
        "PR_APP_CLIENT_ID",
        "PR_APP_PRIVATE_KEY",
        "scripts/create_verified_pr_commit.py",
        "WEEKLY_PR_BOT_TOKEN",
        "gh pr edit",
    ):
        assert required in weekly_text, f"weekly-report.yml 필수 단계 누락: {required}"

    ops_text = (WORKFLOWS_DIR / "weekly-ops-report.yml").read_text(encoding="utf-8")
    ops_wf = _load_yaml(WORKFLOWS_DIR / "weekly-ops-report.yml")
    ops_on = ops_wf.get("on") or ops_wf.get(True) or {}
    ops_crons = [item.get("cron") for item in (ops_on.get("schedule") or [])]
    assert "15 0 * * 1" in ops_crons, "weekly-ops-report.yml은 매주 월요일 09:15 KST(15 0 * * 1 UTC)에 실행되어야 합니다."
    assert ops_wf.get("permissions") == {"contents": "read"}, "weekly-ops-report.yml 최상위 권한은 contents: read여야 합니다."
    for required in (
        "dry_run",
        "fetch-depth: 0",
        "scripts/generate_ops_report.py",
        "--preserve-missing",
        "--check",
        "weekly-ops-reports",
        "actions/create-github-app-token@",
        "PR_APP_CLIENT_ID",
        "PR_APP_PRIVATE_KEY",
        "scripts/create_verified_pr_commit.py",
        "WEEKLY_PR_BOT_TOKEN",
    ):
        assert required in ops_text, f"weekly-ops-report.yml 필수 단계 누락: {required}"

    review_text = (WORKFLOWS_DIR / "weekly-copilot-review.yml").read_text(encoding="utf-8")
    review_wf = _load_yaml(WORKFLOWS_DIR / "weekly-copilot-review.yml")
    review_on = review_wf.get("on") or review_wf.get(True) or {}
    review_crons = [item.get("cron") for item in (review_on.get("schedule") or [])]
    assert "30 0 * * 1" in review_crons, "weekly-copilot-review.yml은 매주 월요일 09:30 KST(30 0 * * 1 UTC)에 실행되어야 합니다."
    assert review_wf.get("permissions") == {"contents": "read"}, "weekly-copilot-review.yml 최상위 권한은 contents: read여야 합니다."
    review_jobs = review_wf.get("jobs") or {}
    assert {"review", "open-pr"}.issubset(set(review_jobs.keys())), "weekly-copilot-review.yml은 review와 open-pr 2단계 권한 분리 잡을 유지해야 합니다."
    assert review_jobs["review"].get("permissions") == {"contents": "read"}, "review 잡은 읽기 전용(contents: read)이어야 합니다."
    assert review_jobs["open-pr"].get("needs") == "review", "open-pr 잡은 review 잡에 의존해야 합니다."
    assert "PR_APP_PRIVATE_KEY" not in yaml.safe_dump(review_jobs["review"]), "review 잡에는 PR_APP_PRIVATE_KEY가 노출되면 안 됩니다."
    assert "COPILOT_GITHUB_TOKEN" not in yaml.safe_dump(review_jobs["open-pr"]), "open-pr 잡에는 COPILOT_GITHUB_TOKEN이 노출되면 안 됩니다."
    for required in (
        "dry_run",
        "COPILOT_GITHUB_TOKEN",
        "@github/copilot@1.0.125",
        "actions/download-artifact@",
        "actions/create-github-app-token@",
        "PR_APP_CLIENT_ID",
        "PR_APP_PRIVATE_KEY",
        "scripts/weekly_copilot_review.py",
        "scripts/create_verified_pr_commit.py",
        "--check",
        ":(exclude)docs/reviews/**",
        "weekly-copilot-reviews",
        "WEEKLY_PR_BOT_TOKEN",
    ):
        assert required in review_text, f"weekly-copilot-review.yml 필수 단계 누락: {required}"


@pytest.mark.arch
def test_workflow_referenced_scripts_exist_and_dependabot_covers_five_ecosystems() -> None:
    script_ref_pattern = re.compile(r"\b((?:scripts|deploy)/[A-Za-z0-9_./-]+\.py)\b")
    referenced: set[str] = set()
    for wf_file in WORKFLOWS_DIR.glob("*.yml"):
        referenced.update(script_ref_pattern.findall(wf_file.read_text(encoding="utf-8")))
    assert referenced, "워크플로에서 참조하는 파이썬 스크립트가 1개 이상이어야 합니다."
    for rel_path in sorted(referenced):
        assert (REPO_ROOT / rel_path).is_file(), f"워크플로가 존재하지 않는 스크립트를 참조합니다: {rel_path}"

    dep = _load_yaml(DEPENDABOT_PATH)
    ecosystems = {u.get("package-ecosystem") for u in (dep.get("updates") or [])}
    assert ecosystems == {"uv", "docker", "terraform", "github-actions", "npm"}
    for entry in dep["updates"]:
        sched = entry.get("schedule") or {}
        assert sched.get("interval") == "weekly"
        assert sched.get("day") == "monday"
        assert sched.get("timezone") == "Asia/Seoul"

    # L7 k6 부하 벤치마크 스크립트 실존 및 핵심 임계값 계약 확인
    k6_script = REPO_ROOT / "benchmarks" / "k6" / "document_load_test.js"
    assert k6_script.is_file(), "L7 k6 부하 테스트 스크립트가 누락되었습니다."
    k6_text = k6_script.read_text(encoding="utf-8")
    assert "thresholds" in k6_text and "/v1/documents" in k6_text


@pytest.mark.arch
def test_deployment_strategy_document_and_readme_link() -> None:
    strategy_doc = REPO_ROOT / "docs" / "DEPLOYMENT_STRATEGY.md"
    assert strategy_doc.is_file(), "docs/DEPLOYMENT_STRATEGY.md가 누락되었습니다."
    readme_text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/DEPLOYMENT_STRATEGY.md" in readme_text, (
        "README.md에 docs/DEPLOYMENT_STRATEGY.md 링크가 명시되어야 합니다."
    )
    strategy_text = strategy_doc.read_text(encoding="utf-8")
    for required_link in (
        "https://docs.cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration",
        "https://docs.cloud.google.com/run/docs/configuring/session-affinity",
        "https://docs.flagger.app/usage/deployment-strategies#a-b-testing",
        "https://argo-rollouts.readthedocs.io/en/stable/features/experiment/",
        "https://sre.google/workbook/canarying-releases/",
        "https://github.com/spinnaker/kayenta",
        "https://martinfowler.com/bliki/CanaryRelease.html",
        "https://experimentguide.com/",
    ):
        assert required_link in strategy_text, f"DEPLOYMENT_STRATEGY.md 필수 1차 검증 링크 누락: {required_link}"
