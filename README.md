---
title: pdf-flow-server
description: 비동기 PDF → 포터블 마크다운 변환 서버(구 media-orchestrator) — 순수 문서 처리 코어, FastAPI 게이트웨이, Celery·RabbitMQ·Redis·PostgreSQL 비동기 파이프라인, 포터블 마크다운(.pmd.md), 9계층 테스트 및 온프레미스·GPU·GCP 배포 저장소
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-08'
updated_date: '2026-12-19'
---

# pdf-flow-server (비동기 PDF 변환 서버 · 구 `media-orchestrator`)

- **소개**: PDF 문서를 안전하게 검증·추출·구조화해 포터블 마크다운(`.pmd.md`)과 구조화 `JSON`·청크·품질 보고서로 변환하는 비동기 문서 변환·수집 서버입니다.
- **실측 · 특징**: 웹·큐·데이터베이스 무의존 순수 코어(`document-core`), 악성 PDF·`TarSlip` 차단, 오프라인 재현 번들(`doc-repro`), `pytest 93/93`, 변이 `86.07%`(`105/122`), 종합 커버리지 `85.38%` *(순수 분기 `72.85%`)*, `Vitest 11/11`, 월 `$10` 비용 가드레일.
- **웹 · API**: [라이브 웹](https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/) · [Swagger UI](https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/docs) · [OpenAPI 3.1 계약 (`contracts/openapi/`)](contracts/openapi/) · [카나리·A/B 배포 전략](docs/DEPLOYMENT_STRATEGY.md)
- **설계 · 운영 문서**: [아키텍처](docs/architecture/ARCHITECTURE_DECISIONS.md) · [데이터베이스 설계](docs/architecture/DATABASE_3NF_DESIGN.md) · [API 설계](docs/architecture/API_STANDARDS_AND_STRIDE.md) · [CI/CD·리뷰 가이드](docs/operations/CICD_AND_CODE_REVIEW_GUIDE.md) · [배포 가이드](docs/operations/DEPLOYMENT_AND_ONPREM_GUIDE.md) · [장애 런북](docs/operations/INCIDENT_RUNBOOK.md) · [보안 감사](docs/security/OWASP_SECURITY_AUDIT.md) · [기술 스택 추적](docs/tech-stack/README.md) · [전체 문서 (`docs/`)](docs/)
- **주간 실측 · 근거**: [표준 실측 리포트 (`VERIFICATION.md`)](docs/docsync/VERIFICATION.md) · [운영 리포트 (`OPS_REPORT.md`)](docs/ops-reports/OPS_REPORT.md) · [주간 리뷰 (`LATEST.md`)](docs/reviews/LATEST.md) · [참고 자료 (`references/MANIFEST.md`)](references/MANIFEST.md)

> **[저장소 명칭 및 무중단 인프라 안내]**
> 이 저장소는 기존 `coralstay/media-orchestrator`에서 실체(PDF 문서 변환 서버)에 맞게 **`coralstay/pdf-flow-server`**로 명칭을 변경했습니다. 실행 중인 `Google Cloud Platform` 프로젝트(`media-orchestrator-coralstay`), `Cloud Run` 서비스(`media-orchestrator-gateway`), 내부 Python 패키지 식별자는 무중단 운영을 위해 기존 인프라 ID를 유지하며, 향후 핵심 문서 변환 코어는 독립 규격·엔진 저장소(`pdf-flow-markdown`) 검증 완료 후 버전 고정 의존성으로 교체할 예정입니다.

[![검증 체계](docs/badges/verification.svg)](docs/docsync/VERIFICATION.md)
[![커버리지](docs/badges/coverage.svg)](docs/docsync/VERIFICATION.md)
[![변이 테스트](docs/badges/mutation.svg)](docs/docsync/VERIFICATION.md)

