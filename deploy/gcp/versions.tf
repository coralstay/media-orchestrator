terraform {
  required_version = ">= 1.10.0"

  # 원격 상태 저장소(Google Cloud Storage): 초기화 시 -backend-config="bucket=..."로 주입한다.
  backend "gcs" {}

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.20"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

provider "google" {
  alias                 = "billing"
  project               = var.project_id
  region                = var.region
  billing_project       = var.project_id
  user_project_override = true
}
