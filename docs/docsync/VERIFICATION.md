---
title: docsync-verification
description: 'coralstay/media-orchestrator 표준 기계 실측 검증 및 문서일치 리포트 (docsync v1)'
authors: [coralstay, ai-antigravity]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# 표준 기계 실측 검증 리포트 (`coralstay/media-orchestrator`)

<!-- [왜] 수작업 문서 전사로 인한 수치·버전 드리프트를 차단하고 모든 저장소에 동일한 문서 포맷을 적용한다. -->
<!-- [동작] docsync가 live_code 매니페스트와 오프라인 원시 산출물만 재파싱해 facts.v1.json에서 결정론적으로 생성한다. -->
<!-- [확인] docsync check --strict 실행 시 원시 파일 SHA-256·재파싱 수치·본문 1:1 일치를 검증한다. -->
<!-- [한계] 무거운 빌드 스냅샷은 비동기 갱신되며, 전환 이전 구 포맷 문서는 .legacy/에 읽기 전용으로 보존한다. -->

## 1. 요약 카드

| 항목 | 값 |
| :--- | :--- |
| **대상 저장소** | `coralstay/media-orchestrator` |
| **종합 판정** | **`PASS`** (`13/13` 스냅샷 통과) |
| **단일 사실 원장 (`facts.v1.json`)** | `docs/docsync/facts.v1.json` (`SHA-256` `fc717af96733d9d2...`) |
| **증거 매니페스트 (`evidence.v1.json`)** | `docs/docsync/evidence.v1.json` |
| **구 포맷 아카이브 (`.legacy`)** | `docs/.legacy` |

## 2. 실시간 코드 · 매니페스트 사실 (`live_code` · 풀 리퀘스트 즉시 검증)

| 검증 항목 | 현행 정본 값 |
| :--- | :--- |
| **기술 스택 카탈로그 (`catalog.json`)** | `46종` (`5개 영역`) |
| **프론트엔드 `react`** | `19.1.0` |
| **프론트엔드 `typescript`** | `6.0.3` |
| **파이썬 요구 버전 (`pyproject.toml`)** | `\>=3.14` |
| **Makefile 선언 타깃 수** | `44개` |

## 3. 기계 실측 스냅샷 (`snapshot_report` · 원시 파일 재파싱 봉인)

| 검증 항목 | 판정 | 출처 | 기계 추출 수치 | 원시 경로 | `SHA-256` |
| :--- | :---: | :---: | :--- | :--- | :--- |
| **GitHub Actions 워크플로 검사 (actionlint)** | `PASS` | `collected` | errors=0 | `docs/reports/raw/actionlint.json` | `37517e5f3dc66819...` |
| **오프라인 $10 비용 가드레일** | `PASS` | `collected` | exit_code=0 | `docs/reports/raw/cost-guardrails.json` | `ee23a3f5805638df...` |
| **L9 줄·분기 커버리지 (coverage.py)** | `PASS` | `collected` | 줄 88.55% (4881/5512) · 분기 72.85% · 종합 85.38% | `docs/reports/raw/coverage.json` | `45d8bea840db3d78...` |
| **비밀 키 유출 감사 (gitleaks)** | `PASS` | `collected` | 발견 0건 | `docs/reports/raw/gitleaks.json` | `37517e5f3dc66819...` |
| **Kubernetes 매니페스트 스키마 검증 (kubeconform)** | `PASS` | `collected` | invalid=0, resources=11, skipped=1, valid=10 | `docs/reports/raw/kubeconform.json` | `410d770e880043cd...` |
| **L8 추상 구문 트리 변이 테스트 (mut-audit)** | `PASS` | `collected` | 변이 86.07% (105/122 사멸) | `docs/reports/raw/mutation-preflight.json` | `c3caa23f382877e4...` |
| **주간 서비스 운영 스냅샷** | `PASS` | `collected` | 운영 4/4 · 월 정가 $1.3 / 실부담 $1.3 | `docs/ops-reports/summary.json` | `cbc78fb70fa4ec47...` |
| **L1~L4 테스트 피라미드 (pytest)** | `PASS` | `collected` | 93/93 통과 (1 스위트) | `docs/reports/raw/pytest-l1-l4.junit.xml` | `a7e685d86b245fbf...` |
| **정적 분석·보안 규칙 (Ruff)** | `PASS` | `collected` | security_s_violations=0, violations=0 | `docs/reports/raw/ruff.json` | `37517e5f3dc66819...` |
| **소스·문서 4절 헤더 정합성 (source-header)** | `PASS` | `collected` | exit_code=0 | `docs/reports/raw/source-header.json` | `0765c95806b10add...` |
| **Terraform 오프라인 단위 테스트** | `PASS` | `collected` | errored=0, failed=0, passed=4 | `docs/reports/raw/terraform-test.jsonl` | `0f519bd78eed9e47...` |
| **인프라·컨테이너 설정 보안 감사 (Trivy)** | `PASS` | `collected` | 통과 210건 · CRITICAL 0 / HIGH 0 | `docs/reports/raw/trivy-config.json` | `290113448bc093d4...` |
| **프론트엔드 단위·슬라이스 테스트 (Vitest)** | `PASS` | `collected` | 11/11 통과 (6 스위트) | `docs/reports/raw/frontend-vitest.json` | `3cdee6e84b89ccef...` |

## 4. 재현 및 무결성 검증 명령

```bash
docsync check --strict .
```
