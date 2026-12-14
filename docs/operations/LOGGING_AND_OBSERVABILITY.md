---
title: logging-and-observability
description: 구조화 JSON 로깅(structlog), OpenTelemetry 분산 추적, Prometheus 7대 이상탐지·보안 알림 및 Alertmanager 구성 가이드
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 로깅 · 관측성 · 이상 탐지 운영 가이드

이 문서는 고객사 온프레미스와 클라우드 운영 환경에서 장애 원인을 빠르게 추적하고, 성능 저하·메모리 누수·보안 공격 급증을 자동 감지하는 로깅·지표·알림 체계를 설명합니다.

관련 파일:
- 계측 모듈: `platform/src/media_platform/observability.py`
- Prometheus 설정 및 알림 규칙: `deploy/observability/prometheus/prometheus.yml`, `deploy/observability/prometheus/alerts.yml`
- Alertmanager 라우팅: `deploy/observability/alertmanager/alertmanager.yml`

---

## 1. 구조화 `JSON` 로깅 규약 (`structlog`)

모든 서비스(`gateway-fastapi`, `worker-document`)는 표준 출력(`stdout`)에 한 줄당 하나의 `JSON` 객체를 출력합니다. 온프레미스 로그 수집기(`Fluent Bit`, `Vector`, `Loki`)와 `Google Cloud Logging`이 별도 정규식 파싱 없이 바로 색인할 수 있습니다.

### 공통 상관 필드

| 필드 | 예시 | 설명 |
| :--- | :--- | :--- |
| `timestamp` | `"2026-12-14T00:00:00.123Z"` | UTC 기준 ISO 8601 타임스탬프 |
| `level` | `"info"` / `"warning"` / `"error"` | 로그 심각도 |
| `event` | `"document_job_succeeded"` / `"document_job_terminal_failure"` | 이벤트 이름 (동일 문맥 검색 키) |
| `trace_id` | `"a1b2c3d4..."` | HTTP 응답 헤더 `X-Trace-Id`와 동일. 게이트웨이 → 큐 → 워커 전 구간 관통 |
| `job_id` | `"doc_5d38c7e9a1b2c3d4"` | 도큐먼트 작업 식별자(`doc_<16hex>`) |
| `attempt` | `1` | 재시도 회차 (1부터 시작) |
| `error_code` | `"PDF_DANGEROUS_TAG"` | 기계 판독 가능한 도메인 오류 코드 |
| `peak_rss_mb` | `148.2` | 하위 프로세스 최대 실제 메모리 점유량(`MiB`) |

### 로그 보안 원칙
- 업로드 문서 본문 텍스트, 고객사 기밀 개인정보, 스토리지 비밀 키, 데이터베이스 접속 문자열은 절대 로그에 남기지 않습니다.
- 실패 원인 파악에 필요한 원본 PDF는 로그가 아니라 접근 통제된 객체 스토리지의 `repro_bundle.tar.gz`로만 격리 보관합니다.

---

## 2. `OpenTelemetry` 분산 추적

- `configure_logging(service_name=...)`가 `TracerProvider`를 초기화하고 `get_tracer(name)`으로 구간별 스팬을 제공합니다.
- HTTP 요청마다 `X-Trace-Id`를 생성(또는 클라이언트 전달 값 계승)해 응답 헤더, 데이터베이스 `document_jobs.trace_id`, Celery 작업 페이로드에 전파합니다.

---

## 3. `Prometheus` 핵심 지표 목록 (`/metrics`)

게이트웨이(`:8000/metrics`, Zero Trust 운영 모드에서는 `admin` 키 인증 필수)와 Celery 워커(`:9100/metrics`, `worker_ready` 시그널로 자동 기동)가 아래 9종 지표를 노출합니다.

| 지표 이름 | 유형 | 레이블 | 설명 |
| :--- | :--- | :--- | :--- |
| `document_jobs_submitted_total` | `Counter` | `extractor`, `vlm_backend` | 접수된 문서 작업 누적 수 |
| `document_jobs_completed_total` | `Counter` | `final_state`, `error_category` | 종료된 작업 누적 수 (`succeeded`, `rejected`, `dead_letter`) |
| `document_security_blocks_total` | `Counter` | `error_code` | 악성 PDF 태그·심볼릭 링크·경로 탈출로 차단된 요청 수 |
| `document_dlq_messages_total` | `Counter` | `error_code` | 실패 격리 대기열(`Dead Letter Queue`)로 이동한 작업 수 |
| `document_job_retries_total` | `Counter` | `error_code` | 일시 오류로 재시도 예약된 횟수 |
| `document_queue_wait_seconds` | `Histogram` | 없음 | 작업 접수부터 워커 실행 시작까지 큐 대기 시간(초) |
| `document_stage_duration_seconds` | `Histogram` | `stage` | 파이프라인 단계별 처리 시간(초) |
| `document_worker_peak_rss_mb` | `Gauge` | 없음 | 최근 완료 작업의 워커 하위 프로세스 최대 실제 메모리(`MiB`) |
| `document_worker_in_flight_jobs` | `Gauge` | 없음 | 현재 워커가 동시 처리 중인 작업 수 |

---

## 4. `Prometheus` 7대 이상 탐지 · 보안 알림 규칙

파일: `deploy/observability/prometheus/alerts.yml`

| 알림 이름 | 심각도 | 발화 조건 | 대응 런북 섹션 |
| :--- | :--- | :--- | :--- |
| `DocumentHighFailureRate` | `critical` | 5분간 실패율 > 5% (3분 지속) | `INCIDENT_RUNBOOK.md#1-실패율-급등` |
| `DocumentDeadLetterQueueGrowth` | `critical` | 5분간 실패 격리 대기열 적체 > 0건 (1분 지속) | `INCIDENT_RUNBOOK.md#2-dlq-적체-및-실패번들-전달` |
| `DocumentQueueWaitLatencyAnomaly` | `warning` | 큐 대기 시간 상위 95백분위(`p95`) > 30초 (5분 지속) | `INCIDENT_RUNBOOK.md#3-큐-적체-및-지연-급등` |
| `DocumentEngineLatencySpike` | `warning` | 파이프라인 단계별 `p95` > 60초 (5분 지속) | `INCIDENT_RUNBOOK.md#3-큐-적체-및-지연-급등` |
| `DocumentWorkerMemoryAnomaly` | `warning` | 워커 최대 메모리 점유량 > 768 MiB (3분 지속) | `INCIDENT_RUNBOOK.md#4-워커-메모리-폭주` |
| `DocumentRetryStorm` | `warning` | 분당 재시도 > 10건 (3분 지속) | `INCIDENT_RUNBOOK.md#5-vllm-추론-과부하` |
| `DocumentSecurityAttackSpike` | `security` | 5분간 보안 차단 >= 5건 (1분 지속) | `INCIDENT_RUNBOOK.md#6-보안-위협-급증` |

### 규칙 로드 상태 확인 명령

```bash
curl -s http://127.0.0.1:9090/api/v1/rules | python3 -m json.tool
```
