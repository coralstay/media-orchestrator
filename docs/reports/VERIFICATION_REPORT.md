---
title: verification-report
description: 각 검증 도구의 네이티브 기계 출력(XML/JSON/JSONL)을 자동 파싱해 생성한 실측 검증 리포트
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-15'
updated_date: '2026-12-17'
---

# 기계 생성 실측 검증 리포트 (Machine-Generated Verification Report)

> 이 문서는 수작업으로 수치를 옮겨 적지 않고 [`scripts/generate_verification_reports.py`](../../scripts/generate_verification_reports.py)가 각 검증 도구를 직접 실행해 얻은 **네이티브 원시 출력(`docs/reports/raw/`)만 파싱해 자동 생성**했습니다.

- **리포트 생성 프로그램**: [`scripts/generate_verification_reports.py`](../../scripts/generate_verification_reports.py)
- **자동 실행 워크플로**: [`.github/workflows/weekly-report.yml`](../../.github/workflows/weekly-report.yml)
- **기준 커밋 (`HEAD`)**: `0638fb927eb9c47543300e64c8e70efb5755f5b5`
- **생성 시각 (`UTC`)**: `2026-12-15T00:46:29Z`
- **전체 판정**: **`PASS`** (`12/12` 도구 통과)
- **로컬 재현 명령**: `make report` *(무결성 대조: `python3 scripts/generate_verification_reports.py --check`)*

## 1. 도구별 기계 실측 결과 요약

| 검증 항목 | 판정 | 기계 추출 실측 수치 | 원시 리포트 파일 | 소요 |
| :--- | :---: | :--- | :--- | ---: |
| **L1~L4 테스트 피라미드 (단위·ArchUnit·슬라이스·계약)** | `PASS` | 93/93 통과 (실패 0, 오류 0, 14.535s) | [`raw/pytest-l1-l4.junit.xml`](./raw/pytest-l1-l4.junit.xml) | `16.54s` |
| **L9 줄·분기 커버리지 (coverage.py)** | `PASS` | 줄 88.55% (4881/5512) · 분기 72.85% (1017/1396) · 종합 85.38% | [`raw/coverage.json`](./raw/coverage.json) | `16.54s` |
| **L8 AST 변이 테스트 (코어 3종: preflight·portable_markdown·text_normalization)** | `PASS` | 변이 점수 86.07% (사멸 105/122, 생존 17, 기준 75.0%) | [`raw/mutation-preflight.json`](./raw/mutation-preflight.json) | `139.611s` |
| **정적 분석 · 보안 규칙 (Ruff + Bandit S)** | `PASS` | 전체 위반 0건 (보안 S 규칙 0건) | [`raw/ruff.json`](./raw/ruff.json) | `0.063s` |
| **비밀 키 유출 감사 (gitleaks)** | `PASS` | 비밀 유출 0건 | [`raw/gitleaks.json`](./raw/gitleaks.json) | `0.728s` |
| **인프라·Dockerfile 설정 보안 감사 (Trivy config)** | `PASS` | 통과 210건 · CRITICAL 0 / HIGH 0 / MEDIUM 0 / LOW 0 | [`raw/trivy-config.json`](./raw/trivy-config.json) | `2.872s` |
| **Kubernetes 매니페스트 스키마 검증 (kubeconform)** | `PASS` | 유효 10건 · 제외 1건 · 오류 0건 (총 11 리소스) | [`raw/kubeconform.json`](./raw/kubeconform.json) | `0.313s` |
| **GCP Terraform 오프라인 단위 테스트 (terraform test)** | `PASS` | 통과 4건 (실패 0, 오류 0) | [`raw/terraform-test.jsonl`](./raw/terraform-test.jsonl) | `0.52s` |
| **오프라인 $10 비용 가드레일 (check_cost_guardrails.py)** | `PASS` | exit 0 ($10 오프라인 비용 가드레일 통과) | [`raw/cost-guardrails.json`](./raw/cost-guardrails.json) | `0.048s` |
| **GitHub Actions 워크플로 검사 (actionlint)** | `PASS` | 워크플로 오류 0건 | [`raw/actionlint.json`](./raw/actionlint.json) | `0.341s` |
| **소스·문서 4절 헤더 정합성 (source-header)** | `PASS` | 종료 코드 0 (엄격 모드 위반 0건) | [`raw/source-header.json`](./raw/source-header.json) | `0.417s` |
| **프론트엔드 단위·슬라이스 테스트 (Vitest)** | `PASS` | 11/11 통과 (6 스위트, 실패 0) | [`raw/frontend-vitest.json`](./raw/frontend-vitest.json) | `1.747s` |

## 2. 원시 아티팩트 무결성 (`SHA-256`) 및 실행 명령

| 도구 ID | 버전 | 원시 파일 `SHA-256` (앞 16자리) | 실행 명령 |
| :--- | :--- | :--- | :--- |
| `pytest_l1_l4` | `pytest 9.2.0` | `a7e685d86b245fbf...` | `pytest -m 'unit or arch or slice or contract' --junitxml=docs/reports/raw/pytest-l1-l4.junit.xml --cov=<5개 패키지> --cov-branch --cov-report=json:docs/reports/raw/coverage.json --cov-fail-under=80` |
| `coverage_l9` | `pytest 9.2.0` | `45d8bea840db3d78...` | `pytest -m 'unit or arch or slice or contract' --junitxml=docs/reports/raw/pytest-l1-l4.junit.xml --cov=<5개 패키지> --cov-branch --cov-report=json:docs/reports/raw/coverage.json --cov-fail-under=80` |
| `mutation_l8` | `mut-audit.py (AST)` | `c3caa23f382877e4...` | `python mut-audit.py preflight.py portable_markdown.py text_normalization.py --workers 4 --test-cmd '-m pytest -q document-core/tests/test_preflight_and_security.py document-core/tests/test_portable_markdown.py' --min-score 75 --json` |
| `ruff` | `ruff 0.17.7` | `37517e5f3dc66819...` | `ruff check --output-format=json <전체 파이썬 패키지>` |
| `gitleaks` | `8.30.1` | `37517e5f3dc66819...` | `gitleaks detect --source . --no-git --redact --config .gitleaks.toml --report-format json` |
| `trivy_config` | `Version: 0.74.0` | `290113448bc093d4...` | `trivy config --format json --severity HIGH,CRITICAL --exit-code 1 .` |
| `kubeconform` | `v0.8.0` | `410d770e880043cd...` | `kubeconform -strict -verbose -summary -output json -skip Kustomization deploy/k8s` |
| `terraform_test` | `Terraform v1.16.0` | `0f519bd78eed9e47...` | `terraform -chdir=deploy/gcp test -json` |
| `cost_guardrails` | `python3 stdlib` | `ee23a3f5805638df...` | `python3 deploy/gcp/check_cost_guardrails.py` |
| `actionlint` | `1.7.12` | `37517e5f3dc66819...` | `actionlint -format '{{json .}}'` |
| `source_header` | `source-header --strict` | `0765c95806b10add...` | `source-header lint --strict .` |
| `vitest_frontend` | `npm 11.19.0` | `3cdee6e84b89ccef...` | `cd frontend && npx vitest run --reporter=json --outputFile=../docs/reports/raw/frontend-vitest.json` |
