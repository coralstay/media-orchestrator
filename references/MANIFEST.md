---
title: references-manifest
description: media-orchestrator 도큐먼트 파이프라인 구현에 참조하는 도서·공식 문서·오픈소스 원천 코드 목록
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-19'
---

# References Manifest

이 디렉터리(`references/`)의 실데이터(`books/`, `official-docs/`, `oss-src/`)는 공개(`PUBLIC`) GitHub 저장소 보호를 위해 `.gitignore`와 `.source-header.json`에서 제외되어 있으며, 이 문서(`references/MANIFEST.md`)만 Git으로 추적합니다.

- **참조 도서**: 총 44권 (`~/githubs/freeride/*/contents` 상대 심볼릭 링크)
- **공식 문서**: 총 71건 (로컬 심볼릭 링크 + 오픈소스 공식 `docs/` + Google Cloud Platform 공식 문서; 2절 표 전수 집계 일치)
- **오픈소스 참고 코드**: 총 34개 (워크스페이스 기존 번들 심볼릭 링크 + 얕은 복제 `depth=1`)

---

## 1. 참조 도서 (`references/books/`)

### `cloud-devops` (7권)

- `Building-Secuire-And-Reliable-System`
- `Cloud-Native`
- `Docker-Deep-Dive`
- `The-Kubernetes-book-2023-Edition`
- `데브옵스-엔지니어를-위한-실전-관찰-가능성-엔지니어링`
- `이펙티브-데브옵스-2nd`
- `프로메테우스-오픈소스-모니터링-시스템`

### `coding-style-refactoring-principles` (13권)

- `Apache-Jmenter-오픈소스로-대용량-웹-서비스-성능-테스트하기`
- `Code-Complete-2`
- `굳코드-배드코드`
- `도메인-주도-개발-시작하기`
- `리팩터링-2판`
- `만들면서-배우는-클린아키텍처`
- `서비스-디자인-패턴`
- `실용주의-프로그래머`
- `오브젝트`
- `유닛-테스팅-단위-테스트`
- `읽기-쉬운-코드`
- `클린-소프트웨어`
- `테스트-주도-개발`

### `databases` (5권)

- `SQL-안티패턴`
- `실용-SQL`
- `오라클-성능-고도화-원리와-해법-아키텍처-및-트랜잭션-동시성제어`
- `오라클-성능-고도화-해법-인덱스와-조인`
- `친절한-SQL-튜닝`

### `handcrafted-python` (5권)

- `An-Introduction-to-Information-Retrieval`
- `CPython-앤-AI-툴콜링-핸드크래프티드`
- `LLM을-활용한-실전-AI-애플리케이션-개발`
- `flunt-python`
- `클로드-코드-제대로-시작하기`

### `learning` (3권)

- `Docs-for-Developers`
- `개발자를-위한-글쓰기-가이드`
- `개발자의-글쓰기`

### `networking` (2권)

- `HTTP-완벽-가이드`
- `디지털-멀티미디어`

### `software-architecture` (9권)

- `Design-Patterns-for-Cloud-Native-Application`
- `Fundermentals-of-Software-Architecture`
- `System-Design-Interview`
- `The-Art-Of-Scalability`
- `restful-api`
- `데이터-중심-어플리케이션-설계`
- `모던-API-아키텍처-설계-전략`
- `소프트웨어-아키텍처-The-Hard-Parts`
- `웹-개발자를-위한-대규모-서비스를-지탱하는-기술`

---

## 2. 공식 문서 (`references/official-docs/`)

