---
title: incident-runbook
description: Prometheus 7대 이상탐지·보안 알림별 현장 장애 분석, 즉시 우회책, 코어 팀 재현 번들(doc-repro) 전달 및 근본 수정 런북
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 운영 장애 대응 런북 (`Incident Runbook`)

이 문서는 `deploy/observability/prometheus/alerts.yml`의 7대 이상 탐지·보안 알림이 발화했을 때 온콜 담당자가 **원인 분석 → 즉시 우회책 → 코어 엔지니어 전달(`doc-repro`) → 근본 수정** 순서로 대응하기 위한 표준 절차서입니다.

---

## 1. 실패율 급등
<a id="1-실패율-급등"></a>

- **관련 알림**: `DocumentHighFailureRate` (5분 실패율 > 5%, 3분 지속, `critical`)
- **원인 분석**:
  1. 최근 실패 작업의 `error_code` 분포를 `PostgreSQL`에서 조회합니다.
     ```sql
     SELECT error_code, state, COUNT(*)
     FROM document_jobs
     WHERE updated_at >= NOW() - INTERVAL '15 minutes' AND state != 'succeeded'
     GROUP BY error_code, state
     ORDER BY COUNT(*) DESC;
     ```
  2. 게이트웨이·워커 구조화 JSON 로그에서 대표 `trace_id`로 전 구간 흐름을 추적합니다.
- **즉시 우회책**:
  - `VLLM_*` 또는 외부 스토리지 장애가 원인이면 일시적으로 요청 옵션을 `vlm_backend=none`으로 우회하거나 트래픽 유입 속도를 제한합니다.
  - 직전 엔진 이미지 배포 직후 발생했다면 직전 불변 이미지 태그로 즉시 롤백합니다.
- **근본 수정 연결**:
  - 특정 PDF 양식에서만 반복 실패하면 아래 `#2` 절차로 실패 재현 번들을 코어 팀에 전달합니다.

---

## 2. DLQ 적체 및 실패번들 전달
<a id="2-dlq-적체-및-실패번들-전달"></a>

- **관련 알림**: `DocumentDeadLetterQueueGrowth` (5분간 `DLQ` 메시지 > 0건, 1분 지속, `critical`)
- **원인 분석**:
  1. `dead_letter` 상태 작업을 조회하고 실패 재현 번들 존재 여부를 확인합니다.
     ```bash
     curl -s -H "X-API-Key: ${CLIENT_KEY}" http://127.0.0.1:8000/v1/documents/jobs/<job_id> | python3 -m json.tool
     ```
  2. `GET /v1/documents/jobs/<job_id>/repro-bundle`로 `<job_id>_repro_bundle.tar.gz`를 내려받습니다.
- **코어 엔지니어 전달 절차 (`doc-repro`)**:
  1. 번들 무결성과 메타데이터(원본 해시, 엔진 버전, 옵션, 오류 코드, 스택 트레이스)를 먼저 확인합니다.
     ```bash
     doc-repro inspect <job_id>_repro_bundle.tar.gz
     ```
  2. 로컬 격리 환경에서 동일 실패가 재현되는지 검증한 뒤 번들과 `inspect` 출력을 코어 팀 이슈에 첨부합니다.
     ```bash
     doc-repro replay <job_id>_repro_bundle.tar.gz
     ```
  3. (기밀 문서인 경우) 고객사 승인 없이 원본 PDF를 외부 반출하지 말고, 동일 결함을 재현하는 최소 합성 PDF를 만들어 전달합니다.
- **우회책 및 재처리(`Redrive`)**:
  - 일시 인프라 결함으로 잘못 격리된 작업이나 엔진 핫픽스 배포 후 재처리가 필요한 작업은 관리자 키(`ADMIN_KEY`)와 낙관적 동시성 헤더(`If-Match`)를 함께 보내 안전하게 재투입합니다.
    ```bash
    curl -X POST \
      -H "X-API-Key: ${ADMIN_KEY}" \
      -H 'If-Match: "<현재-ETag>"' \
      http://127.0.0.1:8000/v1/documents/jobs/<job_id>/redrive
    ```

---

## 3. 큐 적체 및 지연 급등
<a id="3-큐-적체-및-지연-급등"></a>

- **관련 알림**:
  - `DocumentQueueWaitLatencyAnomaly` (큐 대기 `p95` > 30초, 5분 지속)
  - `DocumentEngineLatencySpike` (단계별 처리 `p95` > 60초, 5분 지속)
- **원인 분석**:
  1. `RabbitMQ` 관리 콘솔(`:15672`) 또는 CLI로 `document.ingest` · `document.vlm` 대기 메시지 수와 소비자 수를 확인합니다.
  2. `document_stage_duration_seconds`의 `stage` 레이블(`preflight`, `extract`, `vlm_and_quality`, `quality_gate`, `structuring`) 중 어느 단계가 병목인지 특정합니다.
