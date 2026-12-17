---
title: weekly-ops-report
description: 'coralstay/media-orchestrator 라이브 가용성·TLS·실시간 단가·공급망·주간 운영 활동 기계 실측 리포트'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-17'
updated_date: '2026-12-17'
---

# 주간 서비스 운영 기계 실측 리포트 (`coralstay/media-orchestrator`)

> 이 문서는 수작업 전사 없이 [`scripts/generate_ops_report.py`](../../scripts/generate_ops_report.py)가 라이브 엔드포인트·`TLS` 인증서·실시간 서울 리전 단가·의존성 공급망·저장소 활동을 직접 수집한 **원시 JSON(`docs/ops-reports/raw/`)만 파싱해 자동 생성**했습니다.

- **리포트 생성 프로그램**: [`scripts/generate_ops_report.py`](../../scripts/generate_ops_report.py) (Python 3.12.3, 스크립트 `SHA-256` `09a48f649440aba6...`)
- **자동 실행 워크플로**: [`.github/workflows/weekly-ops-report.yml`](../../.github/workflows/weekly-ops-report.yml) (`GitHub Actions (weekly-ops-report, event=workflow_dispatch, run_id=50028526709)`)
- **생성 실행 명령**: `python3 scripts/generate_ops_report.py --preserve-missing`
- **무결성 검증 명령**: `python3 scripts/generate_ops_report.py --check`
- **기준 커밋 (`HEAD`)**: `2bd3624586036cd37f46f9e87afa830df74e8356`
- **생성 시각 (협정 세계시)**: `2026-12-17T10:11:17Z`
- **대상 서비스 주소**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app`
- **전체 판정**: **`PASS`** (`4/4` 정상)

## 1. 서비스 운영 4대 실측 요약

| 운영 점검 영역 | 판정 | 수집 출처 | 수집 프로그램 | 기계 추출 실측 수치 | 원시 JSON | `SHA-256` (앞 16자리) |
| :--- | :---: | :---: | :--- | :--- | :--- | :--- |
| **라이브 가용성 · TLS 만료 · 보안 헤더** | `PASS` | `live` | `scripts/generate_ops_report.py (Python urllib.request + ssl)` | 엔드포인트 4/4 정상 · TLSv1.3 만료 66일 남음 · 최대 지연 8971.0ms · HSTS 확인 | [`live-probe.json`](./raw/live-probe.json) | `950bb004ba98857e...` |
| **서울 리전 실시간 단가 · 문서당 단위 원가** | `PASS` | `live` | `scripts/live_pricing.py (Google Cloud Billing Catalog API)` | asia-northeast3 9종 SKU · 월 5,000건 기준 $1.2975 (상한 $10.00) · 1만 건 한계원가 $2.2650 | [`live-pricing.json`](./raw/live-pricing.json) | `b594a31c9761c42f...` |
| **의존성 잠금 · 공급망 취약점 · Dependabot** | `PASS` | `live` | `scripts/generate_ops_report.py + npm audit --json` | Python 잠금 96종 · 프론트엔드 192종 · Dependabot 5생태계 · npm CRITICAL 0 / HIGH 0 | [`supply-chain.json`](./raw/supply-chain.json) | `3c2841e71068e7e7...` |
| **주간 커밋 · 리뷰 · 자동화 풀 리퀘스트 현황** | `PASS` | `live` | `scripts/generate_ops_report.py + git + GitHub REST API` | 최근 7일 커밋 42건 (30일 44건) · 누적 주간 리뷰 1건 · 원격 성공률 95.0% · 미병합 주간 풀 리퀘스트 0건 | [`ops-activity.json`](./raw/ops-activity.json) | `d3787e9d06039bb9...` |

## 2. 리포트 생성 프로그램 및 운영 경계

- 이 리포트는 [`scripts/generate_ops_report.py`](../../scripts/generate_ops_report.py)가 [`scripts/live_pricing.py`](../../scripts/live_pricing.py)·`npm audit`·`git`·`GitHub REST API`·`Python urllib.request/ssl` 결과를 원시 JSON(`docs/ops-reports/raw/`)으로 저장한 뒤 1:1 결정적으로 렌더링했습니다.
- 실시간 Cloud Run·Cloud Storage 배포 상태 및 고아 과금 자원(구글 쿠버네티스 엔진·Cloud SQL·외부 고정 주소·로드밸런서·커넥터·매분 스케줄러) 현장 점검은 [`scripts/check_deploy_status.py`](../../scripts/check_deploy_status.py)(`python3 scripts/check_deploy_status.py`)로 실행합니다.
- 실시간 분 단위 장애 경보와 실제 청구서 정산(부가세·변동 트래픽)은 `Google Cloud Monitoring` 및 `Google Cloud Billing` 콘솔이 정본입니다.
- 코드·테스트·보안 정적 실측은 [`docs/reports/VERIFICATION_REPORT.md`](../reports/VERIFICATION_REPORT.md), 주간 증분 코드 리뷰는 [`docs/reviews/LATEST.md`](../reviews/LATEST.md)에서 확인할 수 있습니다.
