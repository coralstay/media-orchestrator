---
title: media-orchestrator
description: 크라우드웍스 Document AI 백엔드 실무 수준 — 순수 문서 처리 코어, FastAPI 게이트웨이, Celery·RabbitMQ·Redis·PostgreSQL 비동기 파이프라인, 포터블 마크다운(.pmd.md), 9계층 테스트 및 온프레미스·GPU·GCP 배포 저장소
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-08'
updated_date: '2026-12-14'
---

# media-orchestrator (Document AI Processing Backend)

PDF 문서를 안전하게 수집·검증·추출·구조화해 **포터블 마크다운(`Portable Markdown`, `.pmd.md`)**과 기업용 JSON·청크·품질 보고서로 변환하는 실무 수준 **문서 인공지능 처리 백엔드**입니다.

도메인 분리형 구조(`Option A`: 공유 HTTP 게이트웨이 `/v1/documents/*` 활성 + `/v1/images/*` 예약)를 채택하며, 순수 문서 처리 코어(`document-core`)는 형제 저장소 `coralstay/doctree@dd5ffdc`에서 검증된 핵심 파이프라인을 이식하고 Linux·서버·보안 운영 환경에 맞게 고도화했습니다(`THIRD_PARTY_NOTICES.md`).

---

## 1. 아키텍처 한눈에 보기

```mermaid
flowchart LR
  Client["업로드 클라이언트 / k6"] -->|POST /v1/documents/jobs| GW["gateway-fastapi (FastAPI · Uvicorn)"]
  GW -->|원본 PDF 저장| ST["StoragePort (MinIO / GCS / Local)"]
  GW -->|작업 메타·상태 정본| DB["PostgreSQL 17 + Alembic"]
  GW -->|비동기 작업 발행| RMQ["RabbitMQ 4 (document.ingest · document.vlm + DLX/DLQ)"]
  RMQ -->|acks_late · prefetch=1| WK["worker-document (Celery)"]
  WK -->|분산 동시성 세마포어| RD["Redis 7"]
  WK -->|하위 프로세스 격리 실행| CORE["document-core (PyMuPDF · pypdf · vLLM · 품질 R1~R9)"]
  CORE -->|산출물 4종 / 재현 번들| ST
  WK -->|상태·지표 기록| DB
  GW & WK -->|/metrics · JSON 로그| PROM["Prometheus + 7대 이상탐지 알림 + Alertmanager"]
```

### 주요 기술 스택

| 영역 | 구성 요소 |
| :--- | :--- |
| **언어 · 웹 게이트웨이** | `Python 3.14`, `FastAPI`, `Uvicorn`, `Pydantic v2`, `Idempotency-Key`, 용량 상한(`413`), 보안 응답 헤더 |
| **비동기 큐 · 캐시 · 데이터베이스** | `Celery`, `RabbitMQ` (명시적 `Dead Letter Exchange` / `Dead Letter Queue`), `Redis` (결과 백엔드 + `vLLM` 동시성 세마포어), `PostgreSQL 17` + `SQLAlchemy 2.0` + `Alembic` + `psycopg 3` |
| **문서 코어 · 추론** | `document-core` (웹/큐/DB 무의존), `PyMuPDF`, `pypdf`, `vLLM` OpenAI 호환 멀티모달 클라이언트, `Gemini` / `Mock` 백엔드, 2단계 전사 파이프라인, 품질 규칙 `R1~R9`, `TarSlip` 안전 `repro_bundle.tar.gz` + `doc-repro` CLI |
| **스토리지** | `StoragePort` 추상화 — 온프레미스 `MinIO`, 클라우드 `Google Cloud Storage`, 테스트용 `LocalFilesystemStorage` |
| **1차 표준 산출물** | **포터블 마크다운 (`document.pmd.md`, `pmd.v1`)** + 동반 3종 (`document.json`, `chunks.jsonl`, `report.json`) |
| **관측성 · 이상 탐지** | `structlog` 구조화 JSON 로그, `OpenTelemetry` 추적, `Prometheus` + 7대 이상·보안 알림 규칙 + `Alertmanager`, `k6` 부하 벤치마크 |
| **CI/CD · 보안 · 배포** | `GitHub Actions` (`ci.yml`, `security.yml`, `sonar.yml`, `cost.yml`, `deploy.yml`), `.gitlab-ci.yml`, `gitleaks`, `Ruff S (Bandit)`, `Trivy`, `Checkov`, `SonarQube`, `Infracost`, 온프레미스·폐쇄망 패키지(`deploy/onprem/`), `GPU CUDA/MIG/MPS/vLLM`(`deploy/gpu/`), `Google Cloud Platform Terraform`(`deploy/gcp/`) |

---