- **즉시 우회책**:
  - 워커 수평 확장: `docker compose up -d --scale worker=4` (단, 호스트 CPU·메모리 및 `MEDIA_ORCH_VLLM_MAX_CONCURRENCY` 상한 내에서 증설).
  - 초장문 PDF가 큐를 점유 중이면 대용량 전용 큐 라우팅 또는 `max_pages` 상한 정책을 임시 적용합니다.
- **근본 수정 연결**:
  - `benchmarks/k6/document_load_test.js`로 병목 구간을 재현하고 `document-core` 추출기 또는 배치 파이프라인을 프로파일링해 최적화합니다.

---

## 4. 워커 메모리 폭주
<a id="4-워커-메모리-폭주"></a>

- **관련 알림**: `DocumentWorkerMemoryAnomaly` (`document_worker_peak_rss_mb` > 768 MiB, 3분 지속)
- **원인 분석**:
  1. 구조화 로그에서 `peak_rss_mb`가 높게 찍힌 `job_id`와 페이지 수·해상도(`DPI`)를 확인합니다.
  2. 픽셀 폭탄(`CWE-409`, 초대형 내장 래스터 이미지가 포함된 PDF) 또는 비정상 객체 스트림 여부를 확인합니다.
- **즉시 우회책**:
  - 본 시스템은 작업마다 별도 운영체제 하위 프로세스(`subprocess_runner`)에서 PDF를 파싱하므로, 작업 종료 즉시 운영체제가 메모리를 회수해 워커 본 프로세스로 누수가 전파되지 않습니다.
  - 컨테이너 메모리 상한(`mem_limit`)과 워커 동시 실행 수(`--concurrency`)를 보수적으로 낮춰 호스트 OOM Killer 개입을 막습니다.
- **근본 수정 연결**:
  - `document-core/src/document_core/extractors/pymupdf_extractor.py`의 픽셀 상한 및 `preflight.py`의 파일 크기 상한 정책을 점검하고 해당 문서를 회귀 테스트 케이스로 추가합니다.

---

## 5. vLLM 추론 과부하
<a id="5-vllm-추론-과부하"></a>

- **관련 알림**: `DocumentRetryStorm` (분당 재시도 > 10건, 3분 지속)
- **원인 분석**:
  1. 로그에서 `error_code`가 `VLLM_RATE_LIMITED (429)`인지, `VLLM_TIMEOUT`인지, `VLLM_SERVER_ERROR (5xx)`인지 구분합니다.
  2. GPU 호스트에서 `nvidia-smi`로 VRAM 점유율과 `vLLM` KV-Cache 사용률을 확인합니다.
- **즉시 우회책**:
  - `MEDIA_ORCH_VLLM_MAX_CONCURRENCY` 값을 즉시 낮춰 `RedisConcurrencyLimiter`가 동시 추론 요청을 줄이도록 합니다.
  - 긴급 시 텍스트 추출만으로도 충분한 문서군은 `vlm_backend=none`으로 우회합니다.
- **근본 수정 연결**:
  - `deploy/gpu/docker-compose.vllm.yml`의 `--max-num-seqs`, `--gpu-memory-utilization` 값을 부하 테스트 결과에 맞춰 재조정합니다.

---

## 6. 보안 위협 급증
<a id="6-보안-위협-급증"></a>

- **관련 알림**: `DocumentSecurityAttackSpike` (5분 내 보안 차단 >= 5건, 1분 지속, `security`)
- **원인 분석**:
  1. `document_security_blocks_total`의 `error_code` 레이블(`PDF_DANGEROUS_TAG`, `PDF_INVALID_HEADER`, `PDF_SYMLINK_REJECTED`, `PATH_TRAVERSAL_REJECTED` 등)을 확인합니다.
  2. 리버스 프록시/로드밸런서 접근 로그에서 발신 IP·API 키·시간대 패턴을 조회합니다.
- **즉시 우회책**:
  - 리버스 프록시·방화벽(Cloud Armor / Nginx)에서 공격 발신 IP 또는 오용된 API 클라이언트를 즉시 차단(Rate Limit / Deny)합니다.
  - 차단된 악성 PDF는 이미 `preflight.py` 단계에서 파서 진입 전에 거부되었는지 로그로 이중 확인합니다.
- **근본 수정 연결**:
  - 새로운 우회 난독화 패턴(예: 16진수 PDF 이름 인코딩 변형)이 발견되면 `document-core/src/document_core/ingestion/pdf_byte_inspector.py`에 탐지 규칙을 추가하고 `test_preflight_and_security.py`에 회귀 테스트를 고정합니다.
