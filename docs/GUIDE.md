---
title: pdf-flow-server-guide
description: pdf-flow-server Google Cloud Platform 서버리스 카나리·A/B 운영 배포, 라이브 검수 절차, 4대 영역 전수 검증 기준, AI 시대 고도화 과제 및 상세 스택·디렉터리 참고 가이드
authors: [coralstay, ai-antigravity]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# pdf-flow-server 운영 · 검증 · 고도화 상세 가이드

<!-- [왜] 루트 README.md를 표준 5단 요약·5절·220줄 이하로 간결하게 유지하면서, Google Cloud Platform 서버리스 카나리·A/B 운영 상세, 3계층 월 10달러 비용 가드레일, 라이브 검수 명령, 4대 영역 전수 검증 기준, AI 시대 고도화 과제를 무손실로 보존하기 위해 작성한다. -->
<!-- [동작] README.md에서 분리한 클라우드 운영 전략, 라이브 엔드포인트 검수 절차, 4대 영역 감사 표, 4대 고도화 과제, 전체 기술 스택 및 디렉터리 세부 주석을 단일 참고 문서로 제공한다. -->
<!-- [확인] ~/githubs/bin/docsync check . --strict(상대 링크·표 검증) 및 ~/githubs/bin/source-header lint --strict docs/GUIDE.md로 문서 정합성을 검증한다. -->
<!-- [한계] 카나리·A/B 1차 공식 출처 검증 링크와 세부 트래픽 분할 규칙은 docs/DEPLOYMENT_STRATEGY.md에, 온프레미스·GPU·Terraform 설치 절차는 docs/operations/DEPLOYMENT_AND_ONPREM_GUIDE.md에 위임한다. -->

> 상위 대문: [`README.md`](../README.md) · 카나리·A/B 설계 정본: [`docs/DEPLOYMENT_STRATEGY.md`](DEPLOYMENT_STRATEGY.md)

---

## 1. Google Cloud Platform 서버리스 운영 배포 전략 및 라이브 검수

> 전체 설계 근거(1차 공식 출처 실시간 검증 링크 포함), 카나리·A/B 흐름, Cloud Native Computing Foundation (클라우드 네이티브 컴퓨팅 재단) OpenFeature 피처 플래그 결합 규칙 및 직접 검증 명령은 **[`docs/DEPLOYMENT_STRATEGY.md`](DEPLOYMENT_STRATEGY.md)**를 정본으로 삼습니다.

### 1.1 서버리스 카나리(`1% → 5% → 25% → 50%`) · `50:50` A/B 테스트 · OpenFeature 2계층 전략

1. **공급망 · 사람 승인 게이트 선행**: `main` 병합 후 수동 실행([`deploy.yml`](../.github/workflows/deploy.yml)) 시 `GitHub Environment: production` (`coralstay` 승인 필수)을 통과해야 하며, `Trivy 0-CVE` · `CycloneDX` 소프트웨어 자재 명세서 · 불변 `@sha256` 다이제스트 고정(`S14`) · `SLSA v1.0` 출처 증명을 거친 이미지만 배포합니다.
2. **0% 사전 검수 → `99:1` 카나리 개방**: 고정된 `coralstay/canary-rollout-lab` 엔진이 `media-orchestrator-gateway` (`ingress: all`, `session_affinity: true`)에서 워밍업 3회 + 읽기 전용 합성 프로브 15건(`/v1/health`, `/readyz`, `/v1/capabilities` × 5라운드, `S01` 맹목 승격 차단) + 제로 트러스트 인증 포함 `acceptance_check.py`를 모두 통과한 뒤 **`99% stable : 1% canary`**를 개방하고 120초 집중 관찰합니다. 실패 시 `prev-stable=100%`로 자동 롤백(`S11`)합니다.
3. **교차 리비전 상태 공유 (`S08`) · 고속 제어 · 30분 감시**: 카나리 중 신·구 리비전 간 작업 조회 404를 막기 위해 공유 `StoragePort` (`Google Cloud Storage`) 상태 폴백을 사용하며, [`rollout-control.yml`](../.github/workflows/rollout-control.yml)으로 빌드 없이 10~20초 만에 `1% → 5% → 25% → 50%` 승격(`production` 승인) 또는 비상 롤백(`prev-stable=100%`)을 수행하고, [`canary-watchdog.yml`](../.github/workflows/canary-watchdog.yml)이 30분마다 대조군(`stable`) 대비 이상을 감시해 자동 복구합니다.
4. **`50:50` A/B 테스트 정지 창 + OpenFeature**: `50%` 도달 후 즉시 `promote`하지 않고 동일 시간 창에서 `K_REVISION` 기준으로 A(`stable`) 대 B(`canary`) 지표를 비교하거나, 다중 요청·재방문 단위 고정 배정이 필요할 때 내장 OpenFeature 단조 `SHA-256` 비율 버킷팅(`media_platform.feature_flags`)을 사용해 실험 후 `promote (100%)` 또는 `rollback`을 결정합니다.

