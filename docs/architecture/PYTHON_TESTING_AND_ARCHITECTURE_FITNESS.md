---
title: python-testing-and-architecture-fitness
description: Java(JUnit·ArchUnit·Testcontainers·PIT·JaCoCo)와 대응하는 Python 9계층 테스트 피라미드 및 아키텍처 피트니스 학습 가이드
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-19'
---

# Python 9계층 테스트 피라미드와 아키텍처 피트니스 학습 가이드

이 문서는 Java 백엔드 진영의 계층적 테스트 문화(`JUnit 5`, `ArchUnit`, `@WebMvcTest`, `Testcontainers`, `OpenAPI` 계약 테스트, `Playwright` / `k6`, `PIT` 변이 테스트, `JaCoCo` 분기 커버리지)를 Python 백엔드에 그대로 옮겨 **코드 성숙도와 아키텍처 규율을 자동으로 강제하는 이유와 방법**을 설명합니다.

참고 도서 (`references/MANIFEST.md`):
- 『단위 테스트 (Unit Testing: Principles, Practices, and Patterns)』 — 회귀 방지, 리팩터링 내성, 빠른 피드백, 유지보수성의 4대 기둥
- 『만들면서 배우는 클린아키텍처 (Get Your Hands Dirty on Clean Architecture)』 — 헥사고날 계층 경계와 의존성 역전
- 『소프트웨어 아키텍처 The Hard Parts』 — 아키텍처 피트니스 함수(Architecture Fitness Function) *(참고: 구판의 `MANIFEST.md` 미등재 도서 표기 정리)*
- 『Building Secure and Reliable Systems』 — 실패 격리, 보안 경계 검증, 카오스·부하 시험

---

## 1. 왜 테스트를 9개 계층으로 나누는가 (`Why · How · Verify · Limit`)

1. **왜 필요한가 (`Why`)**
   - Python은 정적 컴파일 단계가 없고 모듈 간 `import` 제약을 언어 차원에서 막아주지 않습니다. 테스트가 단위 테스트 몇 개와 수동 실행에만 머무르면, 웹 프레임워크(`FastAPI`) 코드가 순수 도메인 코어(`document_core`)로 침투하거나, OpenAPI 응답 형식이 몰래 바뀌거나, 실패 격리 대기열(`Dead Letter Queue`) 경로가 운영 장애 때 처음 실행되는 문제가 발생합니다.
   - Java 진영이 `ArchUnit`, `@WebMvcTest`, `Testcontainers`, `PIT`로 계층별 결함을 조기에 차단하듯, Python에서도 **"어느 결함을 어느 계층에서 가장 싸고 확실하게 잡을 것인가"**를 명시적 계층으로 분리해야 합니다.
2. **어떻게 동작하는가 (`How`)**
   - 모든 테스트 함수에 8개 `pytest` 계층 마커(`unit`, `arch`, `slice`, `contract`, `integration`, `e2e`, `nfr`, `mutation`) 중 하나 이상을 강제 부여하고, 9번째 계층인 `coverage`(줄·분기 커버리지)와 함께 `Makefile`·`GitHub Actions` 파이프라인에 단계별로 연결합니다.
   - 로컬 개발 중에는 컨테이너가 필요 없는 빠른 계층(`L1~L4`, 수 초 이내)을 상시 실행하고, 배포 전·CI에서는 실제 인프라·부하·변이·커버리지 계층(`L5~L9`)을 실행합니다.
3. **무엇으로 확인하는가 (`Verify`)**
   - `make test` (`L1~L4` 일괄 통과), `make test-arch` (`ARCH-01`~`ARCH-04` 0건 위반), `make test-integration` (`L5`), `make test-e2e` (`L6`), `make test-nfr` (`L7`), `make test-mutation` (`L8`, 75% 이상), `make test-coverage` (`L9`, `coverage.py` 줄+분기 합산 커버리지 `--cov-fail-under=80` — `VERIFICATION_REPORT.md` 실측 합산 `85.38%`, 순수 분기 커버리지 `72.85%`).