## 2. 디렉터리 구조

```text
media-orchestrator/
├── contracts/          # 도메인 공통 Pydantic v2 계약 및 커밋된 OpenAPI 3.1 스펙
├── document-core/      # 웹·큐·DB 무의존 순수 문서 처리 코어 및 오프라인 doc-repro CLI
├── platform/           # PostgreSQL(SQLAlchemy+Alembic), MinIO/GCS 스토리지, structlog/Prometheus
├── gateway-fastapi/    # 외부 HTTP API 게이트웨이 (/v1/documents/*, /healthz, /readyz, /metrics)
├── worker-document/    # Celery 워커, 하위 프로세스 격리, 지수 백오프 재시도, 실패 재현 번들 생성
├── worker-image/       # [예약] 향후 이미지 도메인 워커 확장 슬롯
├── tests/              # L2 아키텍처 피트니스(Python판 ArchUnit), L4 계약, L5 통합, L6 E2E 테스트
├── benchmarks/k6/      # 대량 문서 처리 지연·처리량 k6 부하 테스트 스크립트
├── deploy/
│   ├── observability/  # Prometheus 7대 이상탐지 알림 규칙 & Alertmanager 라우팅
│   ├── onprem/         # 폐쇄망 사전 점검(preflight), 오프라인 번들(bundle_airgap), 현장 검수(acceptance)
│   ├── gpu/            # vLLM 추론 서버 Docker Compose 및 NVIDIA MIG/MPS 자원 분할 도구
│   └── gcp/            # Google Cloud Platform Terraform (vm_compose / managed + OIDC)
├── docs/
│   ├── architecture/   # Python 9계층 테스트 학습 가이드, 포터블 마크다운 명세, 아키텍처 결정 기록
│   ├── operations/     # 로깅·관측성 가이드, 온프레미스·GPU·GCP 배포 가이드, 장애 대응 런북
│   └── security/       # OWASP Top 10 · API Security Top 10 · 공급망 보안 감사 리포트
└── references/         # 학습용 도서·공식문서·오픈소스 참고 자료 (.gitignore 제외, MANIFEST.md만 추적)
```

---

## 3. 빠른 시작 (로컬 실행)

### 3.1 개발자 빠른 품질 게이트 (컨테이너 불필요, `L1~L4`)

```bash
uv venv --python 3.14.11 .venv
uv pip install --python .venv/bin/python -e ".[backend,dev]"
make test          # Ruff(S 포함) + source-header + actionlint + L1 단위 + L2 ArchUnit + L3 슬라이스 + L4 계약
make test-coverage # L9 줄·분기 커버리지 80% 하한 검증
make test-mutation # L8 핵심 보안 게이트 AST 변이 테스트
```

### 3.2 전체 스택 기동 및 종단간 검증 (`PostgreSQL` + `RabbitMQ` + `Redis` + `MinIO` + `Prometheus`)

```bash
make up
python3 deploy/onprem/acceptance_check.py --url http://127.0.0.1:8000
MEDIA_ORCH_E2E_URL=http://127.0.0.1:8000 make test-e2e
make bench         # k6 부하 테스트
make down
```

### 3.3 코어 엔지니어용 오프라인 실패 재현 (`doc-repro`)

```bash
.venv/bin/doc-repro inspect repro_bundle.tar.gz
.venv/bin/doc-repro replay repro_bundle.tar.gz
```

### 3.4 Google Cloud Platform 서버리스 운영 배포 (Cloud Run v2 + 10달러 비용 게이트)

- **라이브 PDF 업로드 웹 UI**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/` (PDF 전용 업로드 · 포터블 마크다운 미리보기 · 4종 산출물 및 실패 번들 다운로드, 추가 클라우드 비용 0원)
- **대화형 Swagger API 문서**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/docs` (`asia-northeast3`, 전용 프로젝트 `media-orchestrator-coralstay`)
- **프로토콜 및 보안**: 앞단 Google Frontend `HTTP/2` · `HTTP/3(Alt-Svc)`, Secret Manager 기반 Zero Trust 역할 분리 인증(`MEDIA_ORCH_AUTH_MODE=required`, `client` vs `admin` API 키), 분당 60회 슬라이딩 윈도우 요청 속도 제한(`429 Too Many Requests` · RFC 9457)
- **3계층 월 10달러 비용 게이트**:
  1. Cloud Run 물리 상한(`min_instance_count=0`, `max_instance_count=1`, `cpu=1`, `memory=1Gi`, `cpu_idle=true`) — 유휴 시 컴퓨팅 비용 0원
  2. Google Cloud Billing Budget `14,000 KRW`(약 10달러, 50/80/100% 실지출 · 100% 예측 경보)
  3. Pull Request `Infracost` 월간 상한 `$10 USD`
