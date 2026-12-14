---
title: deployment-and-onprem-guide
description: 고객사 온프레미스·폐쇄망 패키지 배포, GPU(CUDA·MIG·MPS·vLLM) 자원 분할, Google Cloud Platform Terraform·OIDC 배포 절차서
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 온프레미스 · 폐쇄망 · GPU · Google Cloud Platform 배포 가이드

이 문서는 (1) 외부 인터넷이 차단된 고객사 온프레미스·폐쇄망 설치 절차, (2) NVIDIA GPU 서버의 `CUDA`·`MIG`·`MPS`·`vLLM` 자원 분할 설정, (3) `Google Cloud Platform` `Terraform` 및 `OpenID Connect (OIDC)` 무키 배포 절차를 순서대로 정리합니다.

---

## 1. 고객사 온프레미스 · 폐쇄망 설치 절차 (`deploy/onprem/`)

모든 온프레미스 도구는 별도 외부 패키지 설치 없이 고객사 서버의 **시스템 Python 3.9+ 표준 라이브러리**만으로 실행됩니다.

### 1단계: 인터넷 연결 환경에서 오프라인 이미지 번들 생성

```bash
# 고객사 서버 CPU 아키텍처에 맞게 빌드 (예: linux/amd64)
docker build --platform linux/amd64 -t media-orchestrator:local .

# 전체 컨테이너 이미지(앱 + PostgreSQL + RabbitMQ + Redis + MinIO + Prometheus + Alertmanager) tar + SHA-256 생성
python3 deploy/onprem/bundle_airgap.py export --out ./dist/airgap-bundle
```

생성 산출물:
- `dist/airgap-bundle/media-orchestrator-images.tar`
- `dist/airgap-bundle/bundle-manifest.json` (`SHA-256` 무결성 체크섬 포함)

### 2단계: 고객사 폐쇄망 서버 사전 점검 (`preflight_check.py`)

현장 반입 직후 컨테이너를 띄우기 전에 Docker 런타임, 디스크 여유 용량, 필수 포트(`8000`, `5432`, `5672`, `6379`, `9000`, `9090`) 충돌 여부를 자동 점검합니다.

```bash
python3 deploy/onprem/preflight_check.py --min-disk-gb 20 --json
```

### 3단계: 체크섬 검증 후 오프라인 이미지 적재 및 스택 기동

```bash
python3 deploy/onprem/bundle_airgap.py import --bundle-dir ./airgap-bundle
docker compose up -d
```