<!-- docsync:start id="verification.summary" -->
> **표준 문서일치 요약 (`docsync v2`)**: 종합 판정 **`PASS`** · `pytest 93/93` · 커버리지 `줄 88.55% / 분기 72.85% / 종합 85.38%` · 변이 `86.07% (105/122)` · `Vitest 11/11` — [표준 실측 리포트](docs/docsync/VERIFICATION.md) · [구 리포트 아카이브(`.legacy`)](docs/.legacy/README.md)
<!-- docsync:end id="verification.summary" -->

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
| **CI/CD · 보안 · 배포** | `GitHub Actions` (`ci.yml`, `security.yml`, `sonar.yml`, `cost.yml`, `deploy.yml`, `rollout-control.yml`, `canary-watchdog.yml`), `.gitlab-ci.yml`, `coralstay/canary-rollout-lab` 서버리스 카나리(`1% → 5% → 25% → 50%`)·`50:50` A/B 테스트 정지 창 + CNCF OpenFeature 피처 플래그([배포 전략 명세서](docs/DEPLOYMENT_STRATEGY.md)), `gitleaks`, `Ruff S (Bandit)`, `Trivy`, `Checkov`, `SonarQube`, `Infracost`, 온프레미스·폐쇄망 패키지(`deploy/onprem/`), `GPU CUDA/MIG/MPS/vLLM`(`deploy/gpu/`), `Google Cloud Platform Terraform`(`deploy/gcp/`) |

---

## 2. 디렉터리 구조

