---
title: weekly-ops-report
description: 'coralstay/media-orchestrator 라이브 가용성·TLS·실시간 단가·공급망·주간 운영 활동 기계 실측 리포트'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 주간 서비스 운영 기계 실측 리포트 (`coralstay/media-orchestrator`)

> 이 문서는 수작업 전사 없이 [`scripts/generate_ops_report.py`](../../scripts/generate_ops_report.py)가 라이브 엔드포인트·`TLS` 인증서·실시간 서울 리전 단가·의존성 공급망·저장소 활동을 직접 수집한 **원시 JSON(`docs/ops-reports/raw/`)만 파싱해 자동 생성**했습니다.

- **기준 커밋 (`HEAD`)**: `a4b7553ec02fa29ee57da799378f49ee050edc05`
- **생성 시각 (협정 세계시)**: `2026-12-14T16:26:57Z`
- **대상 서비스 주소**: `https://media-orchestrator-gateway-hh4g3hs3ka-du.a.run.app`
- **전체 판정**: **`PASS`** (`4/4` 정상)
- **무결성 검증 명령**: `python3 scripts/generate_ops_report.py --check`

## 1. 서비스 운영 4대 실측 요약

| 운영 점검 영역 | 판정 | 수집 출처 | 기계 추출 실측 수치 | 원시 JSON | `SHA-256` (앞 16자리) |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **라이브 가용성 · TLS 만료 · 보안 헤더** | `PASS` | `live` | 엔드포인트 4/4 정상 · TLSv1.3 만료 69일 남음 · 최대 지연 8709.3ms · HSTS 확인 | [`live-probe.json`](./raw/live-probe.json) | `340e89e05797d4ae...` |
| **서울 리전 실시간 단가 · 문서당 단위 원가** | `PASS` | `live` | asia-northeast3 9종 SKU · 월 5,000건 기준 $1.2975 (상한 $10.00) · 1만 건 한계원가 $2.2650 | [`live-pricing.json`](./raw/live-pricing.json) | `df2e2569c5b32f2f...` |
| **의존성 잠금 · 공급망 취약점 · Dependabot** | `PASS` | `live` | Python 잠금 96종 · 프론트엔드 192종 · Dependabot 5생태계 · npm CRITICAL 0 / HIGH 0 | [`supply-chain.json`](./raw/supply-chain.json) | `2dccfb340528da23...` |
| **주간 커밋 · 리뷰 · 자동화 풀 리퀘스트 현황** | `PASS` | `live` | 최근 7일 커밋 35건 (30일 35건) · 누적 주간 리뷰 1건 · 원격 성공률 로컬 미조회 · 미병합 주간 풀 리퀘스트 0건 | [`ops-activity.json`](./raw/ops-activity.json) | `16e8536758e6e717...` |

## 2. 운영 경계 및 참고

- 실시간 분 단위 장애 경보와 실제 청구서 정산(부가세·변동 트래픽)은 `Google Cloud Monitoring` 및 `Google Cloud Billing` 콘솔이 정본입니다.
- 코드·테스트·보안 정적 실측은 [`docs/reports/VERIFICATION_REPORT.md`](../reports/VERIFICATION_REPORT.md), 주간 증분 코드 리뷰는 [`docs/reviews/LATEST.md`](../reviews/LATEST.md)에서 확인할 수 있습니다.
