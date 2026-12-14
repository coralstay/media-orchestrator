---
title: architecture-decisions
description: 문서 처리 백엔드(media-orchestrator)의 핵심 아키텍처 결정 기록(Architecture Decision Record, Why · How · Verify · Limit)
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 아키텍처 결정 기록 (`Architecture Decision Record`)

이 문서는 `media-orchestrator`를 상용 문서 인공지능 처리 백엔드로 재설계하면서 내린 7가지 핵심 아키텍처 결정을 **`왜(Why) · 어떻게(How) · 무엇으로 확인(Verify) · 한계·대가(Limit)`** 4단 프레임워크로 기록합니다.

참고 도서 (`references/MANIFEST.md`):
- 『만들면서 배우는 클린아키텍처』 · 『파이썬 아키텍처 패턴 (Architecture Patterns with Python)』
- 『데이터 중심 애플리케이션 설계 (Designing Data-Intensive Applications)』
- 『소프트웨어 아키텍처 The Hard Parts』 · 『Designing Distributed Systems』
- 『Building Secure and Reliable Systems』 · 『Release It!』

---

## 결정 1: 도메인 분리형 모듈러 구조 (`Option A` — 공유 HTTP 게이트웨이 + 도메인별 계약·워커)

1. **왜 필요한가 (`Why`)**
   - 향후 도큐먼트(`document`)와 이미지(`image`) 두 도메인을 함께 서비스할 예정이지만, CPU/메모리 특성과 외부 추론 의존성(`PyMuPDF`/`vLLM` vs 향후 이미지 파이프라인)이 완전히 다릅니다.
   - 초기부터 별도 마이크로서비스 저장소로 쪼개면 배포·인증·관측성·계약 동기화 비용이 급증하고, 반대로 한 패키지에 섞으면 도메인 경계가 무너집니다.
2. **어떻게 동작하는가 (`How`)**
   - 외부 진입점(`gateway-fastapi`)은 공유하되 URL 경로(`/v1/documents/*` 활성, `/v1/images/*` 예약), 계약(`contracts/src/media_contracts/{document,image}/v1`), 워커(`worker-document/`, `worker-image/` 예약)를 도메인 단위로 물리 분리합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `tests/architecture/test_architecture_fitness.py`의 `ARCH-01`, `ARCH-02`가 패키지 경계와 비순환 의존성 그래프를 매 테스트마다 자동 검증합니다.
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - 현재 구현 범위는 `document` 도메인에 집중하며 `image` 도메인은 네임스페이스 자리만 확보했습니다. 두 도메인의 트래픽 규모가 극단적으로 달라지면 추후 게이트웨이도 물리 분리해야 합니다.

---

## 결정 2: 순수 문서 코어(`document-core`)와 백엔드 인프라(`gateway`·`platform`·`worker`)의 완전 분리

1. **왜 필요한가 (`Why`)**
   - 코어 엔지니어가 전달한 문서 처리 알고리즘(PDF 바이트 검사, 텍스트 추출, 2단계 시각 언어 모델 전사, 품질 검증 `R1~R9`)이 웹 프레임워크(`FastAPI`), 메시지 큐(`Celery`), 관계형 데이터베이스(`SQLAlchemy`)에 얽히면 로컬 재현과 단위 테스트가 극도로 느려지고 엔진 교체·업그레이드가 어려워집니다.
2. **어떻게 동작하는가 (`How`)**
   - `document-core`는 `media_contracts`만 의존하는 순수 Python 패키지로 두고, `doctree@dd5ffdc`에서 검증된 핵심 알고리즘 15개 모듈을 이식(`THIRD_PARTY_NOTICES.md`에 출처 기록)했습니다.
   - 웹·데이터베이스·큐가 전혀 없는 환경에서도 `doc-repro replay repro_bundle.tar.gz` 명령으로 실패 문서를 그대로 재실행할 수 있습니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `ARCH-01`에서 `document_core`의 프레임워크 임포트 0건을 강제하고, `make test-unit`이 컨테이너 없이 1초 이내에 코어 전체를 검증합니다.
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - 코어와 백엔드 사이에 `media_contracts` 데이터 전송 객체(`Pydantic` 스키마) 변환 계층이 한 번 더 생기는 약간의 코드 비용을 감수합니다.

---

## 결정 3: `RabbitMQ` (신뢰성 작업 큐 + `DLX/DLQ`)와 `Redis` (결과·멱등성·`vLLM` 동시성 세마포어)의 역할 분리