4. **어디까지이고 대가·한계는 무엇인가 (`Limit`)**
   - 정적 `Abstract Syntax Tree (추상 구문 트리)` 기반 아키텍처 테스트(`L2`)는 `importlib.import_module("...")` 같은 문자열 동적 임포트까지는 잡지 못합니다.
   - 변이 테스트(`L8`)는 실행 시간이 길므로 전체 저장소가 아닌 보안·입구 경계 핵심 모듈(`preflight.py`)에 집중 적용합니다.

---

## 2. Java ↔ Python 테스트 계층 1:1 대조표

| 계층 | 이름 | Java 진영 대표 도구 | 이 프로젝트의 Python 대응 구현 | 실행 명령 | 핵심 목적 (잡아내는 결함) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **L1** | 단위 · 속성 테스트 (`unit`) | `JUnit 5`, `AssertJ`, `jqwik` | `pytest -m unit` + `Hypothesis` 속성 기반 테스트 | `make test-unit` | 순수 비즈니스 규칙, 상태 전이표, 정규화, 보안 게이트, 임의 입력 불변식 |
| **L2** | 아키텍처 피트니스 (`arch`) | `ArchUnit` | `tests/architecture/test_architecture_fitness.py` (`ast` + Tarjan 알고리즘) | `make test-arch` | 계층 역방향 `import`, 순환 의존성(`SCC`), 테스트 마커 누락, 과도한 모듈 결합도 |
| **L3** | 슬라이스 테스트 (`slice`) | `@WebMvcTest`, `MockMvc`, `WireMock` | `FastAPI TestClient`, `httpx.MockTransport`, 가짜 저장소·디스패처 | `make test-slice` | HTTP 라우팅, `413` 용량 초과, `Idempotency-Key`, 보안 헤더, `vLLM` HTTP 재시도 분류 |
| **L4** | 계약 테스트 (`contract`) | `Spring Cloud Contract`, `OpenAPI Diff` | `tests/contract/test_openapi_and_pmd_contract.py` + `contracts/openapi/document-v1.openapi.json` | `make test-contract` | 외부 API 스펙 무단 변경(Breaking Change), 포터블 마크다운(`.pmd.md`) 6대 불변식 |
| **L5** | 통합 테스트 (`integration`) | `@DataJpaTest` + `Testcontainers` | `tests/integration/test_postgres_minio_integration.py` (실제 `PostgreSQL` + `Alembic` + `MinIO` + `Redis`) | `make test-integration` | 실제 마이그레이션, `SELECT FOR UPDATE` 동시성, S3 오브젝트 저장, Redis 세마포어 |
| **L6** | 종단간 테스트 (`e2e`) | `Playwright` / `RestAssured` 전체 스택 | `tests/e2e/test_full_stack_e2e.py` (`docker-compose` 블랙박스) | `make test-e2e` | 실제 업로드 → RabbitMQ → Celery 워커 → 포터블 마크다운 다운로드 · 악성 PDF 차단 · 재현 번들 |
| **L7** | 비기능 테스트 (`nfr`) | `OWASP Dependency-Check`, `JMeter`, `k6` | `Ruff S`(Bandit), `gitleaks`, `Trivy`, `Checkov`, `k6` 부하 테스트 | `make test-nfr` | 코드 취약점, 비밀 키 유출, 인프라 오설정, 대량 문서 동시 업로드 `p95` 지연 및 실패율 |
| **L8** | 변이 테스트 (`mutation`) | `PIT (Pitest)` | `mut-audit.py` (AST 연산자·조건 변이 주입) | `make test-mutation` | 줄 커버리지 숫자만 높고 실제 단언(`assert`)이 부실한 "가짜 테스트" 색출 |
| **L9** | 줄·분기 커버리지 (`coverage`) | `JaCoCo` + `SonarQube` | `pytest-cov --cov-branch --cov-fail-under=80` + `SonarQube` | `make test-coverage` | 테스트되지 않은 `if/else` 분기 누락 방지 및 품질 게이트 시각화 |

