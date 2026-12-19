---
title: pdf-flow-server
description: 비동기 PDF → 포터블 마크다운 변환 서버(구 media-orchestrator) — 순수 문서 처리 코어, FastAPI 게이트웨이, Celery·RabbitMQ·Redis·PostgreSQL 비동기 파이프라인, 포터블 마크다운(.pmd.md), 9계층 테스트 및 온프레미스·GPU·GCP 배포 저장소
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-08'
updated_date: '2026-12-19'
---

# pdf-flow-server

- **소개**: PDF 문서를 안전하게 검증·추출·구조화해 포터블 마크다운(`.pmd.md`)과 구조화 `JSON`·청크·품질 보고서로 변환하는 비동기 문서 변환·수집 서버(구 `media-orchestrator`)입니다.
- **실측 · 특징**: 웹·큐·데이터베이스 무의존 순수 코어(`document-core`), 악성 PDF·`TarSlip` 차단, 오프라인 재현 번들(`doc-repro`), `pytest 93/93`, 변이 `86.07%`(`105/122`), 종합 커버리지 `85.38%` *(순수 분기 `72.85%`)*, `Vitest 11/11`, 월 `$10` 비용 가드레일.
- **웹 · API**: [라이브 웹](https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/) · [Swagger UI](https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app/docs) · [OpenAPI 3.1 계약 (`contracts/openapi/`)](contracts/openapi/) · [카나리·A/B 배포 전략](docs/DEPLOYMENT_STRATEGY.md)
- **설계 · 운영 문서**: [상세 운영·검증 가이드 (`GUIDE.md`)](docs/GUIDE.md) · [아키텍처](docs/architecture/ARCHITECTURE_DECISIONS.md) · [데이터베이스 설계](docs/architecture/DATABASE_3NF_DESIGN.md) · [API 설계](docs/architecture/API_STANDARDS_AND_STRIDE.md) · [CI/CD·리뷰 가이드](docs/operations/CICD_AND_CODE_REVIEW_GUIDE.md) · [배포 가이드](docs/operations/DEPLOYMENT_AND_ONPREM_GUIDE.md) · [장애 런북](docs/operations/INCIDENT_RUNBOOK.md) · [보안 감사](docs/security/OWASP_SECURITY_AUDIT.md) · [기술 스택 추적](docs/tech-stack/README.md) · [전체 문서 (`docs/`)](docs/)
- **주간 실측 · 근거**: [표준 실측 리포트 (`VERIFICATION.md`)](docs/docsync/VERIFICATION.md) · [운영 리포트 (`OPS_REPORT.md`)](docs/ops-reports/OPS_REPORT.md) · [주간 리뷰 (`LATEST.md`)](docs/reviews/LATEST.md) · [참고 자료 (`references/MANIFEST.md`)](references/MANIFEST.md)

> **[저장소 명칭 및 무중단 인프라 안내]**
> 이 저장소는 기존 `coralstay/media-orchestrator`에서 실체(PDF 문서 변환 서버)에 맞게 **`coralstay/pdf-flow-server`**로 명칭을 변경했습니다. 실행 중인 `Google Cloud Platform` 프로젝트(`media-orchestrator-coralstay`), `Cloud Run` 서비스(`media-orchestrator-gateway`), 내부 Python 패키지 식별자는 무중단 운영을 위해 기존 인프라 식별자를 유지하며, 향후 핵심 문서 변환 코어는 독립 규격·엔진 저장소(`pdf-flow-markdown`) 검증 완료 후 버전 고정 의존성으로 교체할 예정입니다.

[![검증 체계](docs/badges/verification.svg)](docs/docsync/VERIFICATION.md)
[![커버리지](docs/badges/coverage.svg)](docs/docsync/VERIFICATION.md)
[![변이 테스트](docs/badges/mutation.svg)](docs/docsync/VERIFICATION.md)

<!-- docsync:start id="verification.summary" -->
> **표준 문서일치 요약 (`docsync v2`)**: 종합 판정 **`PASS`** · `pytest 93/93` · 커버리지 `줄 88.55% / 분기 72.85% / 종합 85.38%` · 변이 `86.07% (105/122)` · `Vitest 11/11` — [표준 실측 리포트](docs/docsync/VERIFICATION.md) · [구 리포트 아카이브(`.legacy`)](docs/.legacy/README.md)
<!-- docsync:end id="verification.summary" -->

---