1. **왜 필요한가 (`Why`)**
   - `Redis` 단독 브로커만 쓰면 대량 문서 적체 시 브로커 내구성, 라우팅 키 기반 우선순위, 명시적 실패 격리 대기열(`Dead Letter Exchange` / `Dead Letter Queue`) 제어가 약합니다.
   - 반대로 `RabbitMQ`만 쓰면 작업 결과 조회 캐시, 빠른 멱등성 확인, 그리고 여러 워커 프로세스 간 `vLLM` GPU 동시 추론 상한 제어를 처리하기 어렵습니다.
2. **어떻게 동작하는가 (`How`)**
   - `RabbitMQ`는 `document.direct` → `document.ingest` · `document.vlm` (영속 메시지, `acks_late=True`, `prefetch_multiplier=1`)와 실패 격리용 `document.dlx` → `document.dlq`를 담당합니다.
   - `Redis`는 `Celery` 결과 백엔드와 `RedisConcurrencyLimiter`(분산 세마포어, `TTL` 기반 데드락 방지)를 담당합니다.
   - 영속 상태의 단일 정본(`Single Source of Truth`)은 `PostgreSQL` (`source_documents`, `error_catalog`, `document_jobs`, `document_job_requested_formats`, `document_artifacts`, `document_pages`, `document_page_rule_failures`, `job_attempts`, `failure_repro_bundles`, `admin_audit_logs`, `distributed_locks`)에 기록합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `tests/integration/test_postgres_minio_integration.py`에서 실제 `PostgreSQL`·`Redis`·`MinIO` 연동, `tests/e2e/test_full_stack_e2e.py`에서 `RabbitMQ` → `Celery` 종단간 흐름을 검증합니다.
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - 운영해야 할 상태 저장 컴포넌트가 3종(`PostgreSQL`, `RabbitMQ`, `Redis`)으로 늘어 메모리 기본 점유량이 커집니다. 소규모 단일 서버 배포에서는 `docker-compose.yml`로 묶어 운영 복잡도를 낮췄습니다.

---

## 결정 4: 워커의 운영체제 하위 프로세스 격리(`subprocess_runner`) 및 오류 3분류 정책

1. **왜 필요한가 (`Why`)**
   - `PyMuPDF` 같은 C/C++ 네이티브 바인딩 기반 PDF 파서는 손상되거나 악의적으로 조작된 PDF를 만났을 때 Python 예외가 아니라 `SIGSEGV`·`SIGKILL`(메모리 초과)로 프로세스 자체를 강제 종료시킬 수 있습니다. 워커 본 프로세스에서 직접 파싱하면 전체 워커 풀이 연쇄 중단됩니다.
2. **어떻게 동작하는가 (`How`)**
   - `worker-document/src/document_worker/process_isolation.py`가 작업 1건당 별도 하위 프로세스(`python -m document_worker.subprocess_runner`)를 띄우고 타임아웃과 `ru_maxrss` 최대 메모리 점유량을 감시합니다.
   - 실패는 반드시 3가지로 분류합니다:
     - **보안 거부(`SecurityRejectedError`)**: 재시도 금지 → 즉시 `rejected` + 실패 재현 번들 자동 업로드 + `document_security_blocks_total` 증가.
     - **영구 오류(`PermanentDocumentError`)**: 재시도 금지 → 즉시 `dead_letter` + 실패 재현 번들 자동 업로드 + `DLQ` 기록.
     - **일시 오류(`TransientDocumentError`)**: 지수 백오프 + 지터(`Exponential Backoff + Jitter`)로 최대 `worker_max_retries`회 재시도, 소진 시 `dead_letter` 승격.
3. **무엇으로 확인하는가 (`Verify`)**
   - `worker-document/tests/test_worker_processor.py`에서 정상·보안 거부·일시 오류 재시도·영구 오류 격리 경로를 모두 검증합니다.
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - 작업 1건마다 Python 인터프리터를 새로 띄우므로 약 80~150ms의 프로세스 기동 오버헤드가 발생합니다. 초소형 단일 페이지 PDF를 초당 수백 건 처리해야 하는 워크로드라면 추후 풀 기반 `max_tasks_per_child=1` 또는 워커 프로세스 재사용 전략으로 조정할 수 있습니다.

---

## 결정 5: 저장소 포트 추상화(`StoragePort` — `Local` / `MinIO` / `Google Cloud Storage`)

1. **왜 필요한가 (`Why`)**
   - 온프레미스·폐쇄망 고객사는 외부 클라우드 연결이 차단되어 `MinIO`(S3 호환)를 써야 하고, 클라우드 운영 환경은 `Google Cloud Storage`를 쓰며, 로컬 단위 테스트는 외부 서비스 없이 동작해야 합니다.