---

## 3. Python판 `ArchUnit` (`L2`)은 정확히 무엇을 검사하는가

파일 위치: `tests/architecture/test_architecture_fitness.py`

Java의 `ArchUnit`이 컴파일된 바이트코드를 읽어 패키지 의존성을 검증하듯, Python에서는 표준 라이브러리 `ast.parse()`로 모든 `.py` 파일의 `Abstract Syntax Tree (추상 구문 트리)`를 파싱해 4가지 피트니스 규칙을 검증합니다.

```mermaid
flowchart TD
  GW["gateway_fastapi (HTTP 입구)"] --> PL["media_platform (PostgreSQL · MinIO/GCS · Redis · 관측)"]
  GW --> CT["media_contracts (단일 스키마 계약)"]
  WK["document_worker (Celery · 하위 프로세스 격리)"] --> DC["document_core (순수 문서 처리 코어)"]
  WK --> PL
  WK --> CT
  DC --> CT
  PL --> CT
```

1. **`ARCH-01` 계층 의존성 방향 위반 차단 (`test_arch_01_layer_dependency_boundaries`)**
   - `media_contracts`: 내부 다른 패키지 및 `fastapi`, `celery`, `sqlalchemy`, `redis`, `minio`, `google` 모두 임포트 금지.
   - `document_core`: `media_contracts` 외에 `media_platform`, `gateway_fastapi`, `document_worker` 및 모든 웹·큐·데이터베이스 프레임워크 임포트 금지. (순수 코어를 독립 라이브러리나 오프라인 `doc-repro` 명령줄 도구로 그대로 실행하기 위함)
   - `media_platform`: `document_core`, `gateway_fastapi`, `document_worker`, `fastapi`, `celery` 임포트 금지.
   - `gateway_fastapi`: `document_worker`, `document_core`, `pymupdf`, `pypdf` 직접 임포트 금지. (게이트웨이가 직접 PDF를 파싱하거나 워커 함수를 직접 호출하면 이벤트 루프 블로킹과 결합이 발생하므로, Celery 작업 이름 문자열 `"document_worker.process_document"`로만 비동기 위임)
   - `document_worker`: `gateway_fastapi`, `fastapi`, `uvicorn` 임포트 금지.
2. **`ARCH-02` 순환 의존성 0건 강제 (`test_arch_02_zero_cyclic_dependencies`)**
   - `Tarjan Strongly Connected Components (타잔 강결합 요소)` 알고리즘으로 전체 모듈 임포트 그래프를 검사해 크기 2 이상의 순환 고리가 1건이라도 생기면 테스트를 실패시킵니다.
3. **`ARCH-03` 테스트 계층 마커 전수 감사 (`test_arch_03_every_test_function_has_valid_layer_marker`)**
   - 저장소 내 모든 `test_*.py` 파일을 파싱해, `@pytest.mark.<계층>` 또는 `pytestmark = pytest.mark.<계층>`이 빠진 "무소속 테스트"가 들어오는 것을 차단합니다.
4. **`ARCH-04` 모듈 팬아웃 상한 (`test_arch_04_module_internal_fanout_budget`)**
   - 단일 모듈이 내부 하위 모듈을 12개 초과해 직접 끌어다 쓰는 "신 객체(God Module)" 징후를 조기 차단합니다. 실제로 `orchestrator.py`가 초기에 팬아웃 14로 이 규칙에 걸렸고, 패키지 파사드(`document_core.extractors`, `document_core.vlm`, `document_core.structuring`)로 정리해 구조가 깨끗해졌습니다.

---

## 4. 새 기능을 작성할 때 테스트 배치 의사결정 기준

직접 코드를 다시 타이핑하며 기능을 확장할 때는 아래 순서대로 테스트를 결정하면 됩니다.

