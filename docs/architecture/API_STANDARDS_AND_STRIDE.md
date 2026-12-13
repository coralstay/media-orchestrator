---
title: api-standards-and-stride
description: HTTP/1.1·HTTP/2·HTTP/3, Roy Fielding REST·IETF RFC, Protocol Buffers·gRPC 표준 구현 및 STRIDE 위협 모델링 명세서
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# API 표준 설계(`HTTP/1.1 · 2 · 3`, `REST`, `Protobuf · gRPC`) 및 `STRIDE` 위협 모델

이 문서는 『모던 API 아키텍처 설계 전략 (Mastering API Architecture)』, 『RESTful Web API』, 『HTTP 완벽 가이드』, Roy Fielding의 2000년 REST 학술 논문 5장, IETF RFC(`9110`, `9111`, `9112`, `9113`, `9114`, `9457`, `8288`), Protocol Buffers·gRPC·Google AIP 공식 표준을 이 프로젝트 코드에 어떻게 반영했는지 정리합니다.

원본 표준 사본 위치(`references/MANIFEST.md`): `references/official-docs/standards/`

---

## 1. Roy Fielding REST 제약과 리처드슨 성숙도 모델 Level 3 구현

| 리처드슨 단계 / REST 제약 | 구현 위치 | 구체적 구현 내용 |
| :--- | :--- | :--- |
| **Level 1 (리소스 URI)** | `gateway-fastapi/src/gateway_fastapi/routes/documents.py` | 동사가 아닌 복수형 리소스 경로(`/v1/documents/jobs`, `/v1/documents/jobs/{job_id}`, `/v1/documents/jobs/{job_id}/artifacts/{output_format}`) |
| **Level 2 (HTTP 메서드 · 상태 코드)** | `documents.py`, `http_standards.py` | 비동기 작업 생성 `202 Accepted` + `Location`, 조건부 조회 `304 Not Modified`, 용량 초과 `413`, 조건 불일치 `412`, 상태 충돌 `409`, 멱등 페이로드 불일치 `422` |
| **Level 3 (`HATEOAS` + `RFC 8288 Link`)** | `app.py` (`/v1`), `documents.py`, `http_standards.py` | 모든 작업·목록 응답에 `Link` 헤더(`rel="self"`, `collection`, `first`, `next`, `prev`, `item`, `up`, `describedby`, `edit`)와 본문 `links` 객체 제공 |
| **조건부 GET (`RFC 9110` §13.1.2)** | `documents.py` (`get_document_job`, `download_document_artifact`) | 강한 `ETag` + `Last-Modified` 반환, 클라이언트가 `If-None-Match`로 폴링 시 변경 없으면 `304 Not Modified`(본문 0바이트)로 대역폭 절감 |
| **업데이트 손실 방지 (`RFC 9110` §13.1.1)** | `documents.py` (`redrive`), `repository.py` (`etag_version`) | 상태 전이 시 `If-Match` 헤더 검증. 오래된 `ETag`이면 DB 갱신 없이 `412 Precondition Failed` 반환 |
| **계층별 캐싱 (`RFC 9111`)** | `app.py`, `documents.py` | 상태 조회는 `Cache-Control: private, no-cache`, 완료 산출물(`.pmd.md`/JSON/청크/보고서)은 SHA-256 `ETag` + `Cache-Control: private, max-age=31536000, immutable`, 오류·실패번들은 `no-store` |
| **표준 오류 계약 (`RFC 9457`)** | `http_standards.py`, `app.py` | 모든 `4xx`/`5xx` 응답을 `Content-Type: application/problem+json`(`type`, `title`, `status`, `detail`, `instance`, `error_code`, `trace_id`)로 통일 |

---

## 2. `HTTP/1.1` · `HTTP/2` · `HTTP/3` 프로토콜 아키텍처 (`RFC 9112` · `9113` · `9114`)

| 프로토콜 | 표준 문서 | 이 프로젝트에서의 역할과 주의점 |
| :--- | :--- | :--- |
| **HTTP/1.1** | `RFC 9112` | 내부 업스트림(`gateway:8000`, Uvicorn) 및 레거시 온프레미스 클라이언트 호환. `Content-Length`/청크 스트리밍으로 256KiB 단위 상한(`413`) 읽기 |
| **HTTP/2** | `RFC 9113` | 에지 프록시(`deploy/edge/Caddyfile`) TLS `ALPN h2` 종단 및 내부 **gRPC over HTTP/2 (`h2c`)** 단일 연결 멀티플렉싱 + HPACK 헤더 압축 |
| **HTTP/3 (QUIC)** | `RFC 9114` | `deploy/edge/Caddyfile`의 `protocols h1 h2 h3` + `Alt-Svc: h3=":443"; ma=86400` 광고로 UDP 기반 전송 계층 Head-of-Line 블로킹 제거. **0-RTT 재전송 안전성**을 위해 `POST /v1/documents/jobs`에 `Idempotency-Key` + 페이로드 지문 충돌 감지(`422`)를 강제 지원 |