2. **어떻게 동작하는가 (`How`)**
   - `platform/src/media_platform/storage.py`에 `StoragePort` 프로토콜(`put_bytes`, `get_bytes`, `exists`, `healthcheck`)을 정의하고, 환경 변수 `MEDIA_ORCH_STORAGE_BACKEND` 값(`local` | `minio` | `gcs`)에 따라 구현체를 주입합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `L3` 슬라이스 테스트는 `LocalFilesystemStorage`, `L5` 통합 테스트는 실제 `MinIO` 컨테이너, `L6` 종단간 테스트는 `docker-compose` 내 `MinIO`로 검증합니다.
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - 현재는 스트리밍 멀티파트 업로드 대신 `max_upload_bytes`(기본 `100 MiB`, Cloud Run 서버리스 환경은 HTTP/1.1 한계에 맞춰 `30 MiB`) 상한 내 바이트 버퍼 전송과 ASGI 사전 본문 크기 차단 미들웨어를 사용합니다. 수 기가바이트 초거대 스캔 파일 지원이 필요해지면 추후 청크 스트리밍 업로드 인터페이스를 추가합니다.

---

## 결정 6: 실패 재현 번들(`repro_bundle.tar.gz`)과 오프라인 `doc-repro` 명령줄 도구

1. **왜 필요한가 (`Why`)**
   - 고객사 폐쇄망 운영 환경에서 실패한 PDF를 백엔드 팀이 코어 엔지니어에게 구두·스크린샷으로만 전달하면 옵션·추출기·버전·스택 트레이스가 달라 문제를 재현하는 데 며칠이 걸립니다.
2. **어떻게 동작하는가 (`How`)**
   - 작업이 `rejected` 또는 `dead_letter`로 끝나면 워커가 원본 PDF, 실패 시점 옵션·엔진 버전·오류 코드·스택 트레이스가 담긴 `manifest.json`을 묶어 `repro_bundle.tar.gz`를 자동 생성하고 객체 스토리지에 저장합니다.
   - 번들 해제 시 `document-core/src/document_core/repro/failure_bundle.py`가 `TarSlip (CWE-22)` 경로 탈출 및 심볼릭 링크를 차단합니다.
   - 코어 엔지니어는 `doc-repro inspect <번들>` 및 `doc-repro replay <번들>`로 로컬에서 즉시 재현합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `document-core/tests/test_repro_bundle.py`에서 번들 왕복 생성·재현과 악성 `../evil.txt` `TarSlip` 차단을 검증하고, `L6` 종단간 테스트에서 `/repro-bundle` API 다운로드를 검증합니다.
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - 실패 원본 PDF에 고객사 기밀 개인정보가 포함된 경우 반출 전 마스킹·승인 절차가 필요합니다. `manifest.json`에는 환경 변수나 비밀 키를 일절 기록하지 않습니다.

---

## 결정 7: `Google Cloud Platform` 듀얼 배포 모드 (`vm_compose` vs `managed`) 및 무키 인증(`OIDC`)

1. **왜 필요한가 (`Why`)**
   - 개인 학습·검증이나 저예산 데모 환경에서 `Cloud SQL` + `Memorystore Redis` + `Cloud Run` 풀 관리형 구성을 켜면 월 고정비가 $100 이상 발생하지만, 실제 고객사·프로덕션 확장에는 관리형 구성이 필요합니다.
   - 또한 정적 서비스 계정 `JSON` 키를 GitHub Secrets에 저장하면 키 유출 위험이 큽니다.
2. **어떻게 동작하는가 (`How`)**
   - `deploy/gcp/main.tf`가 `var.deploy_mode`로 `managed`(기본값: `Artifact Registry` + `Google Cloud Storage` + `Cloud Run v2` `min=0/max=1` 스케일-투-제로 + `Secret Manager` + `Cloud Billing Budget 14,000 KRW`, 산출물은 `GCS`에 영구 저장하고 작업 메타데이터는 추가 DB 고정비를 피하기 위해 임시 `/tmp/media_orch.db` SQLite + 인라인 하위 프로세스 사용)와 `vm_compose`(단일 `Compute Engine` `e2-medium` VM 위 `docker-compose` 전체 `PostgreSQL`·`RabbitMQ`·`Redis`·`Celery`·`MinIO` 스택) 두 모드를 지원합니다.
   - `.github/workflows/deploy.yml`은 `Workload Identity Federation (OIDC)`으로 단기 토큰만 발급받아 배포하며, `.github/workflows/cost.yml`이 `Infracost`로 월 `$10 USD` 초과를 자동 차단합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `make gcp-validate` (`terraform fmt -check`, `terraform validate`), `Checkov`, `Trivy config`, `actionlint`로 코드 수준 무결성을 상시 검증합니다.
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - `vm_compose` 모드는 단일 장애점(Single Point of Failure)이 있으므로 고가용성이 필요한 상용 환경에서는 `managed` 모드와 별도 관리형 `RabbitMQ` 또는 `Cloud Tasks`/`Pub/Sub` 어댑터 전환을 권장합니다.