| 항목 | 연결 방식 |
| :--- | :--- |
| `alembic-docs` | `symlink -> ../oss-src/alembic/docs` |
| `celery-docs` | `symlink -> ../oss-src/celery/docs` |
| `docker-docs` | `symlink -> ../../../freeride/.opensource/docker-docs` |
| `docker-docs-md` | `symlink -> ../../../freeride/cloud-devops/contents/Docker - docs.docker.com.md` |
| `docling-docs` | `symlink -> ../oss-src/docling/docs` |
| `fastapi-docs` | `symlink -> ../oss-src/fastapi/docs` |
| `freeride-official-docs-index.md` | `symlink -> ../../../freeride/references/OFFICIAL_DOCS_AND_SOURCES.md` |
| `gcp/artifact-registry-docker.html` | `file (197297B)` |
| `gcp/cloud-logging-structured.html` | `file (181958B)` |
| `gcp/cloud-run-jobs.html` | `file (290987B)` |
| `gcp/cloud-run-overview.html` | `file (242766B)` |
| `gcp/cloud-run-worker-pools.html` | `file (284716B)` |
| `gcp/cloud-sql-postgres-connect-run.html` | `file (445454B)` |
| `gcp/cloud-storage-python-reference.html` | `file (286091B)` |
| `gcp/memorystore-redis-connect-run.html` | `file (223740B)` |
| `gcp/python-docs-samples` | `symlink -> ../../oss-src/gcp-python-docs-samples` |
| `google-cloud-storage-docs` | `symlink -> ../oss-src/google-cloud-storage/docs` |
| `kombu-docs` | `symlink -> ../oss-src/kombu/docs` |
| `kubernetes-docs-md` | `symlink -> ../../../freeride/cloud-devops/contents/Kubernetes - kubernetes.io.md` |
| `kubernetes-website` | `symlink -> ../../../freeride/.opensource/kubernetes-website` |
| `minio-py-docs` | `symlink -> ../oss-src/minio-py/docs` |
| `opentelemetry-python-docs` | `symlink -> ../oss-src/opentelemetry-python/docs` |
| `opentelemetry-specification` | `symlink -> ../../../freeride/.opensource/opentelemetry-specification` |
| `podman-docs` | `symlink -> ../../../freeride/cloud-devops/contents/docs-podman-io-en-stable` |
| `psycopg-docs` | `symlink -> ../oss-src/psycopg/docs` |
| `pydantic-docs` | `symlink -> ../oss-src/pydantic/docs` |
| `pymupdf-docs` | `symlink -> ../oss-src/pymupdf/docs` |
| `pypdf-docs` | `symlink -> ../oss-src/pypdf/docs` |
| `rabbitmq-docs` | `symlink -> ../oss-src/rabbitmq-website/docs` |
| `redis-py-docs` | `symlink -> ../oss-src/redis-py/docs` |
| `sqlalchemy-docs` | `symlink -> ../oss-src/sqlalchemy/doc` |
| `sqlite-doc` | `symlink -> ../../../freeride/.opensource/sqlite-doc` |
| `structlog-docs` | `symlink -> ../oss-src/structlog/docs` |
| `uvicorn-docs` | `symlink -> ../oss-src/uvicorn/docs` |
| `valkey-doc` | `symlink -> ../oss-src/valkey-doc` |
| `standards/rfc9110-http-semantics.txt` | `IETF RFC 9110 HTTP Semantics (503KB)` |
| `standards/rfc9111-http-caching.txt` | `IETF RFC 9111 HTTP Caching (84KB)` |
| `standards/rfc9112-http11.txt` | `IETF RFC 9112 HTTP/1.1 (110KB)` |
| `standards/rfc9113-http2.txt` | `IETF RFC 9113 HTTP/2 (192KB)` |
| `standards/rfc9114-http3.txt` | `IETF RFC 9114 HTTP/3 (155KB)` |
| `standards/rfc9457-problem-details.txt` | `IETF RFC 9457 Problem Details for HTTP APIs (34KB)` |
| `standards/rfc8288-web-linking.txt` | `IETF RFC 8288 Web Linking / Link Header (51KB)` |
| `standards/rfc9110-idempotency-draft.txt` | `IETF draft-ietf-httpapi-idempotency-key-header (23KB)` |
| `standards/fielding-2000-rest-chapter5.html` | `Roy Fielding REST Dissertation Chapter 5 (53KB)` |
| `standards/grpc-protocol-http2.md` | `gRPC over HTTP/2 Core Specification (16KB)` |
| `standards/grpc-status-codes.md` | `gRPC Standard Status Codes (9KB)` |
| `standards/grpc-health-checking.md` | `gRPC Health Checking Protocol v1 (3KB)` |
| `standards/protobuf-style-guide.html` | `Protocol Buffers Official Style Guide (72KB)` |
| `standards/protobuf-proto3-guide.html` | `Protocol Buffers Language Guide proto3 (192KB)` |
| `standards/google-aip-121-resource-oriented.md` | `Google AIP-121 Resource-Oriented Design (9KB)` |
| `standards/google-aip-154-etags.md` | `Google AIP-154 Resource Freshness Validation ETags (5KB)` |
| `standards/google-aip-155-idempotency.md` | `Google AIP-155 Request Identification / Idempotency (4KB)` |
| `standards/google-aip-158-pagination.md` | `Google AIP-158 Pagination (9KB)` |
| `standards/google-aip-193-errors.md` | `Google AIP-193 Errors (22KB)` |
| `testing-standards/iso-29119-overview.html` | `ISO/IEC/IEEE 29119 Software Testing Standard Overview (48KB)` |
| `testing-standards/istqb-ctfl-v4-overview.html` | `ISTQB CTFL v4.0 Testing & DevOps Standard Overview (202KB)` |
| `testing-standards/martinfowler-test-pyramid.html` | `Practical Test Pyramid Reference (114KB)` |
| `testing-standards/google-testing-blog-just-say-no-to-e2e.html` | `Google Testing Blog: Test Size & Pyramid Ratio (377KB)` |
| `testing-standards/owasp-api-security-top10-2023.md` | `OWASP API Security Top 10 2023 (4KB)` |
| `testing-standards/owasp-asvs-v5-encoding.md` | `OWASP ASVS v5.0 V1 Encoding & Sanitization (13KB)` |
| `testing-standards/owasp-asvs-v5-validation.md` | `OWASP ASVS v5.0 V2 Validation & Business Logic (7KB)` |
| `testing-standards/owasp-asvs-v5-api.md` | `OWASP ASVS v5.0 V4 API & Web Service (7KB)` |
| `testing-standards/owasp-asvs-v5-files.md` | `OWASP ASVS v5.0 V5 File Handling (5KB)` |
| `testing-standards/owasp-asvs-v5-auth.md` | `OWASP ASVS v5.0 V6 Authentication (23KB)` |
| `testing-standards/owasp-asvs-v5-authz.md` | `OWASP ASVS v5.0 V8 Authorization (6KB)` |
| `testing-standards/owasp-asvs-v5-logging.md` | `OWASP ASVS v5.0 V16 Security Logging & Error Handling (8KB)` |
| `testing-standards/nist-ssdf-sp800-218-overview.html` | `NIST SP 800-218 Secure Software Development Framework (59KB)` |
| `testing-standards/slsa-v1-levels.html` | `SLSA v1.0 Supply-chain Build Levels (26KB)` |
| `testing-standards/slsa-v1-requirements.html` | `SLSA v1.0 Build & Provenance Requirements (32KB)` |
| `testing-standards/slsa-v1-threats.html` | `SLSA v1.0 Supply-chain Threats (41KB)` |
| `testing-standards/cyclonedx-spec-overview.html` | `OWASP CycloneDX SBOM Standard Specification (37KB)` |

