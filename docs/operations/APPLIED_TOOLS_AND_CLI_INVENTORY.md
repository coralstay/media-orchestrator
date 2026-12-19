---
title: applied-tools-and-cli-inventory
description: pdf-flow-server(구 media-orchestrator) 저장소에 실제로 적용된 인프라·보안·비용·품질 검증 도구, 실행 위치(CI·Makefile·Git 훅), 로컬 실행 명령 및 미적용 도구 사유 총정리
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# 적용 도구 및 명령줄 인터페이스(CLI) 인벤토리 (`pdf-flow-server`)

이 문서는 `media-orchestrator` 저장소에 **실제로 연결되어 동작하는 모든 검증·보안·비용·품질 도구**를 한눈에 다시 찾아볼 수 있도록 정리한 기준표입니다. 각 도구가 어떤 `GitHub Actions` 워크플로·`Makefile`·`Git` 훅에서 실행되는지, 로컬에서 어떤 명령으로 재실행하는지, 그리고 왜 일부 도구는 의도적으로 넣지 않았는지 함께 기록합니다.

> 각 기술·도구의 **공식 문서 세부 절**과 **오픈소스 구현 원리·예시(고정 커밋/태그 퍼머링크)** 4단 추적은 [기술 스택 · 공식 문서 · 오픈소스 원리 추적 허브](../tech-stack/README.md)를 참고하세요.

---

## 1. `Infrastructure as Code (코드형 인프라)` · 비용 · 배포 검증 도구

| 도구 | 역할 | 자동 실행 위치 | 로컬 실행 명령 |
| :--- | :--- | :--- | :--- |
| `terraform` (`1.16.0`) | `fmt -check` · `validate` · 오프라인 `test` (`mock_provider` 6종) · 생명주기 `precondition`/`postcondition` · 연속 검증 `check` 블록 2종 · 읽기 전용 드리프트 감지(`plan -detailed-exitcode -lock=false`) | `ci.yml`, `drift-check.yml`(매일 09:40 한국 표준시), `weekly-report.yml` | `make gcp-validate` |
| `tflint` (`0.64.0`) | Terraform 규칙·폐기 문법·미사용 선언 정적 린터([`deploy/gcp/.tflint.hcl`](../../deploy/gcp/.tflint.hcl)) | `ci.yml` (`terraform-linters/setup-tflint` 40자 SHA 고정) | `tflint --chdir=deploy/gcp` |
| `checkov` (`v12`) | `Terraform` · `Dockerfile` · `Kubernetes` · `GitHub Actions` 4개 프레임워크 정적 보안 하드 게이트(`soft_fail: false`) | `security.yml` | `checkov -d . --framework terraform,dockerfile,kubernetes,github_actions` |
| `trivy` | 인프라 설정 취약점(`HIGH,CRITICAL` 차단), 컨테이너 이미지 취약점, `CycloneDX` `Software Bill of Materials (소프트웨어 자재 명세서)` 생성 | `security.yml`, `deploy.yml`, `weekly-report.yml` | `make security` |
| `infracost` | Terraform 변경분 월간 클라우드 예상 비용 산출 및 `$10 USD` 상한 검증 | `cost.yml` | `make cost` |
| `check_cost_guardrails.py` | API 키 없이 오프라인으로 `deploy_mode=managed` · `min_instance_count=0` · `max<=1` · `cpu_idle=true` · `14,000 KRW` 예산 상한·버킷 정리 규칙을 강제하는 정적 가드레일 | `ci.yml`, `cost.yml`, `weekly-report.yml` | `make verify-cost` |
| `check_deploy_status.py` | Terraform 상태 밖의 고아 과금 자원 6종(클러스터·Cloud SQL·고정 IP·로드밸런서·커넥터·매분 스케줄러) 및 라이브 HTTPS·Zero Trust 인증 프로브 점검 | `drift-check.yml` | `make deploy-status` |
| `canary_rollout.py` (`canary-rollout-lab`) | Cloud Run 불변 다이제스트 카나리 분할(`1→5→25→50→100%`)·자동 감시·비상 롤백 및 개발 프리뷰 수용 검증(`acceptance_check.py`) | `deploy.yml`, `rollout-control.yml`, `canary-watchdog.yml` | `make rollout-status` |
| `live_pricing.py` | 서울 리전(`asia-northeast3`) 실시간 `Google Cloud Billing Catalog API` 단가 및 월 비용 시뮬레이션 | `weekly-ops-report.yml` | `make pricing` |
| `kubeconform` | 온프레미스 `deploy/k8s` 순수 Kubernetes 매니페스트 엄격 스키마 검증 | `weekly-report.yml` | `make k8s-validate` |

---

## 2. 보안 · 공급망 · 워크플로 · 주석 품질 도구

