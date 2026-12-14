output "artifact_registry_repository" {
  description = "Artifact Registry Docker 저장소 경로"
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.app.repository_id}"
}

output "documents_bucket_name" {
  description = "도큐먼트 원본·포터블 마크다운·실패 재현 번들 Cloud Storage 버킷 이름"
  value       = google_storage_bucket.documents.name
}

output "workload_identity_provider" {
  description = "GitHub Actions deploy.yml에 설정할 Workload Identity Provider 경로"
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "runtime_service_account_email" {
  description = "Cloud Run 런타임 최소 권한 서비스 계정 이메일"
  value       = google_service_account.runtime.email
}

output "deployer_service_account_email" {
  description = "GitHub Actions OIDC 배포 전용 서비스 계정 이메일(GCP_DEPLOY_SERVICE_ACCOUNT)"
  value       = google_service_account.deployer.email
}

output "cloud_run_service_url" {
  description = "배포 B안(managed) Cloud Run 게이트웨이 HTTPS 엔드포인트 URL"
  value       = length(google_cloud_run_v2_service.gateway) > 0 ? google_cloud_run_v2_service.gateway[0].uri : null
}

output "monthly_budget_name" {
  description = "연결된 Google Cloud Billing Budget 리소스 이름"
  value       = length(google_billing_budget.monthly_cap) > 0 ? google_billing_budget.monthly_cap[0].name : null
}

output "client_api_key_secret_id" {
  description = "외부 클라이언트 API 키 Secret Manager 리소스 ID(값 자체는 노출하지 않음)"
  value       = length(google_secret_manager_secret.client_api_key) > 0 ? google_secret_manager_secret.client_api_key[0].secret_id : null
}

output "admin_api_key_secret_id" {
  description = "운영 관리자 API 키 Secret Manager 리소스 ID(값 자체는 노출하지 않음)"
  value       = length(google_secret_manager_secret.admin_api_key) > 0 ? google_secret_manager_secret.admin_api_key[0].secret_id : null
}