---

## 3. 오픈소스 참고 코드 (`references/oss-src/`)

| 저장소 | 방식 · 커밋 | 원본 경로 / 원격 주소 |
| :--- | :--- | :--- |
| `alembic` | `git@412137e` | `https://github.com/sqlalchemy/alembic.git` |
| `celery` | `git@0e500e0` | `https://github.com/celery/celery.git` |
| `containerd` | `workspace-symlink` | `../../../freeride/.opensource/containerd` |
| `cpython` | `workspace-symlink` | `../../../freeride/.opensource/cpython` |
| `docker-compose` | `workspace-symlink` | `../../../opensource/in-use/docker-compose/current` |
| `docling` | `git@8020a63` | `https://github.com/docling-project/docling.git` |
| `fastapi` | `git@a11076c` | `https://github.com/fastapi/fastapi.git` |
| `gcp-python-docs-samples` | `git@d79b3b9` | `https://github.com/GoogleCloudPlatform/python-docs-samples.git` |
| `gitleaks` | `workspace-symlink` | `../../../opensource/in-use/gitleaks/current` |
| `google-cloud-storage` | `git@ab4997c` | `https://github.com/googleapis/python-storage.git` |
| `k6` | `workspace-symlink` | `../../../opensource/in-use/k6/current` |
| `kombu` | `git@4718dbb` | `https://github.com/celery/kombu.git` |
| `kubernetes` | `workspace-symlink` | `../../../freeride/.opensource/kubernetes` |
| `minio-py` | `git@5d3f09c` | `https://github.com/minio/minio-py.git` |
| `moby` | `workspace-symlink` | `../../../freeride/.opensource/moby` |
| `opentelemetry-python` | `git@dafdd76` | `https://github.com/open-telemetry/opentelemetry-python.git` |
| `podman` | `workspace-symlink` | `../../../opensource/in-use/podman/current` |
| `postgres` | `workspace-symlink` | `../../../freeride/.opensource/postgres` |
| `prometheus` | `workspace-symlink` | `../../../freeride/.opensource/prometheus` |
| `psycopg` | `git@62c5298` | `https://github.com/psycopg/psycopg.git` |
| `pydantic` | `git@fbe42e1` | `https://github.com/pydantic/pydantic.git` |
| `pymupdf` | `git@53cac51` | `https://github.com/pymupdf/PyMuPDF.git` |
| `pypdf` | `git@0ccd760` | `https://github.com/py-pdf/pypdf.git` |
| `rabbitmq-website` | `git@e68d94e` | `https://github.com/rabbitmq/rabbitmq-website.git` |
| `redis-py` | `git@6f5fd04` | `https://github.com/redis/redis-py.git` |
| `ruff` | `workspace-symlink` | `../../../opensource/in-use/ruff/current` |
| `sqlalchemy` | `git@9a038af` | `https://github.com/sqlalchemy/sqlalchemy.git` |
| `sqlfluff` | `workspace-symlink` | `../../../opensource/in-use/sqlfluff/current` |
| `sqlite` | `workspace-symlink` | `../../../freeride/.opensource/sqlite` |
| `structlog` | `git@41cbe4d` | `https://github.com/hynek/structlog.git` |
| `terraform` | `workspace-symlink` | `../../../freeride/.opensource/terraform` |
| `trivy` | `workspace-symlink` | `../../../opensource/in-use/trivy/current` |
| `uvicorn` | `git@e6a0bee` | `https://github.com/Kludex/uvicorn.git` |
| `valkey-doc` | `git@e7ffe74` | `https://github.com/valkey-io/valkey-doc.git` |
