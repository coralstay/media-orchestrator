---
title: production_failure_defenses
description: 실무 문서 인공지능 백엔드에서 자주 발생하는 10대 운영 장애 유형과 코드 수준 방어 메커니즘 카탈로그
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 실무 자주 발생하는 10대 장애 유형 및 방어 코드 정리

실제 운영 환경과 형제 프로젝트(`settlebook`의 Flyway · `AdminAudit` · `ShedLock` · `CleanupBudget` 패턴 포함)에서 반복적으로 발생하는 장애 유형을 분류하고, 본 저장소에서 어떤 방어 코드와 테스트로 차단하는지 1:1로 정리했습니다.

| # | 실무 장애 유형 | 발생 원인 (사고 시나리오) | 적용된 방어 코드 | 검증 테스트 |
| :---: | :--- | :--- | :--- | :--- |
| 1 | **워커 OOMKilled / `SIGKILL` 좀비 작업** | 네이티브 PDF 파서 메모리 폭주로 워커가 강제 종료되면 DB 상태가 `extracting`에 영원히 고착됨 | `MaintenanceService.reap_stale_running_jobs()` — 기준 시간 초과 실행 작업을 `dead_letter`(`WORKER_CRASH_STALE_REAPED`)로 안전 회수 + 감사 기록 | `tests/unit/test_production_defenses.py` |
| 2 | **다중 인스턴스 유지보수 중복 실행 & DB 락 폭주** | 여러 워커·인스턴스가 같은 주기에 정리 작업을 동시에 띄우거나 밀린 데이터를 한 번에 지우다 서비스 쿼리를 마비시킴 | `DistributedLockService`(Java `ShedLock` 동등 `distributed_locks` 테이블) + `CleanupBudget`(1회 실행 최대 건수·최대 시간 제한) | `tests/unit/test_production_defenses.py` |
| 3 | **외부 추론 서버(`vLLM`) 연쇄 장애** | GPU 서버가 멈췄는데 모든 워커가 매 요청마다 60초 타임아웃을 기다리며 스레드 풀·큐를 고갈시킴 | `VllmCircuitBreaker` (`CLOSED → OPEN → HALF_OPEN`) — 연속 장애 임계치 도달 시 즉시 `VLM_CIRCUIT_OPEN` 반환(Fail-Fast) + 쿨다운 후 자동 탐침 복구 | `tests/unit/test_production_defenses.py` |
| 4 | **PDF 압축 폭탄 · 악성 태그 · 심볼릭 링크** | `/FlateDecode` 다중 중첩 압축 폭탄(CWE-409), `/Java#53cript` 난독화 태그, 심볼릭 링크(CWE-59)가 파서에 그대로 유입됨 | `preflight.py` (`_check_decompression_bomb`, `os.lstat` 심볼릭 링크 차단, `pdf_byte_inspector` 16진수 정규화 탐지) + OS 하위 프로세스 격리 | `document-core/tests/test_preflight_and_security.py`, `make test-mutation` |
| 5 | **관리자 민감 작업 감사 누락** | 관리자가 `/redrive`를 수행했으나 별도 트랜잭션에 남기면 롤백 시 허위 로그가 남거나 감사 기록이 유실됨 | `redrive_job_with_audit()` — 상태 전이와 `admin_audit_logs` 기록을 단일 트랜잭션으로 원자 커밋 + `GET /v1/documents/admin/audit-logs` 관리자 전용 조회 | `tests/unit/test_production_defenses.py` |
| 6 | **구조화 로그 비밀 키·토큰 평문 유출** | 장애 디버깅 로그에 `Authorization: Bearer ...`, `api_key`, `password`가 섞여 Cloud Logging에 영구 보관됨 | `observability.py` `redact_sensitive_event` 프로세서 — JSON 직렬화 직전 민감 키·`Bearer` 토큰을 `[REDACTED]`로 강제 치환 | `tests/unit/test_production_defenses.py` |
| 7 | **DB 유휴 연결 끊김 & `SIGTERM` 강제 종료** | 방화벽·NAT 유휴 타임아웃으로 끊긴 커넥션을 재사용해 `500` 발생, 배포 롤링 중 연결 풀 누수 발생 | `create_db_engine(pool_pre_ping=True, pool_recycle=1800, pool_timeout=15)` + FastAPI `lifespan` 종료 시 `engine.dispose()` | `tests/integration/test_postgres_minio_integration.py` |
| 8 | **동시성 경합 (중복 PDF · 멱등성 폭주 · 중복 워커 · `If-Match`)** | 동시 요청 시 `UniqueViolation` 500, 동일 작업 2회 실행, 오래된 화면의 관리자 덮어쓰기(Lost Update) 발생 | `SAVEPOINT` 원자 업서트, `create_job_idempotent`, `claim_job_for_execution`, `SELECT FOR UPDATE` + `etag_version`, Redis Lua Compare-And-Delete | `tests/concurrency/test_concurrency_hazards.py` |
| 9 | **공개 엔드포인트 남용·비용 폭주** | 무인증 공개 업로드나 무한 폴링이 월간 클라우드 예산과 단일 인스턴스 자원을 고갈시킴 | Secret Manager 기반 Zero Trust 인증(`401`/`403`) + 60초 슬라이딩 윈도우 `429 Too Many Requests` + 3계층 `$10` 비용 게이트(`min=0/max=1`, `14,000 KRW` 예산, `Infracost`) | `gateway-fastapi/tests/test_documents_api_slice.py`, `deploy/gcp/tests/gcp_stack.tftest.hcl` |
| 10 | **수동 스키마 변경 및 IaC 드리프트** | 운영 DB 수동 DDL이나 `terraform apply` 시 최신 CI 이미지 롤백 사고 발생 | 버전 관리된 Alembic 순차 마이그레이션(`0001` → `0002`, Java `Flyway` 동등 역할) + Terraform 원격 GCS 상태 + `ignore_changes` + 오프라인 `terraform test` | `make gcp-validate`, `tests/integration` |
