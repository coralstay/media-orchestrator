---
title: learning_typing_guide
description: media-orchestrator 전체 코드를 의존성 없는 내부 코어부터 배포 인프라까지 순서대로 직접 타이핑하며 학습하는 로드맵
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 손으로 직접 타이핑하며 배우는 코드 학습 순서 가이드

이 문서는 저장소 코드를 **의존성이 0개인 가장 안쪽 계약·도메인부터 바깥쪽 웹·워커·인프라 순으로** 한 파일씩 직접 타이핑하고, 매 단계마다 즉시 테스트로 자기 코드를 검증할 수 있도록 정리한 학습 지도입니다.

---

## Phase 1. 도메인 계약과 상태 기계 (외부 인프라 의존 0)

가장 먼저 입출력 데이터 구조와 상태 전이 규칙을 손에 익힙니다.

| 순서 | 파일 | 핵심 학습 포인트 | 타이핑 후 검증 명령 |
| :---: | :--- | :--- | :--- |
| 1 | `contracts/src/media_contracts/document/v1/schemas.py` | 유한 상태 기계(`DocumentJobState` · `VALID_STATE_TRANSITIONS`) + Pydantic v2 불변 모델(`frozen=True`, `extra="forbid"`) | `.venv/bin/pytest -q contracts/tests` |
| 2 | `contracts/proto/coralstay/document/v1/document_engine.proto` | Protocol Buffers v3 계약과 gRPC 서비스 인터페이스 정의 | `make proto-gen` |
| 3 | `document-core/src/document_core/shared/text_normalization.py` | 유니코드 `NFC`·`LF` 정규화 및 안전한 텍스트 전처리 | `.venv/bin/pytest -q document-core/tests` |

---

## Phase 2. 순수 문서 처리 코어 (`document-core`, 웹·큐·DB 의존 0)

함수형 코어(Functional Core)가 어떻게 안전하게 PDF를 검사·추출·구조화하고 포터블 마크다운(`.pmd.md`)을 만드는지 익힙니다.

| 순서 | 파일 | 핵심 학습 포인트 | 타이핑 후 검증 명령 |
| :---: | :--- | :--- | :--- |
| 4 | `document-core/src/document_core/shared/errors.py` | 오류 3분류 계층(`SECURITY_BLOCKED` · `TRANSIENT` · `PERMANENT`) | `.venv/bin/pytest -q document-core/tests/test_preflight_and_security.py` |
| 5 | `document-core/src/document_core/shared/atomic_io.py` | `mkstemp` + `fsync` + `replace` 원자적 파일 쓰기(크래시 안전성) | `.venv/bin/pytest -q document-core/tests/test_preflight_and_security.py` |
| 6 | `document-core/src/document_core/ingestion/pdf_byte_inspector.py` | 16진수 난독화(`/Java#53cript`) 해제 및 악성 PDF 태그 정적 탐지 | `.venv/bin/pytest -q document-core/tests/test_preflight_and_security.py` |
| 7 | `document-core/src/document_core/ingestion/preflight.py` | Stage 0 사전검문(매직 헤더 · 용량 상한 · 암호화 · 악성 태그) | `make test-mutation` |
| 8 | `document-core/src/document_core/pipeline/portable_markdown.py` | 포터블 마크다운(`pmd.v1`) 렌더링 및 6대 이식성 불변식 검증 | `.venv/bin/pytest -q tests/contract/test_openapi_and_pmd_contract.py` |
| 9 | `document-core/src/document_core/pipeline/orchestrator.py` | 4단계 파이프라인(`preflight → extract → VLM/quality → structuring`) 조율 | `.venv/bin/pytest -q document-core/tests/test_document_core_pipeline.py` |
| 10 | `document-core/src/document_core/repro/failure_bundle.py` | `TarSlip`(경로 탈출) 차단 실패 재현 번들 생성·오프라인 재현 | `.venv/bin/pytest -q document-core/tests/test_repro_bundle.py` |

---

## Phase 3. 플랫폼 어댑터 (`platform`: 설정 · 3NF DB · 동시성 · 스토리지 · 관측성)

명령형 셸(Imperative Shell)의 토대를 타이핑합니다.

| 순서 | 파일 | 핵심 학습 포인트 | 타이핑 후 검증 명령 |
| :---: | :--- | :--- | :--- |
| 11 | `platform/src/media_platform/settings.py` | 12-Factor 환경 변수, Zero Trust 역할별 키 분리, 속도 제한 설정 | `.venv/bin/pytest -q gateway-fastapi/tests` |
| 12 | `platform/src/media_platform/storage.py` | `StoragePort` 추상 포트, `CWE-22` 경로 탈출 차단, Local/MinIO/GCS 어댑터 | `.venv/bin/pytest -q gateway-fastapi/tests` |
| 13 | `platform/src/media_platform/db/models.py` | 제3정규형(`3NF`) 11개 테이블 스키마(`0001` 9개 + `0002` 감사·잠금 2개) 및 `etag_version` 낙관적 잠금 | `.venv/bin/pytest -q tests/concurrency` |
| 14 | `platform/src/media_platform/db/repository.py` | `SAVEPOINT` 원자 업서트, 멱등 생성, `SELECT FOR UPDATE` 단일 트랜잭션 선점 | `.venv/bin/pytest -q tests/concurrency` |
| 15 | `platform/src/media_platform/observability.py` | `structlog` 구조화 JSON 로그, `OpenTelemetry` 스팬, `Prometheus` 메트릭 | `.venv/bin/pytest -q gateway-fastapi/tests` |

