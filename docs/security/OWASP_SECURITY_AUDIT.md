---
title: owasp_security_audit
description: media-orchestrator OWASP Top 10 · API Security Top 10 · STRIDE 위협 통제 및 공급망 보안 감사 리포트
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---
<!--
[왜] 형제 프로젝트(settlebook)와 동일한 문서 체계로 아키텍처·데이터베이스·API·운영 가이드와 별도의 전용 보안 감사 기록을 제공해,
  인증 분리·악성 PDF 방어·컨테이너·공급망 통제의 실제 코드와 검증 테스트를 단일 문서에서 감사할 수 있게 한다.
[동작] OWASP Web/API Top 10 항목별 코드 통제 위치, 자동 검증 테스트, CI 보안 게이트 및 잔여 한계를 대조 정리한다.
[확인] source-header lint --strict, make test, make test-mutation, .github/workflows/security.yml 게이트로 검증한다.
[한계] 외부 제3자 침투 테스트는 수행하지 않았으며, 코드 정적 분석·단위/슬라이스/변이/컨테이너/IaC 자동 게이트 기준 감사 기록이다.
-->

# OWASP 보안 감사 및 공급망 통제 리포트 (`media-orchestrator`)

이 문서는 `media-orchestrator`의 외부 HTTP 게이트웨이(`gateway-fastapi`), PDF 업로드 정적 프론트엔드(`frontend`), 순수 문서 처리 코어(`document-core`), 비동기 워커(`worker-document`), 인프라·배포 파이프라인(`deploy/gcp/`, `.github/workflows/`)에 적용된 보안 통제를 **OWASP Top 10 / OWASP API Security Top 10** 및 **STRIDE** 기준으로 대조한 감사 기록입니다.

세부 프로토콜 계약과 `STRIDE` 위협 시나리오는 [`docs/architecture/API_STANDARDS_AND_STRIDE.md`](../architecture/API_STANDARDS_AND_STRIDE.md)를, 장애 방어 패턴은 [`docs/operations/PRODUCTION_FAILURE_DEFENSES.md`](../operations/PRODUCTION_FAILURE_DEFENSES.md)를 함께 참조합니다.

---

## 1. 감사 범위 및 신뢰 경계

| 신뢰 경계 | 진입 경로 | 통제 방식 |
| :--- | :--- | :--- |
| **브라우저 / 외부 클라이언트 → Cloud Run 게이트웨이** | `HTTPS` (`HTTP/2` · `HTTP/3`), `/`, `/docs`, `/v1/health`, `/readyz`, `/v1/documents/*` | 공개 조회 경로(`/`, `/docs`, `/v1`, `/v1/health`, `/readyz`)와 인증 필수 작업 경로(`/v1/documents/*`) 분리, `MEDIA_ORCH_AUTH_MODE=required`, 분당 60회 속도 제한(`429`) |
| **일반 클라이언트 vs 관리자 작업** | `/v1/documents/jobs*` vs `/redrive`, `/v1/documents/admin/audit-logs` | `MEDIA_ORCH_CLIENT_API_KEYS` · `MEDIA_ORCH_ADMIN_API_KEYS` 역할 분리, `hmac.compare_digest` 상수 시간 비교, `401` / `403` 차단 |
| **게이트웨이/워커 내부 gRPC 호출** | `DocumentEngineService` (`gRPC over HTTP/2`) | 별도 `MEDIA_ORCH_INTERNAL_SERVICE_TOKEN` (`x-service-token`) 검증, 누락·불일치 시 `UNAUTHENTICATED` |
| **신뢰할 수 없는 PDF 입력 → 네이티브 파서** | `POST /v1/documents/jobs` → `document-core` | 파서 진입 전 `preflight.py` 바이트 검사·심볼릭 링크·압축 폭탄 차단 + OS 하위 프로세스 타임아웃 격리 |

---

## 2. OWASP Top 10 & API Security Top 10 통제 감사표