---

## 3. `Protocol Buffers v3` & `gRPC` 내부 엔진 표준

- **계약 파일**: `contracts/proto/coralstay/document/v1/document_engine.proto`
- **적용 표준**:
  1. **Protobuf 공식 스타일 가이드**: 패키지 버전 접미어(`coralstay.document.v1`), `lower_snake_case` 필드명, 열거형 접두어 + `*_UNSPECIFIED = 0`, RPC별 독립 `Request`/`Response` 메시지 래퍼(`Google AIP-121`).
  2. **표준 헬스 체크 (`grpc.health.v1.Health`)**: `worker-document/src/document_worker/grpc_server.py`가 `HealthServicer`를 등록해 쿠버네티스·에지 프록시·로드밸런서가 별도 커스텀 RPC 없이 상태를 조회합니다.
  3. **표준 상태 코드 매핑 (`Google AIP-193`)**:
     - `SecurityRejectedError` → `PERMISSION_DENIED` (+ trailing metadata `x-error-code`, `x-error-category`)
     - `TransientDocumentError` (429/세마포어 포화) → `RESOURCE_EXHAUSTED`, 기타 일시 장애 → `UNAVAILABLE`
     - `PermanentDocumentError` → `INVALID_ARGUMENT`
     - 내부 서비스 토큰 누락·불일치 → `UNAUTHENTICATED`

---

## 4. 제로 트러스트 시스템 간 인증 분리 및 `STRIDE` 위협 모델링

`PlatformSettings`에서 3가지 신뢰 경계의 자격 증명을 완전히 분리합니다(`MEDIA_ORCH_CLIENT_API_KEYS`, `MEDIA_ORCH_ADMIN_API_KEYS`, `MEDIA_ORCH_INTERNAL_SERVICE_TOKEN`).

| STRIDE 범주 | 구체적 위협 시나리오 | 구현된 방어 통제 | 자동 검증 테스트 |
| :--- | :--- | :--- | :--- |
| **S — 스푸핑 (Spoofing)** | 미인증 클라이언트 업로드, 내부 gRPC 무단 호출, 타이밍 공격으로 API 키 추측 | `X-API-Key`/`Bearer`와 `x-service-token` 분리, `hmac.compare_digest` 상수 시간 비교, `401`+`WWW-Authenticate` / `UNAUTHENTICATED` | `test_zero_trust_client_vs_admin_auth_separation`, `test_grpc_engine_health_auth_inspect_and_process_over_http2_loopback` |
| **T — 변조 (Tampering)** | 동시 관리자 재투입으로 인한 업데이트 손실, `Idempotency-Key` 재사용 페이로드 바꿔치기, `TarSlip` 경로 탈출 | `If-Match`+`etag_version`(`412`), `idempotency_request_hash`(`422`), `failure_bundle.py` `TarSlip` 차단, `SELECT FOR UPDATE` | `test_conditional_get_304_immutable_artifacts_and_if_match_412`, `test_repro_bundle.py` |
| **R — 부인 (Repudiation)** | 실패·보안 차단·재투입 이력의 추적 불가 | 전 구간 `X-Trace-Id` 전파, 구조화 JSON 로그, `job_attempts`·`failure_repro_bundles` 3NF 감사 테이블 | `test_worker_processor.py`, `test_documents_api_slice.py` |
| **I — 정보 유출 (Information Disclosure)** | 포터블 마크다운에 호스트 경로 노출(`CWE-200`), 암호화·악성 PDF 오류 메시지에 내부 스택 유출, 비밀 키 커밋 | `PMD-04` 호스트 경로 정화, `RFC 9457` 정제된 오류 계약, `gitleaks` + `Ruff S`, `Referrer-Policy: no-referrer` | `test_portable_markdown.py`, `make security` |
| **D — 서비스 거부 (Denial of Service)** | 초대용량 업로드, 픽셀 폭탄(`CWE-409`), 파서 `SIGSEGV`/무한 루프, `vLLM` GPU OOM 폭주 | 256KiB 청크 상한(`413`), `PyMuPDF` 픽셀·페이지 상한, OS 하위 프로세스 타임아웃 격리, `RedisConcurrencyLimiter`, `k6` 부하 시험 | `test_preflight_and_security.py`, `test_documents_api_slice.py`, `benchmarks/k6` |
| **E — 권한 상승 (Elevation of Privilege)** | 일반 클라이언트 키로 관리자 전용 `/redrive` 호출, 악성 PDF `/JavaScript`·`/Launch` 실행, 컨테이너 root 탈취 | `require_client_scope` vs `require_admin_scope`(`403`), 파서 진입 전 `pdf_byte_inspector` `#XX`/`/ObjStm` 차단, 비루트 UID `10001` 컨테이너 | `test_zero_trust_client_vs_admin_auth_separation`, `test_preflight_and_security.py`, `trivy config` |
