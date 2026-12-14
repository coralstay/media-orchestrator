# ---
# title: platform_settings
# description: 로컬·온프레미스 폐쇄망·구글 클라우드 환경 변수, 제로 트러스트 인증 분리, HTTP/3·gRPC 설정 모델
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 동일한 컨테이너 이미지를 환경 변수만 바꿔 로컬·온프레미스(MinIO)·구글 클라우드(Cloud Storage/Cloud SQL)에
#   배포하고, 외부 클라이언트 인증·관리자 인증·내부 시스템 간(gRPC) 인증 경계를 제로 트러스트 원칙으로 분리한다.
#   참고: 『모던 API 아키텍처 설계 전략』 Ch.5(보안·인증 분리), 12-Factor App.
# [동작] MEDIA_ORCH_ 접두어 환경 변수를 읽어 검증된 불변 PlatformSettings를 반환한다.
# [확인] gateway-fastapi/tests, worker-document/tests 및 gRPC 슬라이스 테스트에서 검증한다.
# [한계] 운영 비밀 키는 환경 변수나 시크릿 매니저로만 주입하며 코드에 기본 비밀을 넣지 않는다.
"""12-Factor 환경 변수 기반 플랫폼·제로 트러스트 인증·HTTP/3·gRPC 통합 설정 모델."""
from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

__all__ = [
    "AuthMode",
    "DispatchMode",
    "PlatformSettings",
    "StorageBackend",
    "get_settings",
]


class StorageBackend(StrEnum):
    """스토리지 어댑터 구현체 선택 열거형."""

    LOCAL = "local"
    MINIO = "minio"
    GCS = "gcs"


class DispatchMode(StrEnum):
    """작업 큐 발행 방식(풀 클러스터용 celery vs 서버리스 Cloud Run용 inline 하위 프로세스)."""

    CELERY = "celery"
    INLINE = "inline"


class AuthMode(StrEnum):
    """게이트웨이 API 인증 강제 모드(개발/검증용 optional vs 운영 제로 트러스트 required)."""

    OPTIONAL = "optional"
    REQUIRED = "required"


class PlatformSettings(BaseSettings):  # ---- 1
    """게이트웨이·워커·내부 gRPC 공용 12-Factor 런타임 설정."""

    model_config = SettingsConfigDict(
        env_prefix="MEDIA_ORCH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    service_name: str = "media-orchestrator"
    environment: str = "development"
    log_level: str = "INFO"

    database_url: str = "sqlite:///./.local_dev_jobs.db"
    dispatch_mode: DispatchMode = DispatchMode.CELERY
    broker_url: str = "amqp://guest:guest@localhost:5672//"
    redis_url: str = "redis://localhost:6379/0"

    storage_backend: StorageBackend = StorageBackend.LOCAL
    local_storage_dir: Path = Path("./.local_storage")
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "media-orchestrator"
    minio_secure: bool = False
    gcs_bucket: str = ""
    gcs_project: str = ""

    # 제로 트러스트 시스템 간 인증 분리(외부 클라이언트 키 · 운영 관리자 키 · 내부 gRPC 서비스 토큰 분리)
    auth_mode: AuthMode = AuthMode.OPTIONAL
    client_api_keys: str = ""
    admin_api_keys: str = ""
    internal_service_token: str = ""
    # 환경별 임시 출시 플래그 및 주체/역할별 영구 기능 권한(Entitlement) 오버라이드
    feature_overrides: str = ""
    principal_entitlements: str = ""
    metrics_require_auth: bool = True
    allow_unsafe_pdf_override: bool = False
    rate_limit_requests_per_minute: int = Field(default=0, ge=0, le=10000)
    worker_metrics_port: int = Field(default=9100, ge=0, le=65535)
    inline_max_concurrency: int = Field(default=2, ge=1, le=32)

    # HTTP/3(QUIC, RFC 9114) Alt-Svc 광고, 정적 웹 UI 디렉터리 및 내부 gRPC 바인딩
    http3_alt_svc: str = ""
    frontend_dist_dir: Path = Path("frontend/dist")
    grpc_listen_addr: str = "127.0.0.1:50051"

    vllm_base_url: str = "http://localhost:8000"
    vllm_api_key: str = ""
    vllm_max_concurrency: int = Field(default=4, ge=1, le=256)

    max_upload_bytes: int = Field(default=100 * 1024 * 1024, ge=1024, le=512 * 1024 * 1024)
    idempotency_ttl_seconds: int = Field(default=86400, ge=60, le=604800)
    worker_subprocess_timeout_seconds: int = Field(default=180, ge=10, le=1800)
    worker_max_retries: int = Field(default=3, ge=0, le=10)
    worker_retry_base_delay_seconds: float = Field(default=2.0, gt=0.0, le=60.0)

    def parsed_client_keys(self) -> tuple[str, ...]:
        """쉼표 구분 외부 클라이언트 API 키 목록을 반환한다."""
        return tuple(k.strip() for k in self.client_api_keys.split(",") if k.strip())

    def parsed_admin_keys(self) -> tuple[str, ...]:
        """쉼표 구분 운영 관리자(재투입·감사 전용) API 키 목록을 반환한다."""
        return tuple(k.strip() for k in self.admin_api_keys.split(",") if k.strip())


@lru_cache(maxsize=1)
def get_settings() -> PlatformSettings:
    """캐시된 플랫폼 설정 인스턴스를 반환한다."""
    return PlatformSettings()


# ======== 노트 ========
# 1 12-Factor 및 제로 트러스트 인증 경계 분리
#   설명: 외부 사용자(client_api_keys), 운영 관리자(admin_api_keys), 내부 서비스 간 gRPC(internal_service_token)의
#   자격 증명을 서로 다른 환경 변수로 분리해 단일 키 탈취 시 권한 상승과 수평 이동을 차단한다.
#   관련: docs/architecture/API_STANDARDS_AND_STRIDE.md
