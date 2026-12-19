---
title: media-orchestrator 기술 스택 · 공식 문서 · 오픈소스 원리 추적 허브
description: 'media-orchestrator의 Python 코어·비동기 파이프라인·데이터·스토리지·프론트엔드·인프라·지속적 통합(CI)·지속적 배포(CD)·관측성 전 기술 스택과 공식 문서 세부 절·오픈소스 고정 퍼머링크 추적 지도'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# media-orchestrator 기술 스택 · 공식 문서 · 오픈소스 원리 추적 허브

이 디렉터리는 `media-orchestrator` 저장소의 **애플리케이션 · 데이터 · 프론트엔드 · 인프라 · 지속적 통합(CI) · 지속적 배포(CD)** 전 기술 스택을 **우리 코드 → 공식 문서 루트 → 공식 문서 세부 절 → 오픈소스 구현 원리·예시(고정 커밋/태그 퍼머링크)** 4단계로 추적하는 단일 정본 허브입니다.

- **단일 정본 데이터**: [`catalog.json`](catalog.json) (총 **46종 기술** · 공식 문서 세부 절 **68건** · 오픈소스 고정 퍼머링크 **80건**)
- **자동 무결성 검증**: `python3 scripts/generate_tech_stack_docs.py --check` (로컬 코드 파일 실존 · 움직이는 브랜치 금지 · 매니페스트 역방향 커버리지 · GitHub 앵커 및 마크다운 1:1 일치 검증)
- **외부 링크 실측 확인**: `python3 scripts/generate_tech_stack_docs.py --verify-links` (`HTTP 200` · HTML `#앵커` 실존 · 오픈소스 코드 슬라이스 품질 검증)
- **연계 문서**: [적용 도구 및 명령줄 인터페이스(CLI) 인벤토리](../operations/APPLIED_TOOLS_AND_CLI_INVENTORY.md)
- **연계 문서**: [지속적 통합·배포 및 주간 코드 리뷰 운영 가이드](../operations/CICD_AND_CODE_REVIEW_GUIDE.md)
- **연계 문서**: [카나리 + A/B 테스트 결합 배포 전략](../DEPLOYMENT_STRATEGY.md)
- **연계 문서**: [아키텍처 결정 기록 (ADR)](../architecture/ARCHITECTURE_DECISIONS.md)

---

## 1. 영역별 상세 추적 문서

| 영역 문서 | 포함 기술 수 | 다루는 범위 |
| :--- | ---: | :--- |
| [01. Python 코어 · 비동기 파이프라인 · 프로토콜](01-core-and-pipeline.md) | 15 | Python 3.14, uv, FastAPI, Uvicorn, Pydantic, PyMuPDF, pypdf, Celery, Kombu/RabbitMQ, Redis, HTTPX, gRPC/Protobuf, OpenFeature, vLLM, psutil, PyYAML, python-multipart |
| [02. 데이터베이스 · 객체 스토리지](02-data-and-storage.md) | 7 | PostgreSQL 17, SQLAlchemy 2.0, Alembic, psycopg 3, SQLite WAL, MinIO(S3), Google Cloud Storage |
| [03. 프론트엔드 (Vite · React 19)](03-frontend.md) | 5 | Vite, React 19, TypeScript 6, Vitest & Testing Library, Node.js 24 |
| [04. 인프라 · 지속적 배포(CD) · 공급망](04-infra-and-cd.md) | 8 | Google Cloud Run, Artifact Registry, Secret Manager, Cloud Billing, Terraform 1.16, Docker/Compose, Kubernetes/Kustomize, Caddy, 카나리·A/B 롤아웃, Workload Identity Federation, CycloneDX SBOM, SLSA v1.0 |
| [05. 지속적 통합(CI) · 보안 · 품질 · 관측성](05-ci-security-quality-and-observability.md) | 11 | GitHub Actions, TFLint, Checkov, Trivy, Infracost, kubeconform, Gitleaks, actionlint/ShellCheck, source-header, SonarQube, Dependabot, npm audit, Ruff, mypy, vulture, pytest, Hypothesis, coverage.py, mut-audit, k6, OpenTelemetry, Prometheus/Alertmanager, structlog |

---

## 2. 전체 기술 스택 한눈에 보기