---

## Phase 4. 외부 HTTP 게이트웨이 (`gateway-fastapi`)

HTTP/REST 표준과 계층 분리(`routes` ↔ `presenters` ↔ `http_standards` ↔ `dispatcher`)를 익힙니다.

| 순서 | 파일 | 핵심 학습 포인트 | 타이핑 후 검증 명령 |
| :---: | :--- | :--- | :--- |
| 16 | `gateway-fastapi/src/gateway_fastapi/http_standards.py` | RFC 9457 Problem Details, RFC 8288 Link, RFC 9110 ETag, 상수 시간 인증, 슬라이딩 윈도우 `429` 속도 제한 | `.venv/bin/pytest -q gateway-fastapi/tests` |
| 17 | `gateway-fastapi/src/gateway_fastapi/task_dispatcher.py` | `ARCH-01` 경계 분리(게이트웨이가 워커를 `import`하지 않고 큐·인라인 프로세스로 발행) | `make test-arch` |
| 18 | `gateway-fastapi/src/gateway_fastapi/document_presenters.py` | ORM 행 → 리처드슨 Level 3 HATEOAS 응답·헤더 변환 순수 프레젠터 | `.venv/bin/pytest -q gateway-fastapi/tests` |
| 19 | `gateway-fastapi/src/gateway_fastapi/routes/documents.py` | `202 Accepted`, `Idempotency-Key` 충돌(`422`), 조건부 GET(`304`), `If-Match`(`412`) | `.venv/bin/pytest -q gateway-fastapi/tests` |
| 20 | `gateway-fastapi/src/gateway_fastapi/app.py` | 미들웨어·시스템 라우트·예외 핸들러를 20줄로 조립하는 Composition Root | `make test-contract` |

---

## Phase 5. 비동기 워커와 장애 격리 (`worker-document`)

네이티브 C 파서 크래시 격리, 지수 백오프 재시도, 분산 세마포어, gRPC 서버를 익힙니다.

| 순서 | 파일 | 핵심 학습 포인트 | 타이핑 후 검증 명령 |
| :---: | :--- | :--- | :--- |
| 21 | `worker-document/src/document_worker/celery_app.py` | RabbitMQ `Dead Letter Exchange` / `Dead Letter Queue`, `acks_late`, `prefetch=1` | `.venv/bin/pytest -q worker-document/tests` |
| 22 | `worker-document/src/document_worker/process_isolation.py` | Redis Lua Compare-And-Delete 분산 세마포어 + 하위 프로세스 타임아웃 격리 | `.venv/bin/pytest -q worker-document/tests` |
| 23 | `worker-document/src/document_worker/subprocess_runner.py` | OS 프로세스 경계에서 `document-core` 실행 및 구조화 오류 JSON 반환 | `.venv/bin/pytest -q worker-document/tests` |
| 24 | `worker-document/src/document_worker/job_processor.py` | 원자 선점 → 다운로드 → 격리 실행 → 산출물 업로드 / 재시도 / 재현 번들 조율 | `.venv/bin/pytest -q worker-document/tests` |
| 25 | `worker-document/src/document_worker/tasks.py` · `inline_job_runner.py` · `grpc_server.py` | Celery 어댑터, 서버리스 인라인 실행기, 내부 gRPC HTTP/2 서비스 | `.venv/bin/pytest -q worker-document/tests` |

---

## Phase 6. 아키텍처 피트니스 · 동시성 테스트 · 인프라 코드

| 순서 | 파일 | 핵심 학습 포인트 | 검증 명령 |
| :---: | :--- | :--- | :--- |
| 26 | `tests/architecture/test_architecture_fitness.py` | Python판 ArchUnit(계층 방향 · 순환 의존 · 복잡도 · 마커 규칙 자동 검사) | `make test-arch` |
| 27 | `tests/concurrency/test_concurrency_hazards.py` | `threading.Barrier` 기반 8대 동시성 경합 시나리오 재현 테스트 | `.venv/bin/pytest -q tests/concurrency` |
| 28 | `deploy/gcp/main.tf` · `deploy/gcp/tests/gcp_stack.tftest.hcl` | Cloud Run `min=0/max=1`, Secret Manager, 10달러 예산, 오프라인 Terraform 목 테스트 | `make gcp-validate` |
| 29 | `deploy/k8s/*.yaml` · `scripts/cost_guard.py` | 비루트·읽기전용 Kubernetes 매니페스트 및 월간 비용 상한 가드(Fail-Closed) | `make k8s-validate && make test-unit` |
| 30 | `frontend/src/lib/pdfValidation.ts` · `documentApiClient.ts` · `hooks/useDocumentJobPolling.ts` · `App.tsx` | PDF 전용 `%PDF-` 선검증, 조건부 폴링(`ETag`/`304`/`429`), `AbortController` 및 `sessionStorage` UI | `make frontend-test && make frontend-build` |
