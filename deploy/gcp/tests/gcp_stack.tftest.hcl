# ---
# title: gcp_stack_tftest
# description: Google Cloud Platform Terraform 스택 오프라인 목(mock) 단위 테스트 — $10 비용 게이트·Zero Trust·배포 모드 토글 검증
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-18'
# ---
# [왜] 클라우드 자격 증명이나 실제 과금 없이 Terraform 변수 토글(managed/vm_compose, 비용 예산, Zero Trust 인증,
#   드리프트 읽기 권한)과 보안·비용 불변식·잘못된 변수 입력 차단을 CI마다 자동 검증한다.
# [동작] Terraform 1.10+ mock_provider와 override_data로 6가지 시나리오(정상 4종 + expect_failures 음성 2종)의 plan 결과를 단언한다.
# [확인] terraform -chdir=deploy/gcp test (make gcp-validate 및 ci.yml에 통합)로 검증한다.
# [한계] 실제 GCP API 권한·할당량 검증은 live apply 단계에서 수행한다.

mock_provider "google" {}
mock_provider "google" {
  alias = "billing"
}

override_data {
  target = data.google_project.current
  values = {
    number = "150854397645"
  }
}

variables {
  project_id      = "media-orchestrator-test"
  region          = "asia-northeast3"
  container_image = "asia-northeast3-docker.pkg.dev/media-orchestrator-test/media-orchestrator/media-orchestrator:v0.2.0"
}

run "managed_serverless_defaults" {
  command = plan

  assert {
    condition     = length(google_cloud_run_v2_service.gateway) == 1 && length(google_compute_instance.compose_host) == 0
    error_message = "기본 deploy_mode=managed는 Cloud Run 1개만 생성하고 VM은 만들지 않아야 합니다."
  }

  assert {
    condition = (
      google_cloud_run_v2_service.gateway[0].template[0].scaling[0].min_instance_count == 0
      && google_cloud_run_v2_service.gateway[0].template[0].scaling[0].max_instance_count == 1
      && google_cloud_run_v2_service.gateway[0].template[0].containers[0].resources[0].cpu_idle == true
      && google_cloud_run_v2_service.gateway[0].template[0].containers[0].resources[0].limits["cpu"] == "1"
      && google_cloud_run_v2_service.gateway[0].template[0].containers[0].resources[0].limits["memory"] == "1Gi"
    )
    error_message = "비용 게이트 1계층(min=0, max=1, cpu=1, memory=1Gi, cpu_idle=true)이 유지되어야 합니다."
  }

  assert {
    condition = (
      google_storage_bucket.documents.uniform_bucket_level_access == true
      && google_storage_bucket.documents.public_access_prevention == "enforced"
      && length(google_storage_bucket.documents.lifecycle_rule) == 3
    )
    error_message = "문서 버킷은 비공개 강제와 현행·구버전·미완료 멀티파트 3종 생명주기 규칙이 있어야 합니다."
  }

  assert {
    condition     = google_service_account.runtime.account_id != google_service_account.deployer.account_id
    error_message = "최소 권한 원칙에 따라 Cloud Run 런타임 SA와 CI/CD 배포자 SA는 분리되어야 합니다."
  }

  assert {
    condition = (
      length(google_secret_manager_secret.client_api_key) == 1
      && length(google_secret_manager_secret.admin_api_key) == 1
      && length(google_secret_manager_secret_iam_member.runtime_client_key) == 1
      && length(google_secret_manager_secret_iam_member.runtime_admin_key) == 1
    )
    error_message = "기본 enable_zero_trust_auth=true는 client/admin Secret Manager 2종과 최소 권한 IAM을 생성해야 합니다."
  }

  assert {
    condition     = length(google_billing_budget.monthly_cap) == 0
    error_message = "billing_account_id가 비어 있으면 Billing Budget을 생성하지 않아야 합니다."
  }
}

run "billing_budget_cost_gate" {
  command = plan

  variables {
    billing_account_id      = "011993-8376E4-60BCF2"
    monthly_budget_currency = "KRW"
    monthly_budget_units    = "14000"
    tfstate_bucket          = "media-orchestrator-test-tfstate"
  }

  assert {
    condition = (
      length(google_billing_budget.monthly_cap) == 1
      && google_billing_budget.monthly_cap[0].amount[0].specified_amount[0].currency_code == "KRW"
      && google_billing_budget.monthly_cap[0].amount[0].specified_amount[0].units == "14000"
      && length(google_billing_budget.monthly_cap[0].threshold_rules) == 4
      && length(google_billing_account_iam_member.deployer_billing_viewer) == 1
      && google_billing_account_iam_member.deployer_billing_viewer[0].role == "roles/billing.viewer"
      && length(google_storage_bucket_iam_member.deployer_tfstate_reader) == 1
      && google_storage_bucket_iam_member.deployer_tfstate_reader[0].role == "roles/storage.objectViewer"
    )
    error_message = "결제 계정과 상태 버킷 지정 시 14,000 KRW 월간 예산·4단계 경보·드리프트 점검용 읽기 전용 권한이 생성되어야 합니다."
  }
}

run "zero_trust_toggle_off" {
  command = plan

  variables {
    enable_zero_trust_auth = false
  }

  assert {
    condition = (
      length(google_secret_manager_secret.client_api_key) == 0
      && length(google_secret_manager_secret.admin_api_key) == 0
    )
    error_message = "enable_zero_trust_auth=false이면 Secret Manager 리소스를 생성하지 않아야 합니다."
  }
}

run "vm_compose_mode" {
  command = plan

  variables {
    deploy_mode = "vm_compose"
  }

  assert {
    condition = (
      length(google_compute_instance.compose_host) == 1
      && length(google_cloud_run_v2_service.gateway) == 0
      && google_compute_instance.compose_host[0].shielded_instance_config[0].enable_secure_boot == true
      && google_compute_instance.compose_host[0].shielded_instance_config[0].enable_vtpm == true
      && google_compute_instance.compose_host[0].metadata["enable-oslogin"] == "TRUE"
    )
    error_message = "deploy_mode=vm_compose는 Shielded VM과 OS Login이 활성화된 단일 호스트를 생성해야 합니다."
  }
}

run "reject_excessive_cloud_run_max_instances" {
  command = plan

  variables {
    cloud_run_max_instances = 20
  }

  expect_failures = [
    var.cloud_run_max_instances,
  ]
}

run "reject_unknown_deploy_mode" {
  command = plan

  variables {
    deploy_mode = "unknown_mode"
  }

  expect_failures = [
    var.deploy_mode,
  ]
}
