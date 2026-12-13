locals {
  service_prefix = "media-orchestrator"
  common_labels = {
    app        = "media-orchestrator"
    domain     = "document"
    managed_by = "terraform"
  }
}

resource "google_artifact_registry_repository" "app" {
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
}

resource "google_service_account" "runtime" {
  account_id   = "${local.service_prefix}-run"
  display_name = "media-orchestrator runtime service account"
}

resource "google_storage_bucket_iam_member" "runtime_storage" {
  bucket = google_storage_bucket.documents.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "${local.service_prefix}-gh-pool"
  display_name              = "GitHub Actions OIDC Pool"
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub Actions OIDC Provider"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }

  attribute_condition = "assertion.repository == '${var.github_repository}' && assertion.ref == 'refs/heads/main'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_deploy_wif" {
  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

# 배포 A안(저비용): 단일 Compute Engine VM에서 docker-compose 전체 스택 실행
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

# 배포 B안(완전 관리형): Cloud Run 게이트웨이
resource "google_cloud_run_v2_service" "gateway" {
  count    = var.deploy_mode == "managed" ? 1 : 0
  name     = "${local.service_prefix}-gateway"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  labels   = local.common_labels

  template {
    service_account = google_service_account.runtime.email
    scaling {
      min_instance_count = 0
      max_instance_count = 4
    }
    containers {
      image = var.container_image
      ports {
        container_port = 8000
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
      liveness_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }
}