- **인프라 및 공급망**: 원격 버전 관리 Terraform 상태(`gs://media-orchestrator-coralstay-tfstate`), GitHub Actions OpenID Connect 무키 인증, `Trivy 0-CVE` 게이트, `CycloneDX` 소프트웨어 자재 명세서, `SLSA v1.0` 빌드 출처 증명, `Dependabot` 주간 패치

```bash
# 공개 상태 점검 (익명 허용)
curl -fsS https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/v1/health
curl -fsS https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/readyz

# Zero Trust 인증 포함 라이브 검수(익명 401 차단 + 정상 PDF->.pmd.md + 악성 PDF 차단 + 실패 번들)
CLIENT_KEY="$(gcloud secrets versions access latest --secret=media-orchestrator-client-api-key --project=media-orchestrator-coralstay)"
MEDIA_ORCH_ACCEPTANCE_API_KEY="${CLIENT_KEY}" \
  python3 deploy/onprem/acceptance_check.py \
  --url https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app
```

---

## 4. 학습 및 운영 문서 지도

| 문서 | 내용 |
| :--- | :--- |
| [손으로 타이핑하며 배우는 코드 학습 순서 가이드](docs/LEARNING_TYPING_GUIDE.md) | 의존성 0인 계약·코어부터 게이트웨이·워커·인프라까지 29개 파일 단계별 타이핑 순서와 검증 명령 |
| [Python 9계층 테스트 & 아키텍처 피트니스 학습 가이드](docs/architecture/PYTHON_TESTING_AND_ARCHITECTURE_FITNESS.md) | Java(`JUnit`·`ArchUnit`·`Testcontainers`·`PIT`·`JaCoCo`) ↔ Python 9계층 테스트 설계 이유와 적용 기준 |
| [API 표준(`HTTP/1.1·2·3`·`REST`·`Protobuf·gRPC`) & `STRIDE` 위협 모델](docs/architecture/API_STANDARDS_AND_STRIDE.md) | IETF RFC 9110~9114·9457·8288, 리처드슨 Level 3, 제로 트러스트 인증 분리, `DocumentEngineService` gRPC 및 STRIDE 방어표 |
| [데이터베이스 제3정규형(`3NF`) 설계 명세서](docs/architecture/DATABASE_3NF_DESIGN.md) | 1NF→2NF→3NF 정규화 9개 테이블 ERD, 이행 종속 제거 및 `etag_version` 낙관적 동시성 제어 |
| [포터블 마크다운(`.pmd.md`) 규격 명세서](docs/architecture/PORTABLE_MARKDOWN_SPEC.md) | `pmd.v1` 프론트매터, 6대 이식성 불변식, 동반 4종 산출물 계약 |
| [아키텍처 결정 기록 (ADR)](docs/architecture/ARCHITECTURE_DECISIONS.md) | 7가지 핵심 설계 결정(`Why · How · Verify · Limit`) |
| [로깅 · 관측성 · 이상 탐지 가이드](docs/operations/LOGGING_AND_OBSERVABILITY.md) | 구조화 JSON 로그 스키마, `Prometheus` 7대 이상·보안 알림 규칙 |
| [온프레미스 · 폐쇄망 · GPU · GCP 배포 가이드](docs/operations/DEPLOYMENT_AND_ONPREM_GUIDE.md) | 현장 설치 패키지 제작·검수, `CUDA/MIG/MPS/vLLM` 자원 분할, `GCP Terraform` 배포 |
| [실무 10대 장애 유형 및 방어 코드 매트릭스](docs/operations/PRODUCTION_FAILURE_DEFENSES.md) | 좀비 작업 회수·ShedLock 분산 잠금·CleanupBudget·vLLM 회로 차단기·PDF 폭탄·로그 비밀 마스킹·관리자 감사 로그 |
| [운영 장애 대응 런북](docs/operations/INCIDENT_RUNBOOK.md) | 실패율 급등·DLQ 적체·지연·메모리 폭주·vLLM 과부하·보안 공격 급증 대응 절차 |
| [OWASP 보안 감사 및 공급망 통제 리포트](docs/security/OWASP_SECURITY_AUDIT.md) | OWASP Top 10 · API Security Top 10 · 제로 트러스트 인증 · 악성 PDF 방어 · Trivy/SBOM/SLSA 감사 매트릭스 |
| [참고 도서·공식 문서 목록](references/MANIFEST.md) | 설계에 반영한 도서 44종, 공식 문서 35종, 오픈소스 34종 카탈로그 |

## 라이선스 및 출처 고지

- 라이선스: `AGPL-3.0-only` ([`LICENSE`](./LICENSE))
- 이식 출처 및 오픈소스 고지: [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md)
