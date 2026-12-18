# Terraform 1.5+ 연속 검증 check 블록(plan · apply · 정기 드리프트 점검 시 자동 평가).

check "managed_scale_to_zero_and_least_privilege" {
  assert {
    condition = var.deploy_mode != "managed" || (
      length(google_cloud_run_v2_service.gateway) == 1
      && length(google_compute_instance.compose_host) == 0
      && google_cloud_run_v2_service.gateway[0].template[0].scaling[0].min_instance_count == 0
      && google_cloud_run_v2_service.gateway[0].template[0].containers[0].resources[0].cpu_idle
    )
    error_message = "managed 모드는 VM 0대, Cloud Run 1대(min_instance_count = 0, cpu_idle = true)를 유지해야 합니다."
  }

  assert {
    condition     = google_service_account.runtime.account_id != google_service_account.deployer.account_id
    error_message = "런타임 서비스 계정과 배포자 서비스 계정은 반드시 분리되어야 합니다."
  }

  assert {
    condition = (
      google_storage_bucket.documents.uniform_bucket_level_access
      && google_storage_bucket.documents.public_access_prevention == "enforced"
    )
    error_message = "문서 저장 버킷은 비공개 강제와 균일 버킷 수준 접근을 유지해야 합니다."
  }
}

check "wif_repository_owner_guard" {
  assert {
    condition = (
      strcontains(google_iam_workload_identity_pool_provider.github.attribute_condition, "assertion.repository_owner")
      && strcontains(google_iam_workload_identity_pool_provider.github.attribute_condition, "refs/heads/main")
    )
    error_message = "GitHub Actions OIDC Workload Identity Federation은 repository_owner와 refs/heads/main 조건을 강제해야 합니다."
  }
}