### 1.2 라이브 엔드포인트 · 보안 · 최소 권한 인프라

- **라이브 PDF 업로드 웹 화면**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/` (PDF 전용 업로드 · 포터블 마크다운 미리보기 · 4종 산출물 및 실패 번들 다운로드, 추가 클라우드 비용 0원)
- **대화형 Swagger API 문서**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/docs` (`asia-northeast3`, 전용 프로젝트 `media-orchestrator-coralstay`)
- **프로토콜 및 보안**: 앞단 Google Frontend `HTTP/2` · `HTTP/3(Alt-Svc)`, Google Trust Services 공인 `X.509` 인증서, `HTTP` → `302` → `HTTPS` 자동 전환, `Strict-Transport-Security`(RFC 6797), Secret Manager 기반 제로 트러스트 역할 분리 인증(`MEDIA_ORCH_AUTH_MODE=required`, `client` 대 `admin` API 키 · `/metrics` 관리자 인증 필수), 업로드 본문 사전 차단 미들웨어(Cloud Run `30 MiB` 상한), 악성 PDF 검사 우회 차단(`403`), 분당 60회 슬라이딩 윈도우 요청 속도 제한(`429 Too Many Requests` · RFC 9457)
- **최소 권한 인프라 및 자동 롤백**: Cloud Run 런타임 서비스 계정(`media-orchestrator-run`)과 GitHub Actions 배포자 서비스 계정(`media-orchestrator-deploy`) 분리, `Google Cloud Storage` 현행(90일)·구버전(30일) 자동 삭제, `deploy.yml` · `canary-watchdog.yml` · `rollout-control.yml` 3중 자동·수동 `prev-stable` 롤백
- **인프라 및 공급망**: 원격 버전 관리 Terraform 상태(`gs://media-orchestrator-coralstay-tfstate`), GitHub Actions OpenID Connect 무키 인증, `Trivy 0-CVE` 게이트, `CycloneDX` 소프트웨어 자재 명세서, `SLSA v1.0` 빌드 출처 증명, `Dependabot` 주간 패치

### 1.3 운영 모드 경계 및 3계층 월 10달러 비용 게이트

- **운영 모드 경계(비용 제약에 따른 의도된 차이)**:
  - **Cloud Run 월 10달러 서버리스 모드(`managed`)**: 산출물·원본 PDF와 카나리 교차 리비전 상태 폴백(`S08`)은 `Google Cloud Storage`에 저장되며, 작업 메타데이터는 추가 데이터베이스 고정비(월 10달러 초과)를 피하기 위해 컨테이너 내부 임시 SQLite(`/tmp/media_orch.db`)와 동시성 제한·좀비 회수·재시도 루프 포함 인라인 서브프로세스를 사용합니다(유휴 스케일 0 전환 시 로컬 작업 상태 이력은 초기화됨).
  - **온프레미스 · 가상머신 전체 스택(`docker-compose.yml` / `vm_compose`)**: `PostgreSQL 17` + `RabbitMQ 4` + `Redis 7` + `Celery`(Beat 좀비 회수·보존 정리 + `:9100/metrics`) + `MinIO` 영구 비동기 아키텍처로 동작합니다.
- **3계층 월 10달러 비용 게이트**:
  1. Cloud Run 물리 상한(`min_instance_count=0`, `max_instance_count=1`, `cpu=1`, `memory=1Gi`, `cpu_idle=true`) — 유휴 시 컴퓨팅 비용 0원
  2. Google Cloud Billing Budget `14,000 KRW`(약 10달러, 50/80/100% 실지출 · 100% 예측 경보)
  3. Pull Request `Infracost` 월간 상한 `$10 USD` + `make pricing` 실시간 Google Cloud Billing Catalog 서울 리전 단가 및 문서당 단위 원가 시뮬레이션

### 1.4 라이브 엔드포인트 검수 명령

```bash
# 공개 상태 점검 (익명 허용)
curl -fsS https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/v1/health
curl -fsS https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/readyz

# 제로 트러스트 인증 포함 라이브 검수(익명 401 차단 + 정상 PDF->.pmd.md + 악성 PDF 차단 + 실패 번들)
CLIENT_KEY="$(gcloud secrets versions access latest --secret=media-orchestrator-client-api-key --project=media-orchestrator-coralstay)"
MEDIA_ORCH_ACCEPTANCE_API_KEY="${CLIENT_KEY}" \
  python3 deploy/onprem/acceptance_check.py \
  --url https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app
```