1. **네트워크·디스크·데이터베이스 없이 입력 → 출력만 검증할 수 있는가?**
   - 예: 상태 전이 규칙, PDF 바이트 검사, 정규화, 포터블 마크다운 직렬화 → **`L1 (@pytest.mark.unit)`**
   - 특히 "어떤 문자열을 넣어도 절대 깨지면 안 되는 불변식"(예: 호스트 절대 경로 노출 금지, NFD 자모 정규화)은 `Hypothesis`의 `@given(...)`으로 속성 기반 테스트를 작성합니다.
2. **HTTP 요청/응답 형식, 오류 코드, 미들웨어, 외부 API HTTP 상태 코드 분기를 검증하는가?**
   - 예: 413 용량 제한, 멱등성 키, vLLM 429 `Retry-After` 파싱 → **`L3 (@pytest.mark.slice)`** (`FastAPI TestClient` 또는 `httpx.MockTransport` 사용, 외부 프로세스 기동 없음)
3. **외부 소비자(클라이언트·코어 팀·검색 증강 생성 파이프라인)와의 약속(스펙)을 검증하는가?**
   - 예: OpenAPI JSON 스냅샷 일치, `.pmd.md` 6대 불변식 → **`L4 (@pytest.mark.contract)`**
   - 의도적으로 API 스펙을 바꾼 경우에는 `make contract-update`로 계약 스냅샷을 갱신하고 코드 리뷰에서 변경 근거를 확인합니다.
4. **실제 PostgreSQL 잠금(`SELECT FOR UPDATE`), Alembic 마이그레이션, MinIO 버킷, Redis 원자 카운터를 검증하는가?**
   - → **`L5 (@pytest.mark.integration)`** (`MEDIA_ORCH_RUN_INTEGRATION=1` 환경에서 실제 컨테이너 대상 실행)
5. **사용자가 파일을 올려 최종 결과(`.pmd.md`)를 받기까지 전 구간 배선을 검증하는가?**
   - → **`L6 (@pytest.mark.e2e)`** (`MEDIA_ORCH_E2E_URL=http://127.0.0.1:8000` 블랙박스 HTTP 호출만 사용)

---

## 5. CI/CD 품질 게이트와의 연결 구조

가계부 웹 프로젝트(`react-next-spring-postgresql-terraform-aws`)와 동일한 도구 철학을 Python·Google Cloud Platform 환경에 맞춰 확장했습니다.

| 워크플로우 파일 | 실행 도구 | 감지하는 위험 |
| :--- | :--- | :--- |
| `.github/workflows/ci.yml` | `Ruff` + `L1~L4` + `Terraform validate/test` + 프론트엔드(`Vitest`·빌드) + `L9(pytest-cov ≥ 80%)` + `L5~L6(docker-compose)` (`source-header`·`L8 mut-audit`·`k6`는 로컬 `Makefile` 게이트로 실행) | 기능 회귀, 아키텍처 침범, 계약 깨짐, 인프라 구문 오류, 커버리지 저하 |
| `.github/workflows/security.yml` | `gitleaks`, `Ruff S (Bandit)`, `Trivy` (컨테이너·파일시스템·설정 SARIF), `Checkov` (Terraform·Docker IaC) | 비밀 키 커밋, 안전하지 않은 파이썬 코드 위협(주입·경로 탈출·안전하지 않은 역직렬화), 컨테이너 CVE, 클라우드 보안 오설정 |
| `.github/workflows/sonar.yml` | `SonarQube Community` 서비스 컨테이너 + `coverage.xml` | 코드 스멜, 순환 복잡도, 중복 코드, 분기 커버리지 품질 게이트 |
| `.github/workflows/cost.yml` | `Infracost` (`deploy/gcp`, 월 `$10 USD` 상한 가드) | 클라우드 인프라 변경으로 인한 예상치 못한 과금 급증 |
| `.github/workflows/deploy.yml` | `Google Cloud Platform Workload Identity Federation (OIDC)` + `Trivy CVE exit-code=1` + `CycloneDX SBOM` + `SLSA v1.0 Build Provenance` + `acceptance_check.py` | 취약 이미지 배포 원천 차단, 공급망 출처 증명 및 배포 직후 자동 검수 |

---