- 기동 시 `migrate` 원샷 서비스가 `alembic -c platform/alembic.ini upgrade head`를 자동 실행한 뒤 `gateway`와 `worker`가 시작됩니다.
- 모든 비밀 값(`POSTGRES_PASSWORD`, `RABBITMQ_PASS`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY` 등)은 현장 전용 `.env` 파일로 주입하며 기본 비밀번호를 운영 환경에 그대로 두지 않습니다.

### 4단계: 현장 설치 자동 검수 (`acceptance_check.py`)

설치가 끝나면 단일 명령으로 (1) `/healthz` · `/readyz`, (2) 정상 PDF 제출 → `succeeded` → `document.pmd.md` (`pmd.v1`) 다운로드, (3) `/metrics` Prometheus 지표 노출, (4) 악성 `JavaScript` 포함 PDF 제출 → `rejected` + 실패 재현 번들 자동 생성을 일괄 검수합니다.

```bash
python3 deploy/onprem/acceptance_check.py --url http://127.0.0.1:8000
```

출력 `JSON`의 `"passed": true`와 종료 코드 `0`을 고객사 검수 확인서 증빙으로 첨부합니다.

---

## 2. GPU 서버 `CUDA` · `MIG` · `MPS` · `vLLM` 운영 구성 (`deploy/gpu/`)

대량 스캔 문서나 복잡한 수식·표 문서를 2단계 시각 언어 모델(`vLLM` OpenAI 호환 서버)로 추론할 때, GPU 메모리를 안전하게 나눠 쓰기 위한 구성입니다.

### 2.1 하드웨어 분할(`MIG`) vs 소프트웨어 공유(`MPS`) 선택 기준

| 구분 | `Multi-Instance GPU (MIG)` | `Multi-Process Service (MPS)` |
| :--- | :--- | :--- |
| **지원 장비** | NVIDIA A100, H100, H200 등 Hopper/Ampere 데이터센터 GPU | 일반 CUDA 지원 GPU (L4, T4, RTX 계열 포함) |
| **격리 수준** | 하드웨어 메모리·연산 코어 완전 격리 (장애 전파 없음) | 프로세스별 스레드 비율·고정 메모리 상한으로 논리 공유 |
| **권장 용도** | 다중 테넌트·프로덕션 다중 모델 동시 상주 | 소형 단일 GPU에서 문서 추론 인스턴스 2개 이상 공유 |

### 2.2 분할 명령 사전 확인 (`dry-run` 기본) 및 적용

```bash
# A100/H100 MIG 파티션 명령 사전 검토 (실행하지 않음)
python3 deploy/gpu/configure_mig_mps.py --mode mig --gpu 0 --profile 1g.10gb,1g.10gb

# L4/T4 MPS 공유 명령 사전 검토
python3 deploy/gpu/configure_mig_mps.py --mode mps --gpu 0 --thread-pct 50 --mem-limit 8G

# 실제 리눅스 NVIDIA GPU 호스트에서 적용 시에만 --apply 부여
python3 deploy/gpu/configure_mig_mps.py --mode mig --gpu 0 --profile 1g.10gb,1g.10gb --apply
```

### 2.3 `vLLM` 추론 서버 기동 및 백엔드 연동

```bash
docker compose -f deploy/gpu/docker-compose.vllm.yml up -d
```

백엔드 워커 환경 변수 설정:
- `MEDIA_ORCH_VLLM_BASE_URL=http://<vllm-host>:8000` (Docker Compose 내부 네트워크 기준 `http://vllm:8000`, 호스트 포트 포워딩 시 `http://<vllm-host>:8001`; 끝 `/v1`은 클라이언트가 자동 처리)
- `MEDIA_ORCH_VLLM_MAX_CONCURRENCY=4` (`RedisConcurrencyLimiter`가 전체 워커 풀의 동시 vLLM 요청 수를 이 상한으로 제한해 GPU OOM을 방지)
- 서빙 모델명은 작업 제출 옵션 `DocumentProcessingOptions.vlm_model`(기본값 `Qwen/Qwen2.5-VL-7B-Instruct`)로 지정합니다.

---

## 3. `Google Cloud Platform` 배포 (`deploy/gcp/` + `.github/workflows/deploy.yml`)

### 3.1 듀얼 배포 모드 비교

| 모드 (`var.deploy_mode`) | 프로비저닝 리소스 | 예상 비용 | 권장 용도 |
| :--- | :--- | :--- | :--- |
| `managed` (기본값) | `Artifact Registry` + `Google Cloud Storage` + `Cloud Run v2` (`min=0, max=1`, 유휴 0원, 임시 SQLite `/tmp/media_orch.db` + 인라인 하위 프로세스) + `Secret Manager` + `Cloud Billing Budget (14,000 KRW)` | 월 `$10 USD` 이하 (`Infracost` + 예산 경보 + 인스턴스 상한 3계층 게이트) | 서버리스 저비용 운영·검수 환경 |
| `vm_compose` | `Artifact Registry` + `Google Cloud Storage` + `Compute Engine (e2-medium)` 단일 VM 위 `docker-compose` (`PostgreSQL`·`RabbitMQ`·`Redis`·`MinIO`) | VM 상시 가동 기준 월 `$25~30` 대 | 단일 서버 전체 비동기 스택 검증 환경 |

### 3.2 `Terraform` 사전 검증 및 수동 적용

```bash
make gcp-validate

# 변경 계획(Plan) 확인 — 실제 과금 리소스 생성 전 반드시 검토 (전체 스택 VM 검증 시 vm_compose 지정)
terraform -chdir=deploy/gcp plan \
  -var="project_id=<대상-GCP-프로젝트-ID>" \
  -var="deploy_mode=managed"
```

### 3.3 `GitHub Actions` 무키(`OIDC`) 수동 배포(`dev` / `prod`) 준비

1. `terraform apply` 출력값(`workload_identity_provider`, `deployer_service_account_email`)을 확인합니다(런타임 전용 `runtime_service_account_email`과 최소 권한으로 분리됨).
2. GitHub 저장소 `Settings → Secrets and variables → Actions → Variables`에 아래 저장소 변수(`vars.*`)를 등록합니다(정적 JSON 서비스 계정 키는 사용하지 않습니다).
   - 필수 변수: `GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_DEPLOY_SERVICE_ACCOUNT` (`deployer_service_account_email` 값)
   - 선택 변수(기본값 존재): `GCP_REGION` (`asia-northeast3`), `GCP_AR_REPO` (`media-orchestrator`), `GCP_CLOUD_RUN_SERVICE` (`media-orchestrator-gateway`)
3. **배포 버튼은 사람이 직접 실행합니다(지속적 전달, `workflow_dispatch` 전용)**: `main` 푸시로는 배포가 자동 실행되지 않으며, 사람이 `.github/workflows/deploy.yml`에서 `deploy_env=dev`(외부 트래픽 `0%` 개발 프리뷰 태그 주소 `dev---...`, `MEDIA_ORCH_ENVIRONMENT=development`) 또는 `deploy_env=prod`(후보 리비전 `candidate` 사전 검수 통과 시에만 외부 운영 100% 전환, `MEDIA_ORCH_ENVIRONMENT=production`)를 선택해 실행합니다. 검수 단계는 `Secret Manager`(`media-orchestrator-client-api-key` · `media-orchestrator-admin-api-key`)로 `deploy/onprem/acceptance_check.py`를 수행하고 실패 시 기존 운영 리비전을 그대로 유지합니다.
