variable "project_id" {
  description = "Google Cloud Platform 대상 프로젝트 ID"
  type        = string
}

variable "region" {
  description = "기본 배포 리전 (서울 리전 기본값)"
  type        = string
  default     = "asia-northeast3"
}

variable "zone" {
  description = "Compute Engine 배포 영역"
  type        = string
  default     = "asia-northeast3-a"
}

variable "github_repository" {
  description = "Workload Identity Federation(OIDC) 배포를 허용할 GitHub 저장소 (owner/repo)"
  type        = string
  default     = "coralstay/media-orchestrator"
}

variable "deploy_mode" {
  description = "배포 모드: vm_compose(저비용 단일 VM 전체 스택) 또는 managed(Cloud Run + Cloud SQL + Memorystore)"
  type        = string
  default     = "vm_compose"

  validation {
    condition     = contains(["vm_compose", "managed"], var.deploy_mode)
    error_message = "deploy_mode는 vm_compose 또는 managed 중 하나여야 합니다."
  }
}

variable "vm_machine_type" {
  description = "vm_compose 모드에서 사용할 Compute Engine 머신 타입"
  type        = string
  default     = "e2-medium"
}

variable "container_image" {
  description = "Cloud Run 배포용 불변 Artifact Registry 이미지 경로"
  type        = string
  default     = "asia-northeast3-docker.pkg.dev/placeholder/media-orchestrator/media-orchestrator:latest"
}