## 1. 핵심 구조

도메인 분리형 구조(`Option A`: 공유 HTTP 게이트웨이 `/v1/documents/*` 활성 + `/v1/images/*` 예약)를 채택하며, 순수 문서 처리 코어(`document-core`)는 형제 저장소 `coralstay/doctree@dd5ffdc`에서 검증된 핵심 파이프라인을 이식하고 Linux·서버·보안 운영 환경에 맞게 고도화했습니다([`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)).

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

| 영역 | 핵심 구성 요소 (상세 목록은 [`docs/GUIDE.md`](docs/GUIDE.md) 참고) |
| :--- | :--- |
| **언어 · 웹 게이트웨이** | `Python 3.14`, `FastAPI`, `Uvicorn`, `Pydantic v2`, `Idempotency-Key`, 용량 상한(`413`), 보안 헤더 |
| **비동기 큐 · 캐시 · 데이터베이스** | `Celery`, `RabbitMQ`(명시적 `DLX`/`DLQ`), `Redis` 세마포어, `PostgreSQL 17` + `SQLAlchemy 2.0` + `Alembic` |
| **문서 코어 · 추론** | `document-core`(웹·큐·DB 무의존), `PyMuPDF`, `pypdf`, `vLLM`/`Gemini`/`Mock`, 2단계 전사, 품질 `R1~R9`, `doc-repro` |
| **스토리지 · 표준 산출물** | `StoragePort`(`MinIO`/`GCS`/`Local`), 1차 산출물 `document.pmd.md`(`pmd.v1`) + `document.json`·`chunks.jsonl`·`report.json` |
| **관측성 · 배포 · 보안** | `structlog`, `OpenTelemetry`, `Prometheus`/7대 알림/`Alertmanager`, `k6`, Cloud Run 카나리(`1→5→25→50%`)·`50:50` A/B·OpenFeature, `gitleaks`·`Trivy`·`Checkov`·`Infracost` |

---

## 2. 저장소 구조

```text
pdf-flow-server/
├── contracts/          # 도메인 공통 Pydantic v2 계약, Protocol Buffers(.proto) 및 커밋된 OpenAPI 3.1 스펙
├── document-core/      # 웹·큐·DB 무의존 순수 문서 처리 코어 및 오프라인 doc-repro 명령줄 인터페이스
├── platform/           # PostgreSQL 11개 테이블(SQLAlchemy+Alembic), MinIO/GCS 스토리지, structlog/Prometheus
├── gateway-fastapi/    # 외부 HTTP API 게이트웨이 (/, /v1/documents/*, /v1/health, /readyz, /metrics)
├── worker-document/    # Celery 워커, 하위 프로세스 격리, 지수 백오프 재시도, 실패 재현 번들 생성
├── worker-image/       # [예약] 향후 이미지 도메인 워커 확장 슬롯
├── frontend/           # React 19 · TypeScript · Vite PDF 전용 업로드·미리보기 웹 화면
├── scripts/            # 비용 가드 · 실시간 단가 · 라이브 배포/고아 자원 점검 · 주간 운영/검증/리뷰 자동화
├── tests/              # L2 아키텍처 피트니스(Python판 ArchUnit), L4 계약, L5 통합, L6 E2E, 동시성 테스트
├── benchmarks/k6/      # 대량 문서 처리 지연·처리량 k6 부하 테스트 스크립트
├── deploy/             # edge(Caddy) · observability · onprem · gpu(vLLM/MIG/MPS) · k8s · sonar · gcp(Terraform)
├── docs/               # GUIDE.md · DEPLOYMENT_STRATEGY.md · architecture/ · operations/ · security/ · tech-stack/ · docsync/
├── infracost.yml       # Pull Request 클라우드 월 비용 추정 설정 (infracost-usage.yml 포함)
└── references/         # 학습용 도서·공식문서·오픈소스 참고 자료 (.gitignore 제외, MANIFEST.md만 추적)
```

---

## 3. 빠른 시작

```bash
# 1) 컨테이너 없이 개발자 빠른 품질 게이트 실행 (L1~L4 · 커버리지 · AST 변이)
uv venv --python 3.14.11 .venv
uv pip install --python .venv/bin/python -e ".[backend,dev]"
make test            # Ruff(S 포함) + source-header + actionlint + L1~L4 단위·아키텍처·슬라이스·계약
make test-coverage   # L9 줄·분기 커버리지 80% 하한 검증
make test-mutation   # L8 핵심 보안 게이트 추상 구문 트리 변이 테스트

# 2) 전체 스택(PostgreSQL·RabbitMQ·Redis·MinIO·Prometheus) 기동 및 종단간 검증
make up
python3 deploy/onprem/acceptance_check.py --url http://127.0.0.1:8000
MEDIA_ORCH_E2E_URL=http://127.0.0.1:8000 make test-e2e
make bench && make down

# 3) 오프라인 실패 재현 번들 점검 및 재실행 (doc-repro)
.venv/bin/doc-repro inspect repro_bundle.tar.gz
.venv/bin/doc-repro replay repro_bundle.tar.gz
```

> Google Cloud Platform 라이브 엔드포인트 검수 명령, 서버리스 카나리·A/B 운영 상세 및 4대 영역 전수 검증 기준은 [`docs/GUIDE.md`](docs/GUIDE.md)에서 확인할 수 있습니다.

---

## 4. 문서 지도

| 문서 | 내용 |
| :--- | :--- |
| [상세 운영 · 검증 · 고도화 가이드 (`GUIDE.md`)](docs/GUIDE.md) | Cloud Run 서버리스 카나리·A/B 운영 상세, 3계층 `$10` 비용 게이트, 라이브 검수 명령, 4대 영역 전수 검증 표, AI 시대 고도화 4대 과제 |
| [배포 전략 — 서버리스 카나리 · A/B 테스트 결합 명세 (`DEPLOYMENT_STRATEGY.md`)](docs/DEPLOYMENT_STRATEGY.md) | 1차 공식 출처 검증 링크, Cloud Run 카나리(`1% → 5% → 25% → 50%`), `50:50` A/B 창, OpenFeature 피처 플래그, `production` 승인 및 롤백 정본 |
| [손으로 타이핑하며 배우는 코드 학습 순서 가이드](docs/LEARNING_TYPING_GUIDE.md) | 계약·코어부터 게이트웨이·워커·인프라까지 단계별 구현 순서와 검증 명령 |
| [Python 9계층 테스트 & 아키텍처 피트니스 학습 가이드](docs/architecture/PYTHON_TESTING_AND_ARCHITECTURE_FITNESS.md) | Java(`JUnit`·`ArchUnit`·`Testcontainers`·`PIT`·`JaCoCo`) ↔ Python 9계층 테스트 설계 기준 |
| [API 표준(`HTTP/1.1·2·3`·`REST`·`Protobuf·gRPC`) & `STRIDE` 위협 모델](docs/architecture/API_STANDARDS_AND_STRIDE.md) | RFC 9110~9114·9457·8288, 리처드슨 Level 3, 제로 트러스트 인증 분리, gRPC 및 STRIDE 방어표 |
| [데이터베이스 제3정규형(`3NF`) 설계 명세서](docs/architecture/DATABASE_3NF_DESIGN.md) | 11개 테이블 정규화 설계(감사 로그·분산 잠금 포함) 및 `etag_version` 낙관적 동시성 제어 |
| [포터블 마크다운(`.pmd.md`) 규격 명세서](docs/architecture/PORTABLE_MARKDOWN_SPEC.md) | `pmd.v1` 프론트매터, 6대 이식성 불변식, 동반 4종 산출물 계약 |
| [아키텍처 결정 기록 (`ARCHITECTURE_DECISIONS.md`)](docs/architecture/ARCHITECTURE_DECISIONS.md) | 7가지 핵심 설계 결정(`Why · How · Verify · Limit`) |
| [로깅 · 관측성 · 이상 탐지 가이드](docs/operations/LOGGING_AND_OBSERVABILITY.md) | 구조화 JSON 로그 스키마, `Prometheus` 7대 이상·보안 알림 규칙 |
| [온프레미스 · 폐쇄망 · GPU · GCP 배포 가이드](docs/operations/DEPLOYMENT_AND_ONPREM_GUIDE.md) | 폐쇄망 번들·현장 검수, `CUDA/MIG/MPS/vLLM` 자원 분할, `GCP Terraform` 배포 |
| [실무 10대 장애 유형 및 방어 코드 매트릭스](docs/operations/PRODUCTION_FAILURE_DEFENSES.md) | 좀비 회수·ShedLock 분산 잠금·CleanupBudget·회로 차단기·PDF 폭탄·비밀 마스킹·감사 로그 |
| [운영 장애 대응 런북 (`INCIDENT_RUNBOOK.md`)](docs/operations/INCIDENT_RUNBOOK.md) | 실패율 급등·DLQ 적체·지연·메모리 폭주·vLLM 과부하·보안 공격 대응 절차 |
| [지속적 통합·배포 및 주간 코드 리뷰 운영 가이드](docs/operations/CICD_AND_CODE_REVIEW_GUIDE.md) | `GitHub Actions` 워크플로, `.gitlab-ci.yml`, `Dependabot`, 주간 리포트 및 `GitHub Copilot` 증분 리뷰([`docs/reviews/`](docs/reviews/README.md)) |
| [적용 도구 및 명령줄 인터페이스 인벤토리](docs/operations/APPLIED_TOOLS_AND_CLI_INVENTORY.md) | `terraform`·`tflint`·`checkov`·`trivy`·`infracost`·`kubeconform`·`gitleaks`·`ruff`·`actionlint`·`source-header` 인벤토리 |
| [기술 스택 · 공식 문서 · 오픈소스 원리 추적 허브](docs/tech-stack/README.md) | `47종` 기술의 코드 → 공식 문서 → 오픈소스 고정 퍼머링크 4단 추적 및 [`catalog.json`](docs/tech-stack/catalog.json) 검증 |
| [표준 기계 실측 검증 리포트 (`docsync v2`)](docs/docsync/VERIFICATION.md) | [`facts.v1.json`](docs/docsync/facts.v1.json) 기반 통일 포맷 실측 리포트 및 [구 리포트 아카이브(`.legacy`)](docs/.legacy/README.md) |
| [주간 서비스 운영 기계 실측 리포트 (`OPS_REPORT.md`)](docs/ops-reports/OPS_REPORT.md) | 라이브 가용성·`TLS` 인증서·보안 헤더·서울 리전 단가·공급망·원시 JSON 무결성 대조 |
| [주간 GitHub Copilot 코드 리뷰 (`LATEST.md`)](docs/reviews/LATEST.md) | 매주 월요일 증분 변경분 읽기 전용 코드 리뷰 누적 인덱스 |
| [OWASP 보안 감사 및 공급망 통제 리포트](docs/security/OWASP_SECURITY_AUDIT.md) | OWASP Top 10 · API Security Top 10 · 제로 트러스트 · 악성 PDF 방어 · Trivy/SBOM/SLSA 매트릭스 |
| [기계 생성 실측 검증 리포트 (12종 도구 원시 출력)](docs/reports/VERIFICATION_REPORT.md) | `pytest`·`coverage.py`·`mut-audit`·`Ruff`·`gitleaks`·`Trivy`·`kubeconform`·`Terraform test`·비용 가드·`actionlint`·`source-header`·`Vitest` 원시 대조 |
| [참고 도서·공식 문서 목록 (`references/MANIFEST.md`)](references/MANIFEST.md) | 설계에 반영한 도서 44종, 공식 문서 35종, 오픈소스 34종 카탈로그 |

---

## 5. 적용 경계 및 라이선스

- **운영 모드 경계**: 월 `$10` 상한의 Cloud Run 서버리스 모드(`managed`)는 원본·산출물과 카나리 교차 리비전 상태 폴백(`S08`)을 `Google Cloud Storage`에 저장하되, 고정 DB 비용을 피하기 위해 임시 SQLite(`/tmp/media_orch.db`)와 인라인 서브프로세스를 사용합니다(스케일 0 전환 시 로컬 작업 이력 초기화). 영구 비동기 큐·데이터베이스가 필요하면 `docker-compose.yml` 또는 `vm_compose`(`PostgreSQL 17` + `RabbitMQ 4` + `Redis 7` + `Celery` + `MinIO`)를 사용합니다([상세 비교](docs/GUIDE.md)).
- **확장 경계**: `/v1/images/*` 및 `worker-image/`는 향후 확장을 위한 예약 슬롯이며 현재 PDF 변환(`/v1/documents/*`)만 활성입니다. 4대 영역 감사 기준과 AI 시대 고도화 4대 과제(골든 PDF 하네스·실제 VLM 실측·MCP 어댑터·직접 타이핑)는 [`docs/GUIDE.md`](docs/GUIDE.md)에서 관리합니다.
- **라이선스**: `AGPL-3.0-only` ([`LICENSE`](LICENSE))
- **이식 출처 및 오픈소스 고지**: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)