| 영역 | 기술 | 버전 / 고정 기준 | 역할 요약 | 공식 문서 | 상세 추적 카드 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **Python 3.14 (CPython)** | `3.14.11 (python:3.14-slim)` | PEP 695 네이티브 제네릭·StrEnum·표준 라이브러리 원자적 파일 쓰기 기반 문서 처리·게이트웨이 런타임 | [공식 문서](https://docs.python.org/3/) | [원리·오픈소스 추적](01-core-and-pipeline.md#python-314-cpython-31411-python314-slim) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **uv (Astral)** | `0.12.9` | 97개 의존성 SHA-256 결정론적 잠금(uv.lock), 바이트코드 사전 컴파일, 컨테이너/CI 초고속 동기화 | [공식 문서](https://docs.astral.sh/uv/) | [원리·오픈소스 추적](01-core-and-pipeline.md#uv-astral-0129) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **FastAPI (Starlette)** | `0.168.0 (starlette 1.10.0)` | 의존성 주입 기반 RBAC, 업로드 크기 상한 미들웨어, RFC 9457 오류 응답, ETag/If-Match 조건부 요청, OpenAPI 3.1 | [공식 문서](https://fastapi.tiangolo.com/) | [원리·오픈소스 추적](01-core-and-pipeline.md#fastapi-starlette-01680-starlette-1100) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **Uvicorn** | `0.56.0 (uvloop 0.24 · httptools 0.9)` | FastAPI 앱 팩토리(--factory) 구동 및 C 가속 이벤트 루프(uvloop)·HTTP 파서(httptools) 제공 | [공식 문서](https://uvicorn.dev/) | [원리·오픈소스 추적](01-core-and-pipeline.md#uvicorn-0560-uvloop-024--httptools-09) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **Pydantic & pydantic-settings** | `2.14.4 · 2.16.4` | 불변 계약 DTO(frozen=True, extra='forbid'), JSON Schema 생성, MEDIA_ORCH_* 환경 변수 검증 | [공식 문서](https://docs.pydantic.dev/latest/) | [원리·오픈소스 추적](01-core-and-pipeline.md#pydantic--pydantic-settings-2144--2164) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **PyMuPDF (MuPDF Python 바인딩)** | `2.2` | 암호화 PDF 차단, 정렬 텍스트 추출, 픽셀 폭탄 상한 적용 PNG 래스터화(워커·코어 격리 실행) | [공식 문서](https://pymupdf.readthedocs.io/en/latest/) | [원리·오픈소스 추적](01-core-and-pipeline.md#pymupdf-mupdf-python-바인딩-22) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **pypdf** | `7.3.1` | C 확장 의존성이 없는 순수 Python PageExtractorPort 폴백 구현으로 이중 추출기 호환성 검증 | [공식 문서](https://pypdf.readthedocs.io/en/stable/) | [원리·오픈소스 추적](01-core-and-pipeline.md#pypdf-731) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **Celery** | `5.7.0` | acks_late·prefetch=1·워커 손실 시 재큐잉·DLQ 거부·주기적 좀비 회수(Celery Beat) 비동기 파이프라인 | [공식 문서](https://docs.celeryq.dev/en/stable/) | [원리·오픈소스 추적](01-core-and-pipeline.md#celery-570) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **Kombu & RabbitMQ** | `kombu 5.7.0 · rabbitmq:4-management-alpine` | document.direct / document.dlx 익스체인지와 내구성 큐·데드레터(DLQ) 토폴로지 계약 일치 보장 | [공식 문서](https://www.rabbitmq.com/docs) | [원리·오픈소스 추적](01-core-and-pipeline.md#kombu--rabbitmq-kombu-570--rabbitmq4-management-alpine) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **Redis & redis-py** | `redis:7-alpine · redis-py 8.2.0` | SET NX EX 슬롯 점유와 원자적 Lua Compare-And-Delete로 GPU vLLM 동시 실행 수 제어 및 Celery 결과 저장 | [공식 문서](https://redis.io/docs/latest/) | [원리·오픈소스 추적](01-core-and-pipeline.md#redis--redis-py-redis7-alpine--redis-py-820) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **HTTPX** | `0.29.0` | vLLM OpenAI 호환 서버 호출(세분화 타임아웃·Retry-After·회로 차단기) 및 MockTransport 오프라인 단위 검증 | [공식 문서](https://www.python-httpx.org/) | [원리·오픈소스 추적](01-core-and-pipeline.md#httpx-0290) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **gRPC Python & Protocol Buffers** | `grpcio 1.86.0 · protobuf 7.37.0` | DocumentEngineService(InspectPdf/ProcessDocument), 서비스 토큰 제로 트러스트 인터셉터, gRPC 표준 헬스 체크 | [공식 문서](https://grpc.io/docs/languages/python/) | [원리·오픈소스 추적](01-core-and-pipeline.md#grpc-python--protocol-buffers-grpcio-1860--protobuf-7370) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **CNCF OpenFeature Python SDK** | `0.11.0` | 단조 SHA-256 비율 롤아웃 규칙, 4단계 감사 훅, GoF 전략 토글 라우터로 배포와 기능 개방을 분리 | [공식 문서](https://openfeature.dev/docs/reference/intro) | [원리·오픈소스 추적](01-core-and-pipeline.md#cncf-openfeature-python-sdk-0110) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **vLLM & NVIDIA CUDA MIG/MPS (선택 GPU 추론)** | `vllm-openai v0.7.3 (오프라인 서빙 오버레이)` | 폐쇄망(HF_HUB_OFFLINE=1) OpenAI 호환 Qwen2.5-VL 서빙 및 GPU MIG/MPS 자원 분할 CLI | [공식 문서](https://docs.vllm.ai/en/latest/) | [원리·오픈소스 추적](01-core-and-pipeline.md#vllm--nvidia-cuda-migmps-선택-gpu-추론-vllm-openai-v073-오프라인-서빙-오버레이) |
| 01. Python 코어 · 비동기 파이프라인 · 프로토콜 | **psutil · PyYAML · python-multipart** | `psutil 7.2.2 · PyYAML 6.0.4 · python-multipart 0.0.34` | 단계별 RSS 메모리 실측, .pmd.md YAML 머리말 안전 파싱(safe_load), 256KiB 청크 제한 PDF 멀티파트 수신 | [공식 문서](https://psutil.io/) | [원리·오픈소스 추적](01-core-and-pipeline.md#psutil--pyyaml--python-multipart-psutil-722--pyyaml-604--python-multipart-0034) |
| 02. 데이터베이스 · 객체 스토리지 | **PostgreSQL** | `17 (postgres:17-alpine)` | 11개 3NF 메타데이터 테이블 정본 저장, SELECT FOR UPDATE 원자적 작업 점유, SAVEPOINT 멱등 업서트 | [공식 문서](https://www.postgresql.org/docs/17/) | [원리·오픈소스 추적](02-data-and-storage.md#postgresql-17-postgres17-alpine) |
| 02. 데이터베이스 · 객체 스토리지 | **SQLAlchemy** | `2.1.10 (2.0 API)` | 타입 안전 DeclarativeBase/Mapped 3NF 모델, QueuePool 커넥션 풀링, ShedLock 분산 잠금, PostgreSQL/SQLite 이중 방언 | [공식 문서](https://docs.sqlalchemy.org/en/20/) | [원리·오픈소스 추적](02-data-and-storage.md#sqlalchemy-2110-20-api) |
| 02. 데이터베이스 · 객체 스토리지 | **Alembic** | `1.20.1` | 버전 관리형 Python 마이그레이션 리비전 적용 및 Docker Compose migrate 선행 컨테이너 게이트 | [공식 문서](https://alembic.sqlalchemy.org/en/latest/) | [원리·오픈소스 추적](02-data-and-storage.md#alembic-1201) |
| 02. 데이터베이스 · 객체 스토리지 | **psycopg 3** | `3.3.10 (psycopg[binary])` | SQLAlchemy postgresql+psycopg:// 방언의 최신 libpq 기반 바인딩 및 서버 측 파라미터 바인딩 | [공식 문서](https://www.psycopg.org/psycopg3/docs/) | [원리·오픈소스 추적](02-data-and-storage.md#psycopg-3-3310-psycopgbinary) |
| 02. 데이터베이스 · 객체 스토리지 | **SQLite (WAL 모드 · 서버리스 경량 메타 저장소)** | `Python 3.14 내장 sqlite3 (3.48+)` | Cloud Run 서버리스 $0 운영 모드에서 유료 Cloud SQL 대신 WAL + busy_timeout + RLock 동시성 보호 메타 DB 제공 | [공식 문서](https://www.sqlite.org/docs.html) | [원리·오픈소스 추적](02-data-and-storage.md#sqlite-wal-모드--서버리스-경량-메타-저장소-python-314-내장-sqlite3-348) |
| 02. 데이터베이스 · 객체 스토리지 | **MinIO & minio-py (S3 호환 스토리지)** | `minio-py 7.2.20 · MinIO 컨테이너` | 온프레미스·폐쇄망·L5 통합 환경에서 원본 PDF·4종 산출물·재현 번들을 S3 API로 저장 | [공식 문서](https://min.io/docs/minio/linux/developers/python/minio-py.html) | [원리·오픈소스 추적](02-data-and-storage.md#minio--minio-py-s3-호환-스토리지-minio-py-7220--minio-컨테이너) |
| 02. 데이터베이스 · 객체 스토리지 | **Google Cloud Storage & google-cloud-storage** | `google-cloud-storage 3.18.1` | 문서·산출물 영구 저장, 90/30/7일 수명주기 자동 정리, S08 카나리 리비전 간 작업 상태 공유, Terraform 원격 상태 | [공식 문서](https://cloud.google.com/storage/docs) | [원리·오픈소스 추적](02-data-and-storage.md#google-cloud-storage--google-cloud-storage-google-cloud-storage-3181) |
| 03. 프론트엔드 (Vite · React 19) | **Vite** | `6.4.6 (@vitejs/plugin-react 4.7.0)` | 개발 시 API 프록시(/v1, /readyz, /metrics) 제공 및 프로덕션 정적 번들(frontend/dist) 생성해 FastAPI가 0원 단일 컨테이너로 서빙 | [공식 문서](https://vite.dev/guide/) | [원리·오픈소스 추적](03-frontend.md#vite-646-vitejsplugin-react-470) |
| 03. 프론트엔드 (Vite · React 19) | **React** | `19.3.1` | PDF 드래그앤드롭 업로드, 조건부 폴링 훅(If-None-Match 304 / 429 Retry-After), XSS 안전 .pmd.md 미리보기 UI | [공식 문서](https://react.dev/reference/react) | [원리·오픈소스 추적](03-frontend.md#react-1931) |
| 03. 프론트엔드 (Vite · React 19) | **TypeScript** | `6.0.3` | strict 모드 및 tsc --noEmit 빌드 게이트로 프론트엔드-FastAPI OpenAPI v1 스키마 일치 보장 | [공식 문서](https://www.typescriptlang.org/docs/) | [원리·오픈소스 추적](03-frontend.md#typescript-603) |
| 03. 프론트엔드 (Vite · React 19) | **Vitest & Testing Library** | `Vitest 5.1.2 · @testing-library/react 16.3.3` | PDF 매직 헤더/용량 검증 단위 테스트, 업로드·미리보기·FeatureGate UI 슬라이스 테스트 및 CI JSON 리포트 | [공식 문서](https://vitest.dev/guide/) | [원리·오픈소스 추적](03-frontend.md#vitest--testing-library-vitest-512--testing-libraryreact-1633) |
| 03. 프론트엔드 (Vite · React 19) | **Node.js 24 & npm 11** | `24 (node:24-alpine · npm 11.19)` | Dockerfile 빌드 스테이지에서 정적 SPA 번들 생성 후 런타임에서 제거, CI npm audit 취약점 게이트 수행 | [공식 문서](https://nodejs.org/docs/latest-v24.x/api/) | [원리·오픈소스 추적](03-frontend.md#nodejs-24--npm-11-24-node24-alpine--npm-1119) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Google Cloud Run (v2)** | `Cloud Run v2 (hashicorp/google 6.50.0)` | 단일 게이트웨이(FastAPI + 정적 React 번들) 스케일-투-제로(min=0, max=1, cpu_idle=true) 무트래픽 dev 프리뷰 및 카나리 운영 | [공식 문서](https://cloud.google.com/run/docs) | [원리·오픈소스 추적](04-infra-and-cd.md#google-cloud-run-v2-cloud-run-v2-hashicorpgoogle-6500) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Google Artifact Registry · Secret Manager · Billing Budget** | `hashicorp/google 6.50.0 · Billing Catalog API v1` | 불변 @sha256 컨테이너 보관(keep_count=10), 제로 트러스트 API 키 주입, 월 14,000원 예산 경보 및 서울 단가 실측 | [공식 문서](https://cloud.google.com/secret-manager/docs) | [원리·오픈소스 추적](04-infra-and-cd.md#google-artifact-registry--secret-manager--billing-budget-hashicorpgoogle-6500--billing-catalog-api-v1) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Terraform (IaC · Test · Check · Drift)** | `1.16.0 (hashicorp/google 6.50.0 잠금)` | 전체 GCP 인프라 선언적 관리, GCS 원격 상태, 생명주기 조건·연속 check·오프라인 mock 테스트 6종·일일 드리프트 감지 | [공식 문서](https://developer.hashicorp.com/terraform/docs) | [원리·오픈소스 추적](04-infra-and-cd.md#terraform-iac--test--check--drift-1160-hashicorpgoogle-6500-잠금) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Docker & Docker Compose (온프레미스 · 폐쇄망 번들)** | `Dockerfile 1.7 · Compose v5` | 3단계 멀티스테이지 최소 비루트 이미지(UID 10001), 8개 서비스 풀스택 Compose, SHA-256 검증 폐쇄망 tar 번들러 | [공식 문서](https://docs.docker.com/) | [원리·오픈소스 추적](04-infra-and-cd.md#docker--docker-compose-온프레미스--폐쇄망-번들-dockerfile-17--compose-v5) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Kubernetes & Kustomize** | `K8s apps/v1 · Kustomize v1beta1` | Pod Security Standard restricted 네임스페이스, 비루트 읽기 전용 루트 Deployment, 최소 권한 NetworkPolicy 선언 | [공식 문서](https://kubernetes.io/docs/home/) | [원리·오픈소스 추적](04-infra-and-cd.md#kubernetes--kustomize-k8s-appsv1--kustomize-v1beta1) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Caddy (온프레미스 엣지 리버스 프록시)** | `Caddy v2 (HTTP/1.1 · HTTP/2 · HTTP/3 QUIC)` | HTTP/3 QUIC(Alt-Svc)·zstd/gzip 압축·보안 헤더 주입·/metrics 외부 차단·선택적 h2c gRPC 내부 라우팅 | [공식 문서](https://caddyserver.com/docs/) | [원리·오픈소스 추적](04-infra-and-cd.md#caddy-온프레미스-엣지-리버스-프록시-caddy-v2-http11--http2--http3-quic) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Progressive Delivery & Canary/A-B Rollout (canary-rollout-lab)** | `pinned SHA a5539614c402` | 0% 사전 검수(프로브 15건 + acceptance_check.py) → 1→5→25→50→100% 카나리 · 50:50 A/B 창 · 30분 감시 자동 롤백 | [공식 문서](https://github.com/coralstay/canary-rollout-lab) | [원리·오픈소스 추적](04-infra-and-cd.md#progressive-delivery--canarya-b-rollout-canary-rollout-lab-pinned-sha-a5539614c402) |
| 04. 인프라 · 지속적 배포(CD) · 공급망 | **Workload Identity Federation · CycloneDX SBOM · SLSA v1.0** | `auth v3 · CycloneDX 1.6 · attest-build-provenance v4` | 무키 OIDC GCP 인증(main 브랜치 잠금), 릴리스 컨테이너 CycloneDX SBOM 생성, @sha256 SLSA v1.0 출처 증명 | [공식 문서](https://slsa.dev/spec/v1.0/) | [원리·오픈소스 추적](04-infra-and-cd.md#workload-identity-federation--cyclonedx-sbom--slsa-v10-auth-v3--cyclonedx-16--attest-build-provenance-v4) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **GitHub Actions & GitLab CI (폐쇄망 미러)** | `ubuntu-24.04 · 40자 SHA 고정 · 11개 워크플로 + .gitlab-ci.yml` | 재사용 가능한 5잡 CI, 보안·비용·드리프트·주간 리포트 자동화, 폐쇄망 GitLab Runner 3단계 미러 | [공식 문서](https://docs.github.com/en/actions) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#github-actions--gitlab-ci-폐쇄망-미러-ubuntu-2404--40자-sha-고정--11개-워크플로--gitlab-ciyml) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **TFLint** | `0.64.0` | 오프라인 Terraform 추천 규칙셋으로 미사용 선언·폐기 문법·미문서화 변수 정적 차단 | [공식 문서](https://github.com/terraform-linters/tflint/blob/master/docs/user-guide/README.md) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#tflint-0640) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **Checkov & Trivy** | `Checkov v12 (3.3.10) · Trivy v0.74.0 (Action v0.36.0)` | Checkov 4개 프레임워크(Terraform/Docker/K8s/Actions) 하드 게이트 + Trivy IaC/컨테이너 CVE/SARIF/SBOM 이중 방어 | [공식 문서](https://trivy.dev/latest/docs/) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#checkov--trivy-checkov-v12-3310--trivy-v0740-action-v0360) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **Infracost & 비용 가드레일** | `CLI v2.24.0 / v0.10.47 + scripts/cost_guard.py` | Infracost v2/v0.10 자동 호환 비용 추정 + fail-closed $10 상한 + PR 코멘트 + 오프라인 정적 가드레일 | [공식 문서](https://www.infracost.io/docs/) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#infracost--비용-가드레일-cli-v2240--v01047--scriptscost_guardpy) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **kubeconform** | `v0.8.0` | 클러스터 없이 deploy/k8s 순수 Kubernetes YAML 10종의 스키마 오타·잘못된 API 필드를 엄격(-strict) 차단 | [공식 문서](https://github.com/yannh/kubeconform) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#kubeconform-v080) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **Gitleaks · actionlint(+ShellCheck) · source-header** | `gitleaks v8.30.1 · actionlint v1.7.12 · source-header e3b8c121` | 커밋·푸시·CI 전 구간 비밀 유출 차단, 워크플로 YAML·내장 셸 검증, 파일 머리 YAML·4절 주석 강제 | [공식 문서](https://github.com/rhysd/actionlint/blob/main/docs/usage.md) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#gitleaks--actionlintshellcheck--source-header-gitleaks-v8301--actionlint-v1712--source-header-e3b8c121) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **SonarQube Community & Dependabot** | `sonarqube:community · scanner 11 · Dependabot v2` | 매 PR 임시 SonarQube 컨테이너로 Python 3.14(coverage.xml) 품질 게이트 검증 + 5개 생태계 주간 그룹 패치 | [공식 문서](https://docs.sonarsource.com/sonarqube-server/latest/) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#sonarqube-community--dependabot-sonarqubecommunity--scanner-11--dependabot-v2) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **Ruff (Bandit S 포함) · mypy · vulture** | `Ruff 0.17.7 · mypy 2.5.0 · vulture` | Rust 기반 초고속 린트/보안(S 규칙)/복잡도(C901) 검사, Python 3.14 정적 타입 검사, 미사용 코드 탐지 | [공식 문서](https://docs.astral.sh/ruff/) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#ruff-bandit-s-포함--mypy--vulture-ruff-0177--mypy-250--vulture) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **pytest · Hypothesis · coverage.py · mut-audit** | `pytest 9.2.0 · Hypothesis 6.173.2 · coverage 7.18.0 · mut-audit` | L1~L6 마커 기반 테스트 피라미드, 속성 기반 경계 탐색, 분기 포함 커버리지 >=80% 게이트, AST 변이 살상률 >=75% | [공식 문서](https://docs.pytest.org/en/stable/) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#pytest--hypothesis--coveragepy--mut-audit-pytest-920--hypothesis-61732--coverage-7180--mut-audit) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **Grafana k6** | `k6 (L7 비기능 부하 벤치마크)` | 대량 PDF 문서 업로드 부하 시나리오와 p95 지연·오류율 비기능 임계치 검증 | [공식 문서](https://grafana.com/docs/k6/latest/) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#grafana-k6-k6-l7-비기능-부하-벤치마크) |
| 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 | **OpenTelemetry Python · Prometheus · Alertmanager · structlog** | `OTEL 1.46.1 · prometheus-client 0.26.0 · Prom 3.2.1 · structlog 26.1.0` | W3C 분산 추적, /metrics 문서 처리·피크 RSS 지표 노출, 7대 이상탐지 경보 규칙, 비밀 자동 마스킹 JSON 로깅 | [공식 문서](https://opentelemetry.io/docs/languages/python/) | [원리·오픈소스 추적](05-ci-security-quality-and-observability.md#opentelemetry-python--prometheus--alertmanager--structlog-otel-1461--prometheus-client-0260--prom-321--structlog-2610) |
