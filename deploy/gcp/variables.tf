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
  description = "배포 모드: vm_compose(저비용 단일 VM 전체 스택) 또는 managed(Cloud Run 서버리스 스케일-투-제로 + GCS)"
  type        = string
  default     = "managed"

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

variable "cloud_run_max_instances" {
  description = "비용 게이트: Cloud Run 최대 동시 인스턴스 수 상한(기본 1 — min=0 스케일-투-제로 + 폭주 과금 방지)"
  type        = number
  default     = 1

  validation {
    condition     = var.cloud_run_max_instances >= 1 && var.cloud_run_max_instances <= 10
    error_message = "cloud_run_max_instances는 비용 보호를 위해 1~10 사이여야 합니다."
  }
}

variable "allow_unauthenticated_cloud_run" {
  description = "Cloud Run HTTPS 엔드포인트 공개 접근 허용 여부(검수·데모용, API 키는 앱 레벨 제로 트러스트 설정 가능)"
  type        = bool
  default     = true
}

variable "billing_account_id" {
  description = "월간 비용 게이트(Cloud Billing Budget)를 연결할 결제 계정 ID(비워두면 예산 생성 생략)"
  type        = string
  default     = ""
}

variable "monthly_budget_currency" {
  description = "결제 계정 통화 코드(예: KRW, USD)"
  type        = string
  default     = "KRW"
}

variable "monthly_budget_units" {
  description = "월간 예산 상한 금액(기본 14000원 ≈ $10 USD — 50%/80%/100% 실지출 및 100% 예측 경보)"
  type        = string
  default     = "14000"
}

variable "enable_zero_trust_auth" {
  description = "Cloud Run 게이트웨이에 Secret Manager 기반 Zero Trust API 키 인증(MEDIA_ORCH_AUTH_MODE=required) 강제 여부"
  type        = bool
  default     = true
}

variable "rate_limit_requests_per_minute" {
  description = "클라이언트 키/IP당 분당 요청 속도 제한 상한(0이면 비활성, 운영 기본 60)"
  type        = number
  default     = 60

  validation {
    condition     = var.rate_limit_requests_per_minute >= 0 && var.rate_limit_requests_per_minute <= 10000
    error_message = "rate_limit_requests_per_minute는 0~10000 사이여야 합니다."
  }
}

variable "tfstate_bucket" {
  description = "원격 Terraform 상태 파일이 저장된 Google Cloud Storage 버킷명(지정 시 배포자 서비스 계정에 드리프트 점검용 읽기 전용 권한 부여)"
  type        = string
  default     = ""
}
