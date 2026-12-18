locals {
  service_prefix = "media-orchestrator"
  common_labels = {
    app         = "media-orchestrator"
    service     = "media-orchestrator"
    environment = "prod"
    domain      = "document"
    managed_by  = "terraform"
  }
}

data "google_project" "current" {
  project_id = var.project_id
}

resource "google_artifact_registry_repository" "app" {
  # checkov:skip=CKV_GCP_84:Google-managed encryption kept to stay within $10 monthly budget guardrail (Cloud KMS adds fixed monthly cost)
  location      = var.region
  repository_id = local.service_prefix
  description   = "media-orchestrator 불변 컨테이너 이미지 저장소"
  format        = "DOCKER"
  labels        = local.common_labels

  cleanup_policies {
    id     = "keep-recent-images"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }
}

resource "google_storage_bucket" "documents" {
  # checkov:skip=CKV_GCP_62:Cloud Audit Logs used instead of duplicate GCS access-log bucket under $10 monthly budget guardrail
  name                        = "${var.project_id}-${local.service_prefix}-docs"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false
  labels                      = local.common_labels

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      age = 90
    }
    action {
      type = "Delete"
    }
  }

  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 30
      num_newer_versions         = 3
    }
    action {
      type = "Delete"
    }
  }

  lifecycle_rule {
    condition {
      age = 7
    }
    action {
      type = "AbortIncompleteMultipartUpload"
    }
  }

  lifecycle {
    postcondition {
      condition     = self.uniform_bucket_level_access && self.public_access_prevention == "enforced"
      error_message = "문서 저장 버킷은 균일 버킷 수준 접근과 공개 접근 차단이 강제되어야 합니다."
    }
  }
}

resource "google_service_account" "runtime" {
  account_id   = "${local.service_prefix}-run"
  display_name = "media-orchestrator least-privilege runtime service account"
}

resource "google_service_account" "deployer" {
  account_id   = "${local.service_prefix}-deploy"
  display_name = "media-orchestrator GitHub Actions OIDC deployer service account"
}

resource "google_storage_bucket_iam_member" "runtime_storage" {
  bucket = google_storage_bucket.documents.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_artifact_registry_repository_iam_member" "deployer_ar_writer" {
  location   = google_artifact_registry_repository.app.location
  repository = google_artifact_registry_repository.app.repository_id
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_project_iam_member" "deployer_run_admin" {
  project = var.project_id
  role    = "roles/run.admin"
  member  = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_project_iam_member" "deployer_monitoring_viewer" {
  project = var.project_id
  role    = "roles/monitoring.viewer"
  member  = "serviceAccount:${google_service_account.deployer.email}"
}

