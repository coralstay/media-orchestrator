---
title: media-orchestrator 기술 스택 추적 — 02. 데이터베이스 · 객체 스토리지
description: 'PostgreSQL 17, SQLAlchemy 2.0, Alembic, psycopg 3, SQLite WAL, MinIO(S3), Google Cloud Storage'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# 02. 데이터베이스 · 객체 스토리지 (`media-orchestrator`)

> 상위 지도: [`docs/tech-stack/README.md`](README.md) · 단일 정본: [`catalog.json`](catalog.json)

PostgreSQL 17, SQLAlchemy 2.0, Alembic, psycopg 3, SQLite WAL, MinIO(S3), Google Cloud Storage

## 목차

- [PostgreSQL (`17 (postgres:17-alpine)` — 관계형 데이터베이스 (온프레미스 · L5 통합))](#postgresql-17-postgres17-alpine)
- [SQLAlchemy (`2.1.10 (2.0 API)` — Python ORM · DB 추상화 계층)](#sqlalchemy-2110-20-api)
- [Alembic (`1.20.1` — SQLAlchemy 스키마 마이그레이션)](#alembic-1201)
- [psycopg 3 (`3.3.10 (psycopg[binary])` — PostgreSQL DBAPI 드라이버)](#psycopg-3-3310-psycopgbinary)
- [SQLite (WAL 모드 · 서버리스 경량 메타 저장소) (`Python 3.14 내장 sqlite3 (3.48+)` — 임베디드 관계형 데이터베이스 (Cloud Run $0 모드))](#sqlite-wal-모드--서버리스-경량-메타-저장소-python-314-내장-sqlite3-348)
- [MinIO & minio-py (S3 호환 스토리지) (`minio-py 7.2.20 · MinIO 컨테이너` — 온프레미스 객체 스토리지)](#minio--minio-py-s3-호환-스토리지-minio-py-7220--minio-컨테이너)
- [Google Cloud Storage & google-cloud-storage (`google-cloud-storage 3.18.1` — 클라우드 객체 스토리지 · 카나리 공유 상태 · tfstate)](#google-cloud-storage--google-cloud-storage-google-cloud-storage-3181)

---

## PostgreSQL (`17 (postgres:17-alpine)`)

- **분류 · 역할**: `관계형 데이터베이스 (온프레미스 · L5 통합)` — 11개 3NF 메타데이터 테이블 정본 저장, SELECT FOR UPDATE 원자적 작업 점유, SAVEPOINT 멱등 업서트
- **공식 문서 루트**: [https://www.postgresql.org/docs/17/](https://www.postgresql.org/docs/17/)
- **오픈소스 저장소 (고정 기준 `REL_17_2`)**: [https://github.com/postgres/postgres](https://github.com/postgres/postgres)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`docker-compose.yml`](../../docker-compose.yml) | postgres:17-alpine 서비스 및 pg_isready 헬스체크 |
| [`platform/src/media_platform/db/repository.py`](../../platform/src/media_platform/db/repository.py) | SELECT FOR UPDATE 행 잠금 및 begin_nested() SAVEPOINT 멱등 생성 |
| [`tests/integration/test_postgres_minio_integration.py`](../../tests/integration/test_postgres_minio_integration.py) | 12스레드 동시 멱등 생성 및 원자적 워커 점유 L5 컨테이너 테스트 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **명시적 행 잠금 (FOR UPDATE) 및 동시성 제어** | [바로가기](https://www.postgresql.org/docs/17/explicit-locking.html) | 동일 작업 행을 여러 워커가 동시에 점유하지 못하도록 트랜잭션 커밋 시점까지 배타적 행 잠금 |
| **SAVEPOINT 부분 롤백** | [바로가기](https://www.postgresql.org/docs/17/sql-savepoint.html) | 멱등 키 충돌(UniqueViolation) 시 바깥 트랜잭션을 살린 채 중첩 지점만 롤백해 기존 작업 조회 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **PostgreSQL B-Tree 인덱스 탐색 (nbtsearch.c)** | [소스 코드 보기](https://github.com/postgres/postgres/blob/REL_17_2/src/backend/access/nbtree/nbtsearch.c#L75-L110) | 복합 인덱스(state, updated_at) 및 유니크 멱등 키 조회를 O(log N)으로 수행 |

---

## SQLAlchemy (`2.1.10 (2.0 API)`)

- **분류 · 역할**: `Python ORM · DB 추상화 계층` — 타입 안전 DeclarativeBase/Mapped 3NF 모델, QueuePool 커넥션 풀링, ShedLock 분산 잠금, PostgreSQL/SQLite 이중 방언
- **공식 문서 루트**: [https://docs.sqlalchemy.org/en/20/](https://docs.sqlalchemy.org/en/20/)
- **오픈소스 저장소 (고정 기준 `9a038afe71595aa9904de946baec8d10ff50a0a6`)**: [https://github.com/sqlalchemy/sqlalchemy](https://github.com/sqlalchemy/sqlalchemy)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`platform/src/media_platform/db/models.py`](../../platform/src/media_platform/db/models.py) | Mapped/mapped_column + selectin 로딩 11개 3NF 테이블 선언 |
| [`platform/src/media_platform/db/repository.py`](../../platform/src/media_platform/db/repository.py) | pool_pre_ping=True, with_for_update(), begin_nested(), 낙관적 동시성 etag_version |
| [`platform/src/media_platform/db/maintenance.py`](../../platform/src/media_platform/db/maintenance.py) | ShedLock 동등 분산 잠금 및 CleanupBudget 기반 좀비 회수·보존 기간 정리 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **SQLAlchemy 2.0 ORM Declarative Mapping** | [바로가기](https://docs.sqlalchemy.org/en/20/orm/declarative_tables.html) | PEP 484 Mapped[T] 타입 어노테이션에서 테이블 스키마와 mypy 정적 타입 검사를 동시에 도출 |
| **Unit of Work 및 Session 트랜잭션** | [바로가기](https://docs.sqlalchemy.org/en/20/orm/session_basics.html) | Identity Map과 의존성 정렬 플러시로 외래키 순서를 보장하며 변경분을 원자적으로 반영 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **SQLAlchemy Session Unit of Work (orm/session.py)** | [소스 코드 보기](https://github.com/sqlalchemy/sqlalchemy/blob/9a038afe71595aa9904de946baec8d10ff50a0a6/lib/sqlalchemy/orm/session.py#L1554-L1584) | 객체 상태 추적·중첩 SAVEPOINT(begin_nested)·플러시 사이클을 총괄하는 세션 클래스 |
| **SQLAlchemy QueuePool 커넥션 풀 (pool/impl.py)** | [소스 코드 보기](https://github.com/sqlalchemy/sqlalchemy/blob/9a038afe71595aa9904de946baec8d10ff50a0a6/lib/sqlalchemy/pool/impl.py#L44-L74) | pool_size·max_overflow·pool_pre_ping 생존 확인으로 끊어진 DB 소켓을 자동 복구 |

---

## Alembic (`1.20.1`)

- **분류 · 역할**: `SQLAlchemy 스키마 마이그레이션` — 버전 관리형 Python 마이그레이션 리비전 적용 및 Docker Compose migrate 선행 컨테이너 게이트
- **공식 문서 루트**: [https://alembic.sqlalchemy.org/en/latest/](https://alembic.sqlalchemy.org/en/latest/)
- **오픈소스 저장소 (고정 기준 `412137ea52cd446ddfb97acdc6f68380eaa9b5e7`)**: [https://github.com/sqlalchemy/alembic](https://github.com/sqlalchemy/alembic)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`platform/alembic/env.py`](../../platform/alembic/env.py) | MEDIA_ORCH_DATABASE_URL 동적 바인딩 및 NullPool 온라인/오프라인 마이그레이션 |
| [`platform/alembic/versions/0001_initial_document_schema.py`](../../platform/alembic/versions/0001_initial_document_schema.py) | 9개 핵심 3NF 테이블·외래키·복합 인덱스 초기 리비전 |
| [`platform/alembic/versions/0002_production_audit_and_locks.py`](../../platform/alembic/versions/0002_production_audit_and_locks.py) | admin_audit_logs·distributed_locks 무중단 추가 리비전 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Alembic 리비전 DAG 및 업그레이드 실행** | [바로가기](https://alembic.sqlalchemy.org/en/latest/tutorial.html) | alembic_version 테이블에 현재 리비전을 기록하고 선형/분기 DAG 순서대로 DDL을 적용 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Alembic MigrationContext 실행 컨텍스트 (migration.py)** | [소스 코드 보기](https://github.com/sqlalchemy/alembic/blob/412137ea52cd446ddfb97acdc6f68380eaa9b5e7/alembic/runtime/migration.py#L79-L109) | 트랜잭션 경계·alembic_version 갱신·DDL dialect 방언 실행을 조율하는 코어 컨텍스트 |

---

## psycopg 3 (`3.3.10 (psycopg[binary])`)

- **분류 · 역할**: `PostgreSQL DBAPI 드라이버` — SQLAlchemy postgresql+psycopg:// 방언의 최신 libpq 기반 바인딩 및 서버 측 파라미터 바인딩
- **공식 문서 루트**: [https://www.psycopg.org/psycopg3/docs/](https://www.psycopg.org/psycopg3/docs/)
- **오픈소스 저장소 (고정 기준 `62c5298de4f683c55d852efe5479904b8a449e12`)**: [https://github.com/psycopg/psycopg](https://github.com/psycopg/psycopg)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`docker-compose.yml`](../../docker-compose.yml) | migrate/gateway/worker 공용 postgresql+psycopg:// 접속 드라이버 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | L5/L6 통합·종단 테스트 DB 접속 URL |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **psycopg 3 서버 측 바인딩 및 libpq 파이프라인** | [바로가기](https://www.psycopg.org/psycopg3/docs/basic/params.html) | 클라이언트 문자열 보간 대신 PostgreSQL 프로토콜 레벨 파라미터 바인딩으로 SQL 인젝션 원천 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **psycopg 3 Connection 클래스 (connection.py)** | [소스 코드 보기](https://github.com/psycopg/psycopg/blob/62c5298de4f683c55d852efe5479904b8a449e12/psycopg/psycopg/connection.py#L60-L90) | libpq 상태 머신과 트랜잭션 컨텍스트 매니저를 캡슐화하는 DBAPI 2.0 연결 구현 |

---

## SQLite (WAL 모드 · 서버리스 경량 메타 저장소) (`Python 3.14 내장 sqlite3 (3.48+)`)

- **분류 · 역할**: `임베디드 관계형 데이터베이스 (Cloud Run $0 모드)` — Cloud Run 서버리스 $0 운영 모드에서 유료 Cloud SQL 대신 WAL + busy_timeout + RLock 동시성 보호 메타 DB 제공
- **공식 문서 루트**: [https://www.sqlite.org/docs.html](https://www.sqlite.org/docs.html)
- **오픈소스 저장소 (고정 기준 `version-3.48.0`)**: [https://github.com/sqlite/sqlite](https://github.com/sqlite/sqlite)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`platform/src/media_platform/db/repository.py`](../../platform/src/media_platform/db/repository.py) | PRAGMA journal_mode=WAL, synchronous=NORMAL, busy_timeout=10000, foreign_keys=ON, WeakKeyDictionary RLock |
| [`deploy/gcp/main.tf`](../../deploy/gcp/main.tf) | Cloud Run 서버리스 기본값 MEDIA_ORCH_DATABASE_URL=sqlite:////tmp/media_orch.db |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **SQLite Write-Ahead Logging (WAL)** | [바로가기](https://www.sqlite.org/wal.html) | 읽기 트랜잭션과 쓰기 트랜잭션이 서로를 차단하지 않도록 변경 페이지를 별도 -wal 파일에 순차 기록 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **SQLite WAL 체크포인트 구현 (src/wal.c)** | [소스 코드 보기](https://github.com/sqlite/sqlite/blob/version-3.48.0/src/wal.c#L4257-L4287) | sqlite3WalCheckpoint()가 -wal 프레임 로그를 메인 DB 파일로 안전하게 병합 |

---

## MinIO & minio-py (S3 호환 스토리지) (`minio-py 7.2.20 · MinIO 컨테이너`)

- **분류 · 역할**: `온프레미스 객체 스토리지` — 온프레미스·폐쇄망·L5 통합 환경에서 원본 PDF·4종 산출물·재현 번들을 S3 API로 저장
- **공식 문서 루트**: [https://min.io/docs/minio/linux/developers/python/minio-py.html](https://min.io/docs/minio/linux/developers/python/minio-py.html)
- **오픈소스 저장소 (고정 기준 `5d3f09ccb5179b4102c00fe8bddb71564bb69e86`)**: [https://github.com/minio/minio-py](https://github.com/minio/minio-py)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`platform/src/media_platform/storage.py`](../../platform/src/media_platform/storage.py) | MinioStorage(StoragePort): put_object/get_object + 명시적 release_conn() + CWE-22 경로 검증 |
| [`docker-compose.yml`](../../docker-compose.yml) | MinIO 서버 컨테이너 및 /minio/health/live 헬스체크 |
| [`deploy/k8s/configmap.yaml`](../../deploy/k8s/configmap.yaml) | 온프레미스 Kubernetes 기본 스토리지 백엔드(minio:9000) |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **MinIO Python SDK API 레퍼런스** | [바로가기](https://min.io/docs/minio/linux/developers/python/API.html) | AWS SigV4 서명 기반 S3 프로토콜로 스트리밍 객체 업로드·다운로드 수행 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **minio-py Minio 클라이언트 (minio/minio.py)** | [소스 코드 보기](https://github.com/minio/minio-py/blob/5d3f09ccb5179b4102c00fe8bddb71564bb69e86/minio/minio.py#L89-L119) | urllib3 커넥션 풀·SigV4 서명·멀티파트 업로드를 조율하는 S3 클라이언트 |
| **MinIO 서버 PutObjectHandler (cmd/object-handlers.go)** | [소스 코드 보기](https://github.com/minio/minio/blob/RELEASE.2025-10-15T17-29-55Z/cmd/object-handlers.go#L1793-L1823) | S3 PUT 요청을 검증하고 삭제 코딩(Erasure Coding) 스토리지 레이어에 원자적으로 기록 |

---

## Google Cloud Storage & google-cloud-storage (`google-cloud-storage 3.18.1`)

- **분류 · 역할**: `클라우드 객체 스토리지 · 카나리 공유 상태 · tfstate` — 문서·산출물 영구 저장, 90/30/7일 수명주기 자동 정리, S08 카나리 리비전 간 작업 상태 공유, Terraform 원격 상태
- **공식 문서 루트**: [https://cloud.google.com/storage/docs](https://cloud.google.com/storage/docs)
- **오픈소스 저장소 (고정 기준 `ab4997ce0f7b85947e84b226bd0edf6d714a946a`)**: [https://github.com/googleapis/python-storage](https://github.com/googleapis/python-storage)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`platform/src/media_platform/storage.py`](../../platform/src/media_platform/storage.py) | GcsStorage 어댑터 + roles/storage.objectUser 최소 권한 list_blobs(max_results=1) 헬스체크 |
| [`deploy/gcp/main.tf`](../../deploy/gcp/main.tf) | uniform_bucket_level_access, public_access_prevention=enforced, 3종 수명주기 자동 삭제 규칙 |
| [`gateway-fastapi/src/gateway_fastapi/routes/documents.py`](../../gateway-fastapi/src/gateway_fastapi/routes/documents.py) | S08 카나리 리비전 간 공유 작업 스냅샷(jobs/state/{job_id}.json) 폴백 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **객체 수명주기 관리 (Object Lifecycle Management)** | [바로가기](https://cloud.google.com/storage/docs/lifecycle) | 현행 90일·비현행 30일/3버전·미완료 멀티파트 7일 자동 삭제로 스토리지 과금 억제 |
| **균일한 버킷 수준 액세스 (Uniform Bucket-Level Access)** | [바로가기](https://cloud.google.com/storage/docs/uniform-bucket-level-access) | 레거시 객체 ACL을 차단하고 IAM 정책 단일 경로로 최소 권한 통제 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **google-cloud-storage Python Client (client.py)** | [소스 코드 보기](https://github.com/googleapis/python-storage/blob/ab4997ce0f7b85947e84b226bd0edf6d714a946a/google/cloud/storage/client.py#L77-L107) | ADC/OIDC 자격 증명과 재시도 가능한 JSON/XML API 요청 세션을 관리 |
| **Terraform Google Provider Storage Bucket 리소스** | [소스 코드 보기](https://github.com/hashicorp/terraform-provider-google/blob/v8.12.0/google/services/storage/resource_storage_bucket.go#L70-L100) | 버킷 수명주기 규칙·공개 차단·버전 관리를 선언적으로 프로비저닝 |
