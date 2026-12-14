---
title: verification-report
description: 각 검증 도구의 네이티브 기계 출력(XML/JSON/JSONL)을 자동 파싱해 생성한 실측 검증 리포트
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-14'
---

# 기계 생성 실측 검증 리포트 (Machine-Generated Verification Report)

> 이 문서는 수작업으로 수치를 옮겨 적지 않고 [`scripts/generate_verification_reports.py`](../../scripts/generate_verification_reports.py)가 각 검증 도구를 직접 실행해 얻은 **네이티브 원시 출력(`docs/reports/raw/`)만 파싱해 자동 생성**했습니다.

- **기준 커밋 (`HEAD`)**: `e41c4b8e38c7615bb7ba3545aaad23c62e4c9eeb`
- **생성 시각 (`UTC`)**: `2026-12-14T15:06:19Z`
- **전체 판정**: **`PASS`** (`12/12` 도구 통과)
- **로컬 재현 명령**: `make report` *(무결성 대조: `python3 scripts/generate_verification_reports.py --check`)*

## 1. 도구별 기계 실측 결과 요약

| 검증 항목 | 판정 | 기계 추출 실측 수치 | 원시 리포트 파일 | 소요 |
| :--- | :---: | :--- | :--- | ---: |
| **L1~L4 테스트 피라미드 (단위·ArchUnit·슬라이스·계약)** | `PASS` | 84/84 통과 (실패 0, 오류 0, 12.853s) | [`raw/pytest-l1-l4.junit.xml`](./raw/pytest-l1-l4.junit.xml) | `14.435s` |
| **L9 줄·분기 커버리지 (coverage.py)** | `PASS` | 줄 88.32% (4758/5387) · 분기 72.34% (978/1352) · 종합 85.12% | [`raw/coverage.json`](./raw/coverage.json) | `14.435s` |
| **L8 AST 변이 테스트 (코어 3종: preflight·portable_markdown·text_normalization)** | `PASS` | 변이 점수 86.07% (사멸 105/122, 생존 17, 기준 75.0%) | [`raw/mutation-preflight.json`](./raw/mutation-preflight.json) | `101.422s` |
| **정적 분석 · 보안 규칙 (Ruff + Bandit S)** | `PASS` | 전체 위반 0건 (보안 S 규칙 0건) | [`raw/ruff.json`](./raw/ruff.json) | `0.067s` |
| **비밀 키 유출 감사 (gitleaks)** | `PASS` | 비밀 유출 0건 | [`raw/gitleaks.json`](./raw/gitleaks.json) | `1.571s` |
| **인프라·Dockerfile 설정 보안 감사 (Trivy config)** | `PASS` | 통과 210건 · CRITICAL 0 / HIGH 0 / MEDIUM 0 / LOW 0 | [`raw/trivy-config.json`](./raw/trivy-config.json) | `3.92s` |
| **Kubernetes 매니페스트 스키마 검증 (kubeconform)** | `PASS` | 유효 10건 · 제외 1건 · 오류 0건 (총 11 리소스) | [`raw/kubeconform.json`](./raw/kubeconform.json) | `0.369s` |
| **GCP Terraform 오프라인 단위 테스트 (terraform test)** | `PASS` | 통과 4건 (실패 0, 오류 0) | [`raw/terraform-test.jsonl`](./raw/terraform-test.jsonl) | `0.786s` |
| **오프라인 $10 비용 가드레일 (check_cost_guardrails.py)** | `PASS` | exit 0 ($10 오프라인 비용 가드레일 통과) | [`raw/cost-guardrails.json`](./raw/cost-guardrails.json) | `0.066s` |
| **GitHub Actions 워크플로 검사 (actionlint)** | `PASS` | 워크플로 오류 0건 | [`raw/actionlint.json`](./raw/actionlint.json) | `0.276s` |
| **소스·문서 4절 헤더 정합성 (source-header)** | `PASS` | 종료 코드 0 (엄격 모드 위반 0건) | [`raw/source-header.json`](./raw/source-header.json) | `0.344s` |
| **프론트엔드 단위·슬라이스 테스트 (Vitest)** | `PASS` | 9/9 통과 (4 스위트, 실패 0) | [`raw/frontend-vitest.json`](./raw/frontend-vitest.json) | `2.725s` |

## 2. 원시 아티팩트 무결성 (`SHA-256`) 및 실행 명령

| 도구 ID | 버전 | 원시 파일 `SHA-256` (앞 16자리) | 실행 명령 |
| :--- | :--- | :--- | :--- |
| `pytest_l1_l4` | `pytest 9.2.0` | `c9b08cdeb754479c...` | `pytest -m 'unit or arch or slice or contract' --junitxml=docs/reports/raw/pytest-l1-l4.junit.xml --cov=<5개 패키지> --cov-branch --cov-report=json:docs/reports/raw/coverage.json --cov-fail-under=80` |
| `coverage_l9` | `pytest 9.2.0` | `65d130de9264c4a4...` | `pytest -m 'unit or arch or slice or contract' --junitxml=docs/reports/raw/pytest-l1-l4.junit.xml --cov=<5개 패키지> --cov-branch --cov-report=json:docs/reports/raw/coverage.json --cov-fail-under=80` |
| `mutation_l8` | `mut-audit.py (AST)` | `0517f981110cfe12...` | `python mut-audit.py preflight.py portable_markdown.py text_normalization.py --workers 4 --test-cmd '-m pytest -q document-core/tests/test_preflight_and_security.py document-core/tests/test_portable_markdown.py' --min-score 75 --json` |
| `ruff` | `ruff 0.17.7` | `37517e5f3dc66819...` | `ruff check --output-format=json <전체 파이썬 패키지>` |
| `gitleaks` | `8.30.1` | `37517e5f3dc66819...` | `gitleaks detect --source . --no-git --redact --config .gitleaks.toml --report-format json` |
| `trivy_config` | `Version: 0.74.0` | `6b0998de751fb91e...` | `trivy config --format json --severity HIGH,CRITICAL --exit-code 1 .` |
| `kubeconform` | `v0.8.0` | `72bbc804cca34e80...` | `kubeconform -strict -verbose -summary -output json -skip Kustomization deploy/k8s` |
| `terraform_test` | `Terraform v1.16.0` | `1e3b951f014575c5...` | `terraform -chdir=deploy/gcp test -json` |
| `cost_guardrails` | `python3 stdlib` | `ee23a3f5805638df...` | `python3 deploy/gcp/check_cost_guardrails.py` |
| `actionlint` | `1.7.12` | `37517e5f3dc66819...` | `actionlint -format '{{json .}}'` |
| `source_header` | `source-header --strict` | `0765c95806b10add...` | `source-header lint --strict .` |
| `vitest_frontend` | `npm 11.19.0` | `fe473dc053a47f98...` | `cd frontend && npx vitest run --reporter=json --outputFile=../docs/reports/raw/frontend-vitest.json` |