---

## 2. 4대 영역 전수 검증 체계

저장소의 실무 품질을 지속 검증하기 위해 전체 시스템을 아래 **4개 감사·검증 영역**으로 나누어 점검합니다.

| 영역 | 점검 대상 | 핵심 검증 기준 및 관리 항목 |
| :--- | :--- | :--- |
| **1. 코드 · 테스트 · 데이터베이스 마이그레이션** | `contracts/`, `document-core/`, `platform/`, `gateway-fastapi/`, `worker-document/`, `tests/` | 순수 코어 경계(`ARCH-01`), 큐 발행·상태 전이 경쟁 조건 제거, Alembic ↔ SQLAlchemy 11개 테이블·인덱스 일치, 비동기·동시성 결함, 변이 테스트, 한글(NFC/NFD)·홀수 코드 펜스·악성 PDF 방어, 데이터베이스 엔진 해제 및 리소스 누수 차단 |
| **2. 프론트엔드 · API 계약** | `frontend/`, `contracts/openapi/`, `contracts/proto/` | PDF 전용 클라이언트·서버 이중 검증(`30 MiB` 상한 정렬), 드롭존 버블링 차단, 준비 상태 3단계 배지, 조건부 폴링(`ETag`/`304`/`429 Retry-After`)·`AbortController` 경합 제어, OpenAPI 3.1 · RFC 9457 · Protocol Buffers 계약 일치 |
| **3. 인프라 · 관측성 · 워크플로 · 스크립트** | `Dockerfile`, `docker-compose.yml`, `deploy/`, `.github/workflows/`, `infracost*.yml`, `scripts/` | Cloud Run 런타임/배포자 서비스 계정 분리·`$10` 3계층 게이트·자동 롤백, Google Cloud Storage 구버전 자동 정리, Kubernetes 프로브·종료 유예(240초)·비밀 계약, Prometheus 게이트웨이(`:8000`)·워커(`:9100`) 양측 수집과 7대 알림 실동작, `uv.lock` 고정 빌드 및 `cost_guard` 실패 닫힘(Fail-Closed) |
| **4. 보안 · 의존성 · 문서 · 라이브 엔드포인트** | `pyproject.toml`, `uv.lock`, `frontend/package-lock.json`, `README.md`, `docs/`, 라이브 Cloud Run 주소 | 제로 트러스트 역할 분리(`client` 대 `admin`) 및 `/metrics` 관리자 인증·`/readyz` 캐시 보호, ASGI 본문 크기 사전 차단·속도 제한 우회 차단·악성 PDF 정책 강제, `gitleaks`·`Trivy`·`npm audit` 취약점 0건, HTTPS·`X.509` 인증서·`Strict-Transport-Security` 실측, 운영 문서와 실제 코드·환경변수 1:1 정합성 |

---

## 3. AI 시대 실무 고도화 4대 과제

1. **골든 PDF 회귀 평가 하네스 (`Evaluation Benchmark Suite`)**: 다단 논문·복잡한 표·코드 블록·수식·한글 문서 등 실제 기준 PDF 5~10종을 고정 데이터셋으로 두고, 품질 규칙(`R1~R9`) 통과율·읽기 순서 보존율·문자 손실률·페이지당 지연 시간을 정량 비교하는 자동 평가 게이트 구축.
2. **실제 시각 언어 모델(Vision-Language Model) 1회 실측 리포트**: 모의 클라이언트(`MockVlmClient`) 외에 실제 `vLLM` 또는 외부 시각 언어 모델 API로 샘플 문서를 실행해 페이지당 p95 지연 시간·토큰 비용·2단계 에스컬레이션 발동률을 실측 문서화.
3. **Model Context Protocol (모델 컨텍스트 프로토콜) 서버 어댑터**: 사람용 웹 화면(`/`)뿐 아니라 코딩·리서치 AI 에이전트가 직접 PDF 변환(`convert_pdf_to_pmd`)과 품질 보고서 조회 도구를 호출할 수 있는 경량 진입점 제공.
4. **핵심 모듈 직접 타이핑 및 장애 재현 체화**: [학습 순서 가이드](LEARNING_TYPING_GUIDE.md)에 따라 계약·코어·게이트웨이·워커·인프라 핵심 코드를 직접 구현·검증하고, `doc-repro` 실패 번들 재현과 동시성·보안 장애 대응 절차를 숙달.

---

## 4. 상세 기술 스택 및 하위 디렉터리 참고

### 4.1 전체 기술 스택 상세

