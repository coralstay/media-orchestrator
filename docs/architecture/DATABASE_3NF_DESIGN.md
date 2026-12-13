---
title: database-3nf-design
description: 관계형 데이터베이스(PostgreSQL) 제3정규형(3NF) 엄격 설계 명세서 및 정규화 경계(Why · How · Verify · Limit)
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 관계형 데이터베이스 제3정규형(`Third Normal Form`, `3NF`) 설계 명세서

이 문서는 `media-orchestrator`의 PostgreSQL 스키마(`platform/src/media_platform/db/models.py`, `platform/alembic/versions/0001_initial_document_schema.py`, `0002_production_audit_and_locks.py`)가 **제1정규형(`1NF`) → 제2정규형(`2NF`) → 제3정규형(`3NF`)**을 엄격히 충족하고, 의도적으로 **3NF까지만** 정규화한 설계 근거를 기록합니다.

---

## 1. 왜 정확히 제3정규형(`3NF`)까지인가 (`Why · How · Verify · Limit`)

1. **왜 필요한가 (`Why`)**
   - 비정규 JSON 컬럼(`options_json`, `failed_rules_json`)이나 수평 반복 컬럼(`artifact_pmd_key`, `artifact_json_key`, `artifact_chunks_key`, `artifact_report_key`)은 `1NF`를 위반해 SQL 집계·인덱싱·새 포맷 추가를 막습니다.
   - `job_id → source_sha256 → (size_bytes, storage_key)` 및 `job_id/attempt_id/bundle_id → error_code → error_category` 같은 이행적 함수 종속성(`3NF` 위반)을 방치하면, 동일 오류 코드의 분류가 테이블마다 달라지거나 원본 메타데이터가 중복·불일치합니다.
2. **어떻게 동작하는가 (`How`)**
   - 모든 컬럼을 원자값으로 분해(`1NF`), 복합 기본키의 부분 함수 종속 제거(`2NF`), 비키 속성 간 이행적 종속성 제거(`3NF`)를 적용해 도메인 9개 테이블(`0001`) + 운영 감사·분산 잠금 2개 테이블(`0002`: `admin_audit_logs`, `distributed_locks`), 총 **11개 정규화 테이블**로 구성합니다.
   - `document_jobs.etag_version` 낙관적 버전 컬럼을 두어 `RFC 9110 If-Match` 업데이트 손실 방지와 `SELECT FOR UPDATE` 행 잠금을 결합하고, `ix_document_jobs_state_updated` 복합 인덱스로 유지보수 조회 풀스캔을 차단합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `platform/alembic/versions/0001_initial_document_schema.py` 및 `0002_production_audit_and_locks.py` PostgreSQL 실제 마이그레이션(`upgrade head`), `L3` 슬라이스 테스트, `tests/unit/test_production_defenses.py`, `L5` PostgreSQL 통합 테스트에서 외래키·유니크 제약·낙관적 잠금·감사 로그·분산 잠금을 검증합니다.
4. **적용 경계 및 한계 (`Limit`)**
   - **3NF에서 의도적으로 멈춥니다.** 다치 종속 분해(`4NF`), 조인 종속 분해(`5NF`), 시간 축 분해(`6NF`)까지 들어가면 단순 상태 조회 1건에도 조인 비용과 복잡도가 과도하게 급증합니다.

---

## 2. 제3정규형(`3NF`) 개체-관계 다이어그램 (`ER Diagram`)

```mermaid
erDiagram
  source_documents ||--o{ document_jobs : "source_sha256 (3NF)"
  error_catalog ||--o{ document_jobs : "error_code (3NF)"
  error_catalog ||--o{ job_attempts : "error_code (3NF)"
  error_catalog ||--o{ failure_repro_bundles : "error_code (3NF)"
  document_jobs ||--o{ document_job_requested_formats : "job_id (1NF)"
  document_jobs ||--o{ document_artifacts : "job_id (1NF/3NF)"
  document_jobs ||--o{ document_pages : "job_id"
  document_pages ||--o{ document_page_rule_failures : "page_id (1NF)"
  document_jobs ||--o{ job_attempts : "job_id"
  document_jobs ||--o{ failure_repro_bundles : "job_id"

  source_documents {
    string sha256 PK
    int size_bytes
    string storage_key
    datetime created_at
  }
  error_catalog {
    string error_code PK
    string error_category
    bool retryable
    int default_http_status
  }
  document_jobs {
    string job_id PK
    string trace_id
    string idempotency_key UK
    string idempotency_request_hash
    string state
    int etag_version
    string source_sha256 FK
    string source_filename
    string extractor
    string vlm_backend
    string error_code FK
  }
  document_artifacts {
    int id PK
    string job_id FK
    string output_format
    string storage_key
    string media_type
    string sha256
    int size_bytes
  }
  document_pages {
    int id PK
    string job_id FK
    int page_number
    bool passed
    float reading_order_nid
  }
  document_page_rule_failures {
    int page_id PK
    string rule_code PK
  }
  admin_audit_logs {
    int id PK
    string actor_principal
    string action
    string target_type
    string target_id
    string trace_id
    datetime created_at
  }
  distributed_locks {
    string name PK
    datetime lock_until
    datetime locked_at
    string locked_by
  }
```

---

## 3. 정규형 단계별 위반 제거 대조표

| 단계 | 기존 비정규 요소 | 3NF 보정 결과 | 제거된 이상 현상 |
| :--- | :--- | :--- | :--- |
| **1NF (원자성)** | `document_jobs.artifact_{pmd,json,chunks,report}_key` 4개 반복 컬럼 | `document_artifacts (job_id, output_format)` 수직 정규화 + `sha256` 저장 | 포맷 추가 시 ALTER TABLE 필요 해소, 강한 `ETag` 캐싱 지원 |
| **1NF (원자성)** | `document_jobs.options_json` 비정규 JSON 문자열 | 원자 옵션 컬럼 + `document_job_requested_formats (job_id, output_format)` | 옵션별 SQL 필터링·인덱싱 및 중복(`extractor`/`vlm_backend`) 제거 |
| **1NF (원자성)** | `document_pages.failed_rules_json` JSON 배열 | `document_page_rule_failures (page_id, rule_code)` 복합 PK 테이블 | 규칙(`R1~R9`)별 실패율 SQL 집계 가능 |
| **2NF (완전 함수 종속)** | 모든 복합키 테이블(`document_job_requested_formats`, `document_page_rule_failures`) | 비키 속성이 없는 순수 교차 복합키 또는 단일 대리키 + 유니크 제약 | 복합키 일부에만 종속되는 부분 함수 종속 0건 |
| **3NF (이행 종속 제거)** | `job_id → source_sha256 → (size_bytes, storage_key)` | `source_documents (sha256 PK)` 분리 | 동일 PDF 중복 저장·메타데이터 불일치 제거 |
| **3NF (이행 종속 제거)** | `job_id / attempt_id / bundle_id → error_code → error_category` | `error_catalog (error_code PK)` 분리 | 오류 분류 불일치(갱신 이상) 원천 차단 |
| **3NF (파생 컬럼 제거)** | `page_count`, `pages_passed`, `attempt_count`, `replay_command` 저장 | 자식 관계·식별자에서 결정론적 계산(저장 제거) | 마스터-자식 간 집계 불일치 제거 |