| OWASP 범주 | 식별 위협 | 구현된 코드 통제 | 검증 근거 (테스트 · 게이트) |
| :--- | :--- | :--- | :--- |
| **API1 / A01: 접근 통제 취약점** | 미인증 문서 업로드, 일반 클라이언트 키로 관리자 재투입(`/redrive`)·감사 로그 조회 | `gateway-fastapi/src/gateway_fastapi/http_standards.py` (`enforce_api_auth`, `require_client_scope` vs `require_admin_scope`), Google Secret Manager 키 주입(`deploy/gcp/main.tf`) | `gateway-fastapi/tests/test_documents_api_slice.py::test_zero_trust_client_vs_admin_auth_separation` |
| **API2 / A07: 인증 취약점** | 타이밍 공격을 통한 API 키 추측, 내부 gRPC 무단 호출 | `hmac.compare_digest` 상수 시간 키 비교, `401` + `WWW-Authenticate` 응답, 내부 gRPC `x-service-token` 분리 | `test_zero_trust_client_vs_admin_auth_separation`, `test_grpc_engine_health_auth_inspect_and_process_over_http2_loopback` |
| **API3 / A03: 인젝션 · 악성 파일** | PDF `/JavaScript`·`/Launch`·`/OpenAction`·`/Java#53cript` 16진수 난독화 태그, 심볼릭 링크(`CWE-59`), `TarSlip` 압축 해제 경로 탈출 | `document-core` `preflight.py` (`os.lstat` 심볼릭 링크 거부, `pdf_byte_inspector` 16진수 정규화 탐지), `failure_bundle.py` `TarSlip` 경로 검증 | `document-core/tests/test_preflight_and_security.py`, `document-core/tests/test_repro_bundle.py::test_repro_bundle_blocks_tarslip_path_traversal`, `make test-mutation` |
| **API4: 무제한 자원 소비 (DoS)** | 대용량 업로드, `/FlateDecode` 압축 폭탄(`CWE-409`), 고해상도 픽셀 폭탄, 무한 폴링, GPU 추론 포화 | 256 KiB 청크 단위 용량 상한(`413`), `_check_decompression_bomb`, 페이지·픽셀 상한, 분당 60회 슬라이딩 윈도우(`429` + `Retry-After`), `RedisConcurrencyLimiter`, `VllmCircuitBreaker`, Cloud Run `max_instance_count=1` | `test_preflight_blocks_pdf_decompression_bomb`, `test_pipeline_blocks_encrypted_pdf_max_pages_and_pixel_bomb`, `test_sliding_window_rate_limit_enforces_429_and_exempts_health`, `benchmarks/k6/` |
| **API5 / A04: 동시성·상태 무결성** | 동시 관리자 재투입으로 인한 업데이트 손실(Lost Update), 동일 `Idempotency-Key` 페이로드 변조 | `If-Match` + `etag_version` 낙관적 동시성 제어(`412`), `idempotency_request_hash` 불일치 차단(`422`), `SELECT FOR UPDATE` | `test_conditional_get_304_immutable_artifacts_and_if_match_412`, `tests/concurrency/test_concurrency_hazards.py` |
| **A02 / A05: 보안 설정 오류 · 헤더** | 브라우저 MIME 스니핑, 클릭재킹, 평문 다운그레이드, 프론트엔드 스크립트 삽입(XSS), 내부 스택 트레이스 노출 | `gateway-fastapi/src/gateway_fastapi/app.py`: `Strict-Transport-Security`(HTTPS 시 `max-age=31536000; includeSubDomains`), `Content-Security-Policy`(`default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `RFC 9457` 정제 오류 응답, 비루트 컨테이너(`UID 10001`) | `test_frontend_static_ui_root_serves_html_with_csp_when_dist_present`, `test_rfc9457_validation_errors_and_ops_endpoints`, `.github/workflows/security.yml` (`Checkov`, `Trivy`) |
| **A06 / A08: 취약한 구성요소 · 공급망** | 취약 패키지 혼입, 변조된 컨테이너 배포, 정적 클라우드 키 유출 | `uv.lock` 잠금, `Dependabot` 주간 패치, `Trivy HIGH/CRITICAL 0-CVE` 게이트, `CycloneDX` 소프트웨어 자재 명세서(SBOM), `SLSA v1.0` 빌드 출처 증명, GitHub Actions OpenID Connect 무키 인증(`deploy.yml`) | `.github/workflows/security.yml`, `.github/workflows/deploy.yml` |
| **A09: 로깅·모니터링 및 비밀 보호** | 관리자 민감 작업 미기록, 로그에 `Bearer` 토큰·API 키 유출, 산출물에 호스트 경로 노출(`CWE-200`) | `redrive_job_with_audit()` 단일 트랜잭션 `admin_audit_logs` 기록, `observability.py` `redact_sensitive_event` 민감 키·토큰 `[REDACTED]` 강제 치환, `PMD-04` 호스트 경로 정화, Prometheus 7대 이상·보안 알림 규칙 | `test_structured_log_redacts_secrets_and_bearer_tokens`, `test_admin_redrive_records_atomic_audit_log_and_exposes_admin_audit_endpoint`, `document-core/tests/test_portable_markdown.py` |

---

## 3. 자동 보안 게이트 실행 방법

| 계층 | 도구 · 워크플로 | 목적 |
| :--- | :--- | :--- |
| **시크릿 스캔** | `gitleaks` (`.github/workflows/security.yml`) | 커밋 이력·작업 트리 내 비밀 키·토큰 유출 차단 |
| **정적 보안 분석(SAST)** | `Ruff --select S` (Bandit 규칙) | 안전하지 않은 역직렬화·서브프로세스·임시파일·하드코딩 비밀 탐지 |
| **변이 테스트** | `make test-mutation` | 핵심 보안 게이트(`preflight.py`, `http_standards.py`)의 테스트 탐지력 검증 |
| **인프라·컨테이너 스캔** | `Checkov` (Terraform·Dockerfile·Actions) · `Trivy` (`HIGH`/`CRITICAL`) | 컨테이너 이미지·IaC 설정 취약점 차단 및 `CycloneDX SBOM` 생성 |
| **공급망 출처 증명** | `actions/attest-build-provenance` (`deploy.yml`) | 배포 이미지 `SLSA v1.0` 빌드 출처 서명 |

---

## 4. 확인된 적용 경계 및 잔여 한계 (`Limit`)

1. **인증 방식 경계**: 현재 외부 API 인증은 Secret Manager 기반 역할 분리 정적 API 키(`client` / `admin`)를 사용합니다. 다중 테넌트 사용자별 세션이나 단기 토큰이 필요해지면 앞단 API 게이트웨이 또는 OAuth 2.0 / OpenID Connect `JWKS` 검증 어댑터 확장이 필요합니다.
2. **속도 제한 저장소**: `SlidingWindowRateLimiter`는 단일 인스턴스(`max_instance_count=1`) 비용 게이트 환경에 맞춘 인메모리 구현입니다. 다중 인스턴스 수평 확장 시 Redis 기반 분산 속도 제한기로 교체해야 합니다.
3. **프론트엔드 `Content-Security-Policy`**: 정적 UI 루트 응답에 `style-src 'self' 'unsafe-inline'`이 포함되어 있습니다(`script-src`는 `'self'`로 제한). 향후 스타일시트를 완전 분리해 `'unsafe-inline'` 제거가 가능합니다.
4. **외부 침투 테스트 미수행**: 본 감사 기록은 자동 테스트·정적/컨테이너/IaC 스캔·라이브 검수(`deploy/onprem/acceptance_check.py`) 결과에 근거하며, 제3자 수동 침투 테스트 결과는 포함하지 않습니다.