| 영역 | 구성 요소 |
| :--- | :--- |
| **언어 · 웹 게이트웨이** | `Python 3.14`, `FastAPI`, `Uvicorn`, `Pydantic v2`, `Idempotency-Key`, 용량 상한(`413`), 보안 응답 헤더 |
| **비동기 큐 · 캐시 · 데이터베이스** | `Celery`, `RabbitMQ` (명시적 `Dead Letter Exchange` / `Dead Letter Queue`), `Redis` (결과 백엔드 + `vLLM` 동시성 세마포어), `PostgreSQL 17` + `SQLAlchemy 2.0` + `Alembic` + `psycopg 3` |
| **문서 코어 · 추론** | `document-core` (웹·큐·데이터베이스 무의존), `PyMuPDF`, `pypdf`, `vLLM` OpenAI 호환 멀티모달 클라이언트, `Gemini` / `Mock` 백엔드, 2단계 전사 파이프라인, 품질 규칙 `R1~R9`, `TarSlip` 안전 `repro_bundle.tar.gz` + `doc-repro` 명령줄 인터페이스 |
| **스토리지** | `StoragePort` 추상화 — 온프레미스 `MinIO`, 클라우드 `Google Cloud Storage`, 테스트용 `LocalFilesystemStorage` |
| **1차 표준 산출물** | **포터블 마크다운 (`document.pmd.md`, `pmd.v1`)** + 동반 3종 (`document.json`, `chunks.jsonl`, `report.json`) |
| **관측성 · 이상 탐지** | `structlog` 구조화 JSON 로그, `OpenTelemetry` 추적, `Prometheus` + 7대 이상·보안 알림 규칙 + `Alertmanager`, `k6` 부하 벤치마크 |
| **지속적 통합·배포 · 보안 · 배포** | `GitHub Actions` (`ci.yml`, `security.yml`, `sonar.yml`, `cost.yml`, `deploy.yml`, `rollout-control.yml`, `canary-watchdog.yml`), `.gitlab-ci.yml`, `coralstay/canary-rollout-lab` 서버리스 카나리(`1% → 5% → 25% → 50%`)·`50:50` A/B 테스트 정지 창 + OpenFeature 피처 플래그([`DEPLOYMENT_STRATEGY.md`](DEPLOYMENT_STRATEGY.md)), `gitleaks`, `Ruff S (Bandit)`, `Trivy`, `Checkov`, `SonarQube`, `Infracost`, 온프레미스·폐쇄망 패키지(`deploy/onprem/`), `GPU CUDA/MIG/MPS/vLLM`(`deploy/gpu/`), `Google Cloud Platform Terraform`(`deploy/gcp/`) |

### 4.2 `deploy/` 및 `docs/` 세부 구성

```text
deploy/
├── edge/               # 온프레미스·자체 도메인용 Caddy 자동 HTTPS(Let's Encrypt) · HTTP/3 역방향 프록시
├── observability/      # Prometheus 7대 이상탐지 알림 규칙 & Alertmanager 라우팅
├── onprem/             # 폐쇄망 사전 점검(preflight), 오프라인 번들(bundle_airgap), 현장 검수(acceptance)
├── gpu/                # vLLM 추론 서버 Docker Compose 및 NVIDIA MIG/MPS 자원 분할 도구
├── k8s/                # Kubernetes Kustomize 배포 매니페스트 및 NetworkPolicy
├── sonar/              # 로컬 SonarQube Community 품질 게이트 Compose 구성
└── gcp/                # Google Cloud Platform Terraform (managed 서버리스 / vm_compose + OpenID Connect)

docs/
├── GUIDE.md            # 본 상세 운영·검증·고도화 가이드
├── DEPLOYMENT_STRATEGY.md # 서버리스 카나리 배포(1%->5%->25%->50%) 및 A/B 테스트·OpenFeature 결합 정본
├── LEARNING_TYPING_GUIDE.md # 손으로 타이핑하며 배우는 코드 학습 순서 가이드
├── architecture/       # Python 9계층 테스트 가이드, 포터블 마크다운 명세, API/STRIDE, 3NF 설계, 아키텍처 결정 기록
├── operations/         # 로깅·관측성, 온프레미스·GPU·GCP 배포, 10대 장애 방어, 장애 런북, CI/CD·리뷰, 적용 도구 목록
├── security/           # OWASP Top 10 · API Security Top 10 · 공급망 보안 감사 리포트
├── tech-stack/         # 47종 기술 스택 코드 → 공식 문서 → 오픈소스 원리 추적 허브
├── docsync/            # docsync v2 사실 원장(facts.v1.json) · 증거 매니페스트 · 표준 검증 리포트
├── ops-reports/        # 주간 서비스 운영 기계 실측 리포트
├── reports/            # 12종 도구 원시 산출물 기반 기계 생성 검증 리포트
└── reviews/            # 주간 GitHub Copilot 증분 코드 리뷰 인덱스
```