## 6. 코드 작성 → 배포 → 운영 전 구간 국제 표준 추적 매트릭스

코드 레벨 단위 테스트부터 클라우드·온프레미스 배포 후 운영 검수까지 국제·산업 표준 5축(`ISO/IEC/IEEE 29119`, `ISTQB CTFL v4.0`, `OWASP ASVS v5.0 / API Top 10`, `NIST SP 800-218 SSDF`, `SLSA v1.0 / CycloneDX SBOM`)에 맞춰 파이프라인 종료 기준(Exit Criteria)을 매핑했습니다. 원본 참고 문서는 `references/official-docs/testing-standards/`에 보관되어 있습니다.

| 배포 파이프라인 단계 | 적용 국제·산업 표준 | 이 프로젝트의 자동 검증 구현 | 통과 종료 기준 (Exit Criteria) |
| :--- | :--- | :--- | :--- |
| **1. 정적 분석 · 시프트-레프트 보안** | `ISO/IEC/IEEE 29119-4` (Static), `OWASP ASVS v5.0`, `NIST SSDF PW.7` | `Ruff` (`S` Bandit 규칙 + 순환 복잡도 ≤ 10), `source-header --strict`, `gitleaks`, `actionlint`, `Checkov`, `Trivy config` | 코드 오류·비밀 유출 0건, 정적 취약점 0건 |
| **2. 컴포넌트 · 아키텍처 · 계약 검증 (`L1~L4`)** | `ISO/IEC/IEEE 29119-2/4` (경계값·상태전이·동등분할), `ISTQB` Test Pyramid | `pytest -m "unit or arch or slice or contract"` (`Hypothesis` 속성 테스트 + Python `ArchUnit` + `FastAPI`/`gRPC` 슬라이스 + `OpenAPI`/`Proto3`/`DLX` 계약) | 전 계층 100% 통과, 아키텍처 위반·순환 의존 0건 |
| **3. 단언 강도 · 커버리지 (`L8~L9`)** | `ISO/IEC/IEEE 29119-4` (Decision/Branch Coverage), Fault Injection | `mut-audit.py` AST 변이 테스트(`preflight.py`, `make test-mutation`), `pytest-cov --cov-branch --cov-fail-under=80`, `SonarQube` | 변이 점수 ≥ 75%, `coverage.py` 줄+분기 합산 커버리지 ≥ 80% *(단독 분기 실측 `72.85%` 별도 기록)* |
| **4. 시스템 통합 · 종단간 · 용량 (`L5~L7`)** | `ISO/IEC/IEEE 29119-2` (Integration · System), `ISO/IEC 25010` (성능 효율성·신뢰성) | 실제 `PostgreSQL 17`·`RabbitMQ 4`·`Redis 7`·`MinIO` 통합(`L5`), 블랙박스 E2E(`L6`), `k6` 부하 벤치마크(`L7`) | E2E 100% 통과, `k6` 성공률 ≥ 98% · HTTP `p95` < 2s · 완료 `p95` < 15s |
| **5. 빌드 공급망 · 아티팩트 무결성** | `SLSA v1.0`, `NIST SP 800-218 (PS.2/PS.3)`, `OWASP CycloneDX` | `Dockerfile` 비루트(`10001`), `trivy image --exit-code 1` (0 HIGH/CRITICAL CVE), `CycloneDX SBOM` (`make sbom`), `actions/attest-build-provenance@v2` | 고정 가능 HIGH/CRITICAL CVE 0건, SBOM 및 SLSA 출처 증명 생성 |
| **6. 배포 직후 인수 · 시프트-라이트 관측** | `ISO/IEC/IEEE 29119-2` (Acceptance), `Continuous Delivery` Smoke/Synthetic, `OWASP ASVS V16` | `deploy/onprem/acceptance_check.py` (헬스 + 정상 `.pmd.md` + 악성 차단 + 메트릭), `Prometheus` 7대 이상·보안 알림 + `Alertmanager` | `acceptance_check.py` `passed: true` (`exit 0`), 7대 알림 규칙 `health=ok` |
