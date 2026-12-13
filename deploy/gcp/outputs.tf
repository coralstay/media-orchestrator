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
  description = "런타임·배포 공용 서비스 계정 이메일"
  value       = google_service_account.runtime.email
}