| 도구 | 역할 | 자동 실행 위치 | 로컬 실행 명령 |
| :--- | :--- | :--- | :--- |
| `gitleaks` | 커밋 이력·작업 트리 비밀 유출 탐지 (`.gitleaks.toml`) | `security.yml`, `weekly-report.yml`, `.githooks/pre-push` | `make security` |
| `actionlint` (+ `shellcheck`) | `GitHub Actions` 워크플로 문법·표현식·내장 셸 스크립트(`shellcheck`) 정적 린터 | `ci.yml`, `weekly-report.yml` | `make lint` |
| `source-header` | YAML 머리말 및 `[왜] [동작] [확인] [한계]` 4절 주석·줄 끝 노트 표식 강제 린터 | `ci.yml`, `.githooks/pre-commit` | `source-header lint --strict .` |
| `SonarQube` | 임시 `SonarQube Community` 컨테이너로 Python 3.14(`coverage.xml` 연동) 정적 분석·품질 게이트 검증 | `sonar.yml` | `make sonar-up` |
| `npm audit` | 프론트엔드 의존성 `HIGH/CRITICAL` 취약점 검사 | `security.yml`, `weekly-ops-report.yml` | `cd frontend && npm audit --audit-level=high` |
| `check_branch_protection.py` | GitHub `main` 브랜치 보호 정책(필수 검사 9종·관리자 강제·커밋 서명) 드리프트 점검 | 수동 점검 | `make branch-protection-check` |
| `actions/attest-build-provenance` | 컨테이너 이미지 다이제스트 대상 `SLSA v1.0` 빌드 출처 증명 | `deploy.yml` | 배포 워크플로 자동 실행 |
| `Dependabot` | Python(`uv`) · npm · Docker · Terraform · `GitHub Actions` 생태계 주간 업데이트 | `.github/dependabot.yml` | 자동 풀 리퀘스트 생성 |

---

## 3. Python · 프론트엔드 테스트 · 정적 분석 · 부하 도구

| 영역 | 도구 | 역할 | 로컬 실행 명령 |
| :--- | :--- | :--- | :--- |
| **Python 정적 분석** | `ruff` (`Bandit S` 규칙 포함) · `vulture` · `mypy` (`2.5.0`) | 린트·보안 규칙·미사용 코드 탐지(`make lint`), 정적 타입 검사(`ci.yml`) | `make lint` / `uvx mypy==2.5.0 --python-version 3.14 --ignore-missing-imports document-core/src contracts/src platform/src gateway-fastapi/src worker-document/src scripts` |
| **Python 9계층 테스트** | `pytest` · `Hypothesis` · `coverage.py` · `mut-audit` | 단위·아키텍처·슬라이스·계약·통합·종단·속성 기반·커버리지(`>= 80%`)·추상 구문 트리(AST) 변이 테스트 | `make test` / `make test-coverage` / `make test-mutation` |
| **프론트엔드 (Vite · React 19)** | `TypeScript` · `Vitest` · `Vite` | 정적 타입 검사(`tsc --noEmit`)·단위/슬라이스 테스트·정적 번들 빌드 | `make frontend-test && make frontend-build` |
| **부하 검증** | `k6` | 대량 문서 업로드 부하 벤치마크(`benchmarks/k6/document_load_test.js`) | `make bench` |

---

## 4. 자주 쓰는 로컬 재검증 명령 모음

```bash
# 1. 인프라(Terraform 포맷·유효성·오프라인 목 단위 테스트·tflint) 일괄 검증
make gcp-validate

# 2. 코드(ruff·vulture)·워크플로(actionlint)·소스 헤더(source-header --strict) 린트
make lint

# 3. 비밀 유출(gitleaks)·인프라/컨테이너 정적 보안(trivy config)
make security

# 4. 오프라인 비용 가드레일 + 비용·단가 단위 테스트
make verify-cost

# 5. 온프레미스 Kubernetes 매니페스트 스키마 검증(kubeconform)
make k8s-validate

# 6. 실운영 Cloud Run · 버킷 · 고아 과금 자원 6종 · Zero Trust 프로브 일괄 점검
make deploy-status

# 7. 원격 Terraform 상태 읽기 전용 드리프트 즉시 수동 실행 (GitHub Actions)
gh workflow run drift-check.yml -R coralstay/pdf-flow-server --ref main
```

---

## 5. 의도적으로 미적용한 도구 및 사유

| 도구 | 미적용 사유 |
| :--- | :--- |
| `conftest` (`Open Policy Agent` Rego) | `terraform test` + `check_cost_guardrails.py` + `checkov` + `trivy config`가 이미 정책 불변식을 검증하므로 별도 Rego 정책 중복 관리를 피함 |
| `terraform-docs` | 변수·출력 문서 자동 생성이 필수가 아니므로 필요 시 도입 |
| `sqlfluff` | 스키마·질의가 SQLAlchemy 2.0 객체 관계 매핑과 Alembic Python 마이그레이션으로 작성되어 원시 `.sql` 파일이 없음 |
| `helm lint` | 온프레미스 배포가 Helm 차트가 아닌 순수 Kubernetes 매니페스트(`deploy/k8s`)라 `kubeconform` 사용 |
| 단독 `shellcheck` 스텝 | 독립 `.sh` 파일이 거의 없고, `GitHub Actions` 워크플로 내부 셸 블록은 `actionlint`가 `shellcheck`를 자동 호출해 검증 |