# 정기 드리프트 감지(terraform plan -detailed-exitcode -lock=false) 및 고아 과금 자원 점검(scripts/check_deploy_status.py)용
# 최소 읽기 전용 권한(원시 roles/viewer 배제)
resource "google_project_iam_member" "deployer_drift_readonly_roles" {
  for_each = toset([
    "roles/iam.securityReviewer",
    "roles/iam.workloadIdentityPoolViewer",
    "roles/secretmanager.viewer",
    "roles/compute.viewer",
    "roles/cloudsql.viewer",
    "roles/container.clusterViewer",
    "roles/cloudscheduler.viewer",
    "roles/vpcaccess.viewer",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_storage_bucket_iam_member" "deployer_documents_metadata" {
  bucket = google_storage_bucket.documents.name
  role   = "roles/storage.legacyBucketReader"
  member = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_storage_bucket_iam_member" "deployer_tfstate_reader" {
  count  = var.tfstate_bucket != "" ? 1 : 0
  bucket = var.tfstate_bucket
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_billing_account_iam_member" "deployer_billing_viewer" {
  provider           = google.billing
  count              = var.billing_account_id != "" ? 1 : 0
  billing_account_id = var.billing_account_id
  role               = "roles/billing.viewer"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_service_account_iam_member" "deployer_act_as_runtime" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deployer.email}"
}

# Zero Trust API 키 보관용 Secret Manager 컨테이너(평문 값은 Terraform 상태에 저장하지 않고 버전만 외부 주입)
resource "google_secret_manager_secret" "client_api_key" {
  count     = var.enable_zero_trust_auth ? 1 : 0
  secret_id = "${local.service_prefix}-client-api-key"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "admin_api_key" {
  count     = var.enable_zero_trust_auth ? 1 : 0
  secret_id = "${local.service_prefix}-admin-api-key"
  labels    = local.common_labels

  replication {
    auto {}
  }
}

resource "google_secret_manager_secret_iam_member" "runtime_client_key" {
  count     = var.enable_zero_trust_auth ? 1 : 0
  secret_id = google_secret_manager_secret.client_api_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_secret_manager_secret_iam_member" "runtime_admin_key" {
  count     = var.enable_zero_trust_auth ? 1 : 0
  secret_id = google_secret_manager_secret.admin_api_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_secret_manager_secret_iam_member" "deployer_client_key" {
  count     = var.enable_zero_trust_auth ? 1 : 0
  secret_id = google_secret_manager_secret.client_api_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_secret_manager_secret_iam_member" "deployer_admin_key" {
  count     = var.enable_zero_trust_auth ? 1 : 0
  secret_id = google_secret_manager_secret.admin_api_key[0].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.deployer.email}"
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "${local.service_prefix}-gh-pool"
  display_name              = "GitHub Actions OIDC Pool"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  # checkov:skip=CKV_GCP_125:attribute_condition enforces repository_owner, exact repository, and refs/heads/main via Terraform variable interpolation
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub Actions OIDC Provider"

  attribute_mapping = {
    "google.subject"             = "assertion.sub"
    "attribute.repository_owner" = "assertion.repository_owner"
    "attribute.repository"       = "assertion.repository"
    "attribute.ref"              = "assertion.ref"
  }

  attribute_condition = "assertion.repository_owner == '${split("/", var.github_repository)[0]}' && assertion.repository == '${var.github_repository}' && assertion.ref == 'refs/heads/main'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_deploy_wif" {
  service_account_id = google_service_account.deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

# 비용 게이트 2계층: Google Cloud Billing Budget (50% / 80% / 100% 실지출 + 100% 예측 경보)
resource "google_billing_budget" "monthly_cap" {
  provider        = google.billing
  count           = var.billing_account_id != "" ? 1 : 0
  billing_account = var.billing_account_id
  display_name    = "${var.project_id} 월간 비용 게이트"

  budget_filter {
    projects = ["projects/${data.google_project.current.number}"]
  }

  amount {
    specified_amount {
      currency_code = var.monthly_budget_currency
      units         = var.monthly_budget_units
    }
  }

  threshold_rules {
    threshold_percent = 0.5
    spend_basis       = "CURRENT_SPEND"
  }
  threshold_rules {
    threshold_percent = 0.8
    spend_basis       = "CURRENT_SPEND"
  }
  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "CURRENT_SPEND"
  }
  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "FORECASTED_SPEND"
  }
}

# 배포 A안(저비용 VM): 단일 Compute Engine VM에서 docker-compose 전체 스택 실행
resource "google_compute_instance" "compose_host" {
  count        = var.deploy_mode == "vm_compose" ? 1 : 0
  name         = "${local.service_prefix}-host"
  machine_type = var.vm_machine_type
  zone         = var.zone
  labels       = local.common_labels
  tags         = ["media-orchestrator-http"]

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 30
      type  = "pd-balanced"
    }
  }

  shielded_instance_config {
    enable_secure_boot          = true
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  network_interface {
    network = "default"
    access_config {}
  }

  service_account {
    email  = google_service_account.runtime.email
    scopes = ["cloud-platform"]
  }

  metadata = {
    block-project-ssh-keys = "true"
    enable-oslogin         = "TRUE"
  }
}

# 배포 B안(완전 관리형 서버리스): Cloud Run 스케일-투-제로(min=0) + 비용 게이트 상한(max=1, cpu_idle=true)
resource "google_cloud_run_v2_service" "gateway" {
  count               = var.deploy_mode == "managed" ? 1 : 0
  name                = "${local.service_prefix}-gateway"
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = false
  labels              = local.common_labels

  template {
    service_account = google_service_account.runtime.email
    timeout         = "120s"
    scaling {
      min_instance_count = 0
      max_instance_count = var.cloud_run_max_instances
    }
    containers {
      image = var.container_image
      ports {
        container_port = 8000
      }
      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }
      env {
        name  = "MEDIA_ORCH_ENVIRONMENT"
        value = "production"
      }
      env {
        name  = "MEDIA_ORCH_STORAGE_BACKEND"
        value = "gcs"
      }
      env {
        name  = "MEDIA_ORCH_GCS_BUCKET"
        value = google_storage_bucket.documents.name
      }
      env {
        name  = "MEDIA_ORCH_GCS_PROJECT"
        value = var.project_id
      }
      env {
        name  = "MEDIA_ORCH_DISPATCH_MODE"
        value = "inline"
      }
      env {
        name  = "MEDIA_ORCH_DATABASE_URL"
        value = "sqlite:////tmp/media_orch.db"
      }
      env {
        name  = "MEDIA_ORCH_HTTP3_ALT_SVC"
        value = "h3=\":443\"; ma=86400"
      }
      env {
        name  = "MEDIA_ORCH_AUTH_MODE"
        value = var.enable_zero_trust_auth ? "required" : "optional"
      }
      env {
        name  = "MEDIA_ORCH_RATE_LIMIT_REQUESTS_PER_MINUTE"
        value = tostring(var.rate_limit_requests_per_minute)
      }
      env {
        name  = "MEDIA_ORCH_MAX_UPLOAD_BYTES"
        value = "31457280"
      }
      dynamic "env" {
        for_each = var.enable_zero_trust_auth ? [1] : []
        content {
          name = "MEDIA_ORCH_CLIENT_API_KEYS"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.client_api_key[0].secret_id
              version = "latest"
            }
          }
        }
      }
      dynamic "env" {
        for_each = var.enable_zero_trust_auth ? [1] : []
        content {
          name = "MEDIA_ORCH_ADMIN_API_KEYS"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.admin_api_key[0].secret_id
              version = "latest"
            }
          }
        }
      }
      startup_probe {
        http_get {
          path = "/readyz"
        }
        initial_delay_seconds = 3
        period_seconds        = 5
        failure_threshold     = 6
      }
      liveness_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }

  # GitHub Actions CI/CD 카나리·롤아웃 트래픽 분할(S12), 불변 이미지 다이제스트, scaling 및 gcloud 배포 메타가 terraform apply 시 덮어쓰이지 않도록 보호한다.
  lifecycle {
    ignore_changes = [
      client,
      client_version,
      template[0].revision,
      template[0].containers[0].image,
      scaling,
      traffic,
    ]

    precondition {
      condition     = var.cloud_run_max_instances >= 1 && var.cloud_run_max_instances <= 10
      error_message = "비용 보호를 위해 cloud_run_max_instances는 1~10 범위여야 합니다."
    }

    postcondition {
      condition     = startswith(self.uri, "https://")
      error_message = "Cloud Run 게이트웨이 서비스는 HTTPS 주소를 노출해야 합니다."
    }
  }

  depends_on = [
    google_secret_manager_secret_iam_member.runtime_client_key,
    google_secret_manager_secret_iam_member.runtime_admin_key,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  count    = var.deploy_mode == "managed" && var.allow_unauthenticated_cloud_run ? 1 : 0
  project  = google_cloud_run_v2_service.gateway[0].project
  location = google_cloud_run_v2_service.gateway[0].location
  name     = google_cloud_run_v2_service.gateway[0].name
  role     = "roles/run.invoker"
  member   = "allUsers"
}