```text
pdf-flow-server/
├── contracts/          # 도메인 공통 Pydantic v2 계약, Protocol Buffers(.proto) 및 커밋된 OpenAPI 3.1 스펙
├── document-core/      # 웹·큐·DB 무의존 순수 문서 처리 코어 및 오프라인 doc-repro CLI
├── platform/           # PostgreSQL 11개 테이블(SQLAlchemy+Alembic), MinIO/GCS 스토리지, structlog/Prometheus
├── gateway-fastapi/    # 외부 HTTP API 게이트웨이 (/, /v1/documents/*, /v1/health, /readyz, /metrics)
├── worker-document/    # Celery 워커, 하위 프로세스 격리, 지수 백오프 재시도, 실패 재현 번들 생성
├── worker-image/       # [예약] 향후 이미지 도메인 워커 확장 슬롯
├── frontend/           # React 19 · TypeScript · Vite PDF 전용 업로드·미리보기 웹 화면
├── scripts/            # 비용 가드(cost_guard.py) · 실시간 단가(live_pricing.py) · 라이브 배포/고아 자원 점검(check_deploy_status.py) · 주간 운영/검증/리뷰 자동화
├── tests/              # L2 아키텍처 피트니스(Python판 ArchUnit), L4 계약, L5 통합, L6 E2E, 동시성 테스트
├── benchmarks/k6/      # 대량 문서 처리 지연·처리량 k6 부하 테스트 스크립트
├── deploy/
│   ├── edge/           # 온프레미스·자체 도메인용 Caddy 자동 HTTPS(Let's Encrypt) · HTTP/3 역방향 프록시
│   ├── observability/  # Prometheus 7대 이상탐지 알림 규칙 & Alertmanager 라우팅
│   ├── onprem/         # 폐쇄망 사전 점검(preflight), 오프라인 번들(bundle_airgap), 현장 검수(acceptance)
│   ├── gpu/            # vLLM 추론 서버 Docker Compose 및 NVIDIA MIG/MPS 자원 분할 도구
│   ├── k8s/            # Kubernetes Kustomize 배포 매니페스트 및 NetworkPolicy
│   ├── sonar/          # 로컬 SonarQube Community 품질 게이트 Compose 구성
│   └── gcp/            # Google Cloud Platform Terraform (managed 서버리스 / vm_compose + OIDC)
├── docs/
│   ├── DEPLOYMENT_STRATEGY.md # 서버리스 카나리 배포(1%->5%->25%->50%) 및 A/B 테스트·OpenFeature 결합 전략·1차 출처 검증 링크
│   ├── architecture/   # Python 9계층 테스트 학습 가이드, 포터블 마크다운 명세, 아키텍처 결정 기록
│   ├── operations/     # 로깅·관측성 가이드, 온프레미스·GPU·GCP 배포 가이드, 장애 대응 런북
│   └── security/       # OWASP Top 10 · API Security Top 10 · 공급망 보안 감사 리포트
├── infracost.yml       # Pull Request 클라우드 월 비용 추정 설정 (infracost-usage.yml 포함)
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

### 3.4 Google Cloud Platform 서버리스 운영 배포 전략 (Cloud Run v2 카나리 · A/B 결합 + 10달러 비용 게이트)

> 전체 설계 근거(1차 공식 출처 실시간 검증 링크 포함), 카나리·A/B 흐름, CNCF OpenFeature 피처 플래그 결합 규칙 및 직접 검증 명령은 **[`docs/DEPLOYMENT_STRATEGY.md`](docs/DEPLOYMENT_STRATEGY.md)**를 정본으로 삼습니다.

- **배포 전략 (서버리스 카나리 `1% → 5% → 25% → 50%` + `50:50` A/B 테스트 + OpenFeature 2계층)**:
  1. **공급망·사람 승인 게이트 선행**: `main` 병합 후 수동 실행([deploy.yml](.github/workflows/deploy.yml)) 시 `GitHub Environment: production` (`coralstay` 승인 필수)을 통과해야 하며, `Trivy 0-CVE` · `CycloneDX` 소프트웨어 자재 명세서 · 불변 `@sha256` 다이제스트 고정(`S14`) · `SLSA v1.0` 출처 증명을 거친 이미지만 배포합니다.
  2. **0% 사전 검수 → `99:1` 카나리 개방**: 고정된 `coralstay/canary-rollout-lab` 엔진이 `media-orchestrator-gateway` (`ingress: all`, `session_affinity: true`)에서 워밍업 3회 + 읽기 전용 합성 프로브 15건(`/v1/health`, `/readyz`, `/v1/capabilities` × 5라운드, `S01` 맹목 승격 차단) + Zero Trust 인증 포함 `acceptance_check.py`를 모두 통과한 뒤 **`99% stable : 1% canary`**를 개방하고 120초 집중 관찰합니다. 실패 시 `prev-stable=100%`로 자동 롤백(`S11`)합니다.
  3. **교차 리비전 상태 공유 (`S08`) · 고속 제어 · 30분 감시**: 카나리 중 신·구 리비전 간 작업 조회 404를 막기 위해 공유 `StoragePort` (`Google Cloud Storage`) 상태 폴백을 사용하며, [rollout-control.yml](.github/workflows/rollout-control.yml)으로 빌드 없이 10~20초 만에 `1% → 5% → 25% → 50%` 승격(`production` 승인) 또는 비상 롤백(`prev-stable=100%`)을 수행하고, [canary-watchdog.yml](.github/workflows/canary-watchdog.yml)이 30분마다 대조군(`stable`) 대비 이상을 감시해 자동 복구합니다.
  4. **`50:50` A/B 테스트 정지 창 + CNCF OpenFeature**: `50%` 도달 후 즉시 `promote`하지 않고 동일 시간 창에서 `K_REVISION` 기준으로 A(`stable`) vs B(`canary`) 지표를 비교하거나, 다중 요청·재방문 단위 고정 배정이 필요할 때 내장 CNCF OpenFeature 단조 `SHA-256` 비율 버킷팅(`media_platform.feature_flags`)을 사용해 실험 후 `promote (100%)` 또는 `rollback`을 결정합니다.
- **라이브 PDF 업로드 웹 UI**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/` (PDF 전용 업로드 · 포터블 마크다운 미리보기 · 4종 산출물 및 실패 번들 다운로드, 추가 클라우드 비용 0원)
- **대화형 Swagger API 문서**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/docs` (`asia-northeast3`, 전용 프로젝트 `media-orchestrator-coralstay`)
- **프로토콜 및 보안**: 앞단 Google Frontend `HTTP/2` · `HTTP/3(Alt-Svc)`, Google Trust Services 공인 `X.509` 인증서, `HTTP`→`302`→`HTTPS` 자동 전환, `Strict-Transport-Security`(RFC 6797), Secret Manager 기반 Zero Trust 역할 분리 인증(`MEDIA_ORCH_AUTH_MODE=required`, `client` vs `admin` API 키 · `/metrics` 관리자 인증 필수), 업로드 본문 사전 차단 미들웨어(Cloud Run `30 MiB` 상한), 악성 PDF 검사 우회 차단(`403`), 분당 60회 슬라이딩 윈도우 요청 속도 제한(`429 Too Many Requests` · RFC 9457)
- **최소 권한 인프라 및 자동 롤백**: Cloud Run 런타임 서비스 계정(`media-orchestrator-run`)과 GitHub Actions 배포자 서비스 계정(`media-orchestrator-deploy`) 분리, GCS 현행(90일)·구버전(30일) 자동 삭제, `deploy.yml`·`canary-watchdog.yml`·`rollout-control.yml` 3중 자동·수동 `prev-stable` 롤백
- **운영 모드 경계(비용 제약에 따른 의도된 차이)**:
  - **Cloud Run 월 10달러 서버리스 모드(`managed`)**: 산출물·원본 PDF와 카나리 교차 리비전 상태 폴백(`S08`)은 `Google Cloud Storage`에 저장되며, 작업 메타데이터는 추가 DB 고정비($10 초과)를 피하기 위해 컨테이너 내부 임시 SQLite(`/tmp/media_orch.db`)와 동시성 제한·좀비 회수·재시도 루프 포함 인라인 서브프로세스를 사용합니다(유휴 스케일 0 전환 시 로컬 작업 상태 이력은 초기화됨).
  - **온프레미스 · 가상머신 전체 스택(`docker-compose.yml` / `vm_compose`)**: `PostgreSQL 17` + `RabbitMQ 4` + `Redis 7` + `Celery`(Beat 좀비 회수·보존 정리 + `:9100/metrics`) + `MinIO` 영구 비동기 아키텍처로 동작합니다.
- **3계층 월 10달러 비용 게이트**:
  1. Cloud Run 물리 상한(`min_instance_count=0`, `max_instance_count=1`, `cpu=1`, `memory=1Gi`, `cpu_idle=true`) — 유휴 시 컴퓨팅 비용 0원
  2. Google Cloud Billing Budget `14,000 KRW`(약 10달러, 50/80/100% 실지출 · 100% 예측 경보)
  3. Pull Request `Infracost` 월간 상한 `$10 USD` + `make pricing` 실시간 Google Cloud Billing Catalog 서울 리전 단가 및 문서당 단위 원가 시뮬레이션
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

## 4. 4대 영역 전수 검증 체계 및 AI 시대 고도화 과제

저장소의 실무 품질을 지속 검증하기 위해 전체 시스템을 아래 **4개 감사·검증 영역**으로 나누어 점검하며, AI 시대 문서 처리 플랫폼으로 확장하기 위한 **4대 고도화 과제**를 관리합니다.

### 4.1 4대 영역 전수조사 기준 및 점검 항목

| 영역 | 점검 대상 | 핵심 검증 기준 및 관리 항목 |
| :--- | :--- | :--- |
| **1. 코드 · 테스트 · 데이터베이스 마이그레이션** | `contracts/`, `document-core/`, `platform/`, `gateway-fastapi/`, `worker-document/`, `tests/` | 순수 코어 경계(`ARCH-01`), 큐 발행·상태 전이 경쟁 조건 제거, Alembic ↔ SQLAlchemy 11개 테이블·인덱스 일치, 비동기·동시성 결함, 변이 테스트(100%), 한글(NFC/NFD)·홀수 코드 펜스·악성 PDF 방어, DB 엔진 해제 및 리소스 누수 차단 |
| **2. 프론트엔드 · API 계약** | `frontend/`, `contracts/openapi/`, `contracts/proto/` | PDF 전용 클라이언트·서버 이중 검증(`30 MiB` 상한 정렬), 드롭존 버블링 차단, 준비 상태 3단계 배지, 조건부 폴링(`ETag`/`304`/`429 Retry-After`)·`AbortController` 경합 제어, OpenAPI 3.1 · RFC 9457 · Protocol Buffers 계약 일치 |
| **3. 인프라 · 관측성 · 워크플로 · 스크립트** | `Dockerfile`, `docker-compose.yml`, `deploy/`, `.github/workflows/`, `infracost*.yml`, `scripts/` | Cloud Run 런타임/배포자 서비스 계정 분리·`$10` 3계층 게이트·자동 롤백, GCS 구버전 자동 정리, Kubernetes 프로브·종료 유예(240초)·비밀 계약, Prometheus 게이트웨이(`:8000`)·워커(`:9100`) 양측 수집과 7대 알림 실동작, `uv.lock` 고정 빌드 및 `cost_guard` Fail-Closed |
| **4. 보안 · 의존성 · 문서 · 라이브 엔드포인트** | `pyproject.toml`, `uv.lock`, `frontend/package-lock.json`, `README.md`, `docs/`, 라이브 Cloud Run URL | Zero Trust 역할 분리(`client` vs `admin`) 및 `/metrics` 관리자 인증·`/readyz` 캐시 보호, ASGI 본문 크기 사전 차단·속도 제한 우회 차단·악성 PDF 정책 강제, `gitleaks`·`Trivy`·`npm audit` 취약점 0건, HTTPS·`X.509` 인증서·`Strict-Transport-Security` 실측, 운영 문서와 실제 코드·환경변수 1:1 정합성 |

### 4.2 AI 시대 실무 고도화 4대 과제 (Roadmap)

1. **골든 PDF 회귀 평가 하네스 (`Evaluation Benchmark Suite`)**: 다단 논문·복잡한 표·코드 블록·수식·한글 문서 등 실제 기준 PDF 5~10종을 고정 데이터셋으로 두고, 품질 규칙(`R1~R9`) 통과율·읽기 순서 보존율·문자 손실률·페이지당 지연 시간을 정량 비교하는 자동 평가 게이트 구축.
2. **실제 시각 언어 모델(Vision-Language Model) 1회 실측 리포트**: 모의 클라이언트(`MockVlmClient`) 외에 실제 `vLLM` 또는 외부 시각 언어 모델 API로 샘플 문서를 실행해 페이지당 p95 지연 시간·토큰 비용·2단계 에스컬레이션 발동률을 실측 문서화.
3. **Model Context Protocol (모델 컨텍스트 프로토콜, MCP) 서버 어댑터**: 사람용 웹 화면(`/`)뿐 아니라 코딩·리서치 AI 에이전트가 직접 PDF 변환(`convert_pdf_to_pmd`)과 품질 보고서 조회 도구를 호출할 수 있는 경량 MCP 진입점 제공.
4. **핵심 모듈 직접 타이핑 및 장애 재현 체화**: [학습 순서 가이드](docs/LEARNING_TYPING_GUIDE.md)에 따라 계약·코어·게이트웨이·워커·인프라 핵심 코드를 직접 구현·검증하고, `doc-repro` 실패 번들 재현과 동시성·보안 장애 대응 절차를 숙달.

---

## 5. 학습 및 운영 문서 지도

| 문서 | 내용 |
| :--- | :--- |
| [배포 전략 — 서버리스 카나리 배포 및 A/B 테스트 결합 명세 (`DEPLOYMENT_STRATEGY.md`)](docs/DEPLOYMENT_STRATEGY.md) | 카나리·A/B 결합 1차 공식 출처 검증 링크, Cloud Run 카나리(`1% → 5% → 25% → 50%`), `50:50` A/B 판정 창, CNCF OpenFeature 피처 플래그, `production` 승인 게이트 및 10~20초 롤백 전략 정본 |
| [손으로 타이핑하며 배우는 코드 학습 순서 가이드](docs/LEARNING_TYPING_GUIDE.md) | 의존성 0인 계약·코어부터 게이트웨이·워커·인프라까지 단계별 타이핑 순서와 검증 명령 |
| [Python 9계층 테스트 & 아키텍처 피트니스 학습 가이드](docs/architecture/PYTHON_TESTING_AND_ARCHITECTURE_FITNESS.md) | Java(`JUnit`·`ArchUnit`·`Testcontainers`·`PIT`·`JaCoCo`) ↔ Python 9계층 테스트 설계 이유와 적용 기준 |
| [API 표준(`HTTP/1.1·2·3`·`REST`·`Protobuf·gRPC`) & `STRIDE` 위협 모델](docs/architecture/API_STANDARDS_AND_STRIDE.md) | IETF RFC 9110~9114·9457·8288, 리처드슨 Level 3, 제로 트러스트 인증 분리, `DocumentEngineService` gRPC 및 STRIDE 방어표 |
| [데이터베이스 제3정규형(`3NF`) 설계 명세서](docs/architecture/DATABASE_3NF_DESIGN.md) | 1NF→2NF→3NF 정규화 11개 테이블 ERD(감사 로그·분산 잠금 포함), 이행 종속 제거 및 `etag_version` 낙관적 동시성 제어 |
| [포터블 마크다운(`.pmd.md`) 규격 명세서](docs/architecture/PORTABLE_MARKDOWN_SPEC.md) | `pmd.v1` 프론트매터, 6대 이식성 불변식, 동반 4종 산출물 계약 |
| [아키텍처 결정 기록 (ADR)](docs/architecture/ARCHITECTURE_DECISIONS.md) | 7가지 핵심 설계 결정(`Why · How · Verify · Limit`) |
| [로깅 · 관측성 · 이상 탐지 가이드](docs/operations/LOGGING_AND_OBSERVABILITY.md) | 구조화 JSON 로그 스키마, `Prometheus` 7대 이상·보안 알림 규칙 |
| [온프레미스 · 폐쇄망 · GPU · GCP 배포 가이드](docs/operations/DEPLOYMENT_AND_ONPREM_GUIDE.md) | 현장 설치 패키지 제작·검수, `CUDA/MIG/MPS/vLLM` 자원 분할, `GCP Terraform` 배포 |
| [실무 10대 장애 유형 및 방어 코드 매트릭스](docs/operations/PRODUCTION_FAILURE_DEFENSES.md) | 좀비 작업 회수·ShedLock 분산 잠금·CleanupBudget·vLLM 회로 차단기·PDF 폭탄·로그 비밀 마스킹·관리자 감사 로그 |
| [운영 장애 대응 런북](docs/operations/INCIDENT_RUNBOOK.md) | 실패율 급등·DLQ 적체·지연·메모리 폭주·vLLM 과부하·보안 공격 급증 대응 절차 |
| [지속적 통합·배포 및 주간 코드 리뷰 운영 가이드](docs/operations/CICD_AND_CODE_REVIEW_GUIDE.md) | `GitHub Actions` 워크플로(`ci` · `security` · `cost` · `drift-check` · `deploy` · `canary-watchdog` 등), `.gitlab-ci.yml`, `Dependabot`, 매주 월요일 기계 실측 리포트·서비스 운영 리포트 및 개인 구독 기반 `GitHub Copilot` 증분 코드 리뷰([`docs/reviews/`](docs/reviews/README.md)) 동작·설정 안내 |
| [적용 도구 및 명령줄 인터페이스(CLI) 인벤토리](docs/operations/APPLIED_TOOLS_AND_CLI_INVENTORY.md) | `terraform` (`test`·`drift-check`) · `tflint` · `checkov` · `trivy` · `infracost` · `kubeconform` · `gitleaks` · `ruff` · `actionlint` · `source-header` 등 적용 도구 전체 목록, 실행 위치, 로컬 재검증 명령 모음 및 미적용 도구 사유 |
| [기술 스택 · 공식 문서 · 오픈소스 원리 추적 허브 (`docs/tech-stack/`)](docs/tech-stack/README.md) | Python 코어·데이터·스토리지·프론트엔드·인프라·지속적 통합·지속적 배포·관측성 `47종` 기술의 **우리 코드 → 공식 문서 세부 절 → 오픈소스 구현 원리 고정 퍼머링크** 4단 추적 지도 및 [`catalog.json`](docs/tech-stack/catalog.json) 자동 검증 |
| [표준 기계 실측 검증 리포트 (`docsync v1`)](docs/docsync/VERIFICATION.md) | `docsync` 단일 사실 원장([`facts.v1.json`](docs/docsync/facts.v1.json)) 기반 통일 포맷 실측 리포트 및 [구 리포트 아카이브(`.legacy`)](docs/.legacy/README.md) |
| [주간 서비스 운영 기계 실측 리포트 (`OPS_REPORT.md`)](docs/ops-reports/OPS_REPORT.md) | 라이브 가용성·`TLS` 인증서 만료·보안 헤더·서울 리전 실시간 단가·의존성 공급망·주간 활동 원시 JSON 및 `SHA-256` 무결성 대조 |
| [주간 GitHub Copilot 코드 리뷰 (`LATEST.md`)](docs/reviews/LATEST.md) | 매주 월요일 증분 변경분 읽기 전용 코드 리뷰 누적 인덱스 ([안내](docs/reviews/README.md)) |
| [OWASP 보안 감사 및 공급망 통제 리포트](docs/security/OWASP_SECURITY_AUDIT.md) | OWASP Top 10 · API Security Top 10 · 제로 트러스트 인증 · 악성 PDF 방어 · Trivy/SBOM/SLSA 감사 매트릭스 |
| [기계 생성 실측 검증 리포트 (12종 도구 원시 출력)](docs/reports/VERIFICATION_REPORT.md) | `pytest`(JUnit XML)·`coverage.py`(JSON)·`mut-audit`(AST 변이)·`Ruff`·`gitleaks`·`Trivy`·`kubeconform`·`Terraform test`·`오프라인 $10 비용 가드레일`·`actionlint`·`source-header`·`Vitest` 원시 리포트 및 `SHA-256` 무결성 대조 |
| [참고 도서·공식 문서 목록](references/MANIFEST.md) | 설계에 반영한 도서 44종, 공식 문서 35종, 오픈소스 34종 카탈로그 |

## 라이선스 및 출처 고지

- 라이선스: `AGPL-3.0-only` ([`LICENSE`](./LICENSE))
- 이식 출처 및 오픈소스 고지: [`THIRD_PARTY_NOTICES.md`](./THIRD_PARTY_NOTICES.md)
