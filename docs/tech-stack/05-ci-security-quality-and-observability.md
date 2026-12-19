---
title: media-orchestrator 기술 스택 추적 — 05. 지속적 통합(CI) · 보안 · 품질 · 관측성
description: 'GitHub Actions, TFLint, Checkov, Trivy, Infracost, kubeconform, Gitleaks, actionlint/ShellCheck, source-header, docsync, SonarQube, Dependabot, npm audit, Ruff, mypy, vulture, pytest, Hypothesis, coverage.py, mut-audit, k6, OpenTelemetry, Prometheus/Alertmanager, structlog'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# 05. 지속적 통합(CI) · 보안 · 품질 · 관측성 (`media-orchestrator`)

> 상위 지도: [`docs/tech-stack/README.md`](README.md) · 단일 정본: [`catalog.json`](catalog.json)

GitHub Actions, TFLint, Checkov, Trivy, Infracost, kubeconform, Gitleaks, actionlint/ShellCheck, source-header, docsync, SonarQube, Dependabot, npm audit, Ruff, mypy, vulture, pytest, Hypothesis, coverage.py, mut-audit, k6, OpenTelemetry, Prometheus/Alertmanager, structlog

## 목차

- [GitHub Actions & GitLab CI (폐쇄망 미러) (`ubuntu-24.04 · 40자 SHA 고정 · 12개 워크플로 + .gitlab-ci.yml` — 지속적 통합 · 지속적 배포 오케스트레이션)](#github-actions--gitlab-ci-폐쇄망-미러-ubuntu-2404--40자-sha-고정--12개-워크플로--gitlab-ciyml)
- [TFLint (`0.64.0` — Terraform 정적 분석 린터 (CI))](#tflint-0640)
- [Checkov & Trivy (`Checkov v12 (3.3.10) · Trivy v0.74.0 (Action v0.36.0)` — IaC · Dockerfile · K8s · 컨테이너 CVE 정적 보안 게이트 (CI/CD))](#checkov--trivy-checkov-v12-3310--trivy-v0740-action-v0360)
- [Infracost & 비용 가드레일 (`CLI v2.24.0 / v0.10.47 + scripts/cost_guard.py` — 클라우드 FinOps 월 $10 상한 게이트 (CI))](#infracost--비용-가드레일-cli-v2240--v01047--scriptscost_guardpy)
- [kubeconform (`v0.8.0` — Kubernetes 매니페스트 JSON Schema 검증기 (CI))](#kubeconform-v080)
- [Gitleaks · actionlint(+ShellCheck) · source-header (`gitleaks v8.30.1 · actionlint v1.7.12 · source-header e3b8c121` — 비밀 유출 · 워크플로 · 4절 주석 계약 게이트 (CI · Git 훅))](#gitleaks--actionlintshellcheck--source-header-gitleaks-v8301--actionlint-v1712--source-header-e3b8c121)
- [SonarQube Community & Dependabot (`sonarqube:community · scanner 11 · Dependabot v2` — 정적 품질 게이트 · 주간 의존성 자동 패치 (CI))](#sonarqube-community--dependabot-sonarqubecommunity--scanner-11--dependabot-v2)
- [Ruff (Bandit S 포함) · mypy · vulture (`Ruff 0.17.7 · mypy 2.5.0 · vulture` — Python 정적 분석 · 보안 SAST · 타입 검사 · 죽은 코드 탐지 (CI))](#ruff-bandit-s-포함--mypy--vulture-ruff-0177--mypy-250--vulture)
- [pytest · Hypothesis · coverage.py · mut-audit (`pytest 9.2.0 · Hypothesis 6.173.2 · coverage 7.18.0 · mut-audit` — Python 9계층 테스트 피라미드 · 커버리지 · 변이 테스트 (CI))](#pytest--hypothesis--coveragepy--mut-audit-pytest-920--hypothesis-61732--coverage-7180--mut-audit)
- [Grafana k6 (`k6 (L7 비기능 부하 벤치마크)` — 성능 · 부하 벤치마크)](#grafana-k6-k6-l7-비기능-부하-벤치마크)
- [OpenTelemetry Python · Prometheus · Alertmanager · structlog (`OTEL 1.46.1 · prometheus-client 0.26.0 · Prom 3.2.1 · structlog 26.1.0` — 관측성 · 메트릭 · 경보 · 구조화 로깅)](#opentelemetry-python--prometheus--alertmanager--structlog-otel-1461--prometheus-client-0260--prom-321--structlog-2610)
- [docsync (`v2.1.0 (pinned SHA 72af3e402252)` — 오프라인 결정론적 문서 매트릭스·README 가독성 검증·슬롯 주입·SVG 배지 엔진 (CI · 로컬 CLI))](#docsync-v210-pinned-sha-72af3e402252)

---

## GitHub Actions & GitLab CI (폐쇄망 미러) (`ubuntu-24.04 · 40자 SHA 고정 · 12개 워크플로 + .gitlab-ci.yml`)

- **분류 · 역할**: `지속적 통합 · 지속적 배포 오케스트레이션` — 재사용 가능한 5잡 CI, 보안·비용·드리프트·주간 리포트 자동화, 폐쇄망 GitLab Runner 3단계 미러
- **공식 문서 루트**: [https://docs.github.com/en/actions](https://docs.github.com/en/actions)
- **오픈소스 저장소 (고정 기준 `v2.339.1`)**: [https://github.com/actions/runner](https://github.com/actions/runner)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | source-header, fast-gates, frontend, coverage, integration-and-e2e 5잡 재사용 CI |
| [`.gitlab-ci.yml`](../../.gitlab-ci.yml) | 온프레미스·폐쇄망 GitLab Runner용 린트·테스트·프론트엔드·SAST 미러 |
| [`tests/architecture/test_ci_cd_pipeline_contract.py`](../../tests/architecture/test_ci_cd_pipeline_contract.py) | ubuntu-24.04·40자 SHA 고정·permissions·timeout-minutes 계약 자동 감사 |
| [`.github/workflows/weekly-tech-stack-link-check.yml`](../../.github/workflows/weekly-tech-stack-link-check.yml) | 매주 월요일 09:45 KST 기술 스택 공식 문서·HTML 앵커·오픈소스 코드 슬라이스 자동 실측 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **GitHub Actions 보안 하드닝 (SHA 고정·최소 권한)** | [바로가기](https://docs.github.com/en/actions/security-for-github-actions/security-guides/security-hardening-for-github-actions) | 외부 액션 커밋 해시 고정과 permissions 최소화로 공급망 탈취 위험 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **GitHub Actions Runner JobRunner.RunAsync** | [소스 코드 보기](https://github.com/actions/runner/blob/v2.339.1/src/Runner.Worker/JobRunner.cs#L36-L66) | 잡 스텝 실행·타임아웃·취소·비밀 마스킹을 수행하는 러너 워커 코어 |
| **actions/create-github-app-token 단기 설치 토큰** | [소스 코드 보기](https://github.com/actions/create-github-app-token/blob/f418cff399f7aef4c2f0ad47e25ca7a6abbdd6fc/action.yml#L1-L31) | 주간 리포트 PR 자동화에 1시간 최소 권한 토큰 발급 |

---

## TFLint (`0.64.0`)

- **분류 · 역할**: `Terraform 정적 분석 린터 (CI)` — 오프라인 Terraform 추천 규칙셋으로 미사용 선언·폐기 문법·미문서화 변수 정적 차단
- **공식 문서 루트**: [https://github.com/terraform-linters/tflint/blob/master/docs/user-guide/README.md](https://github.com/terraform-linters/tflint/blob/master/docs/user-guide/README.md)
- **오픈소스 저장소 (고정 기준 `v0.64.0`)**: [https://github.com/terraform-linters/tflint](https://github.com/terraform-linters/tflint)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/gcp/.tflint.hcl`](../../deploy/gcp/.tflint.hcl) | terraform recommended preset 오프라인 규칙 구성 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | fast-gates 잡에서 tflint --chdir=deploy/gcp 자동 실행 |
| [`Makefile`](../../Makefile) | make gcp-validate 로컬 검증 포함 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **TFLint Terraform 추천 규칙셋** | [바로가기](https://github.com/terraform-linters/tflint-ruleset-terraform/blob/main/docs/rules/README.md) | HCL 구문 트리에서 미사용 선언·타입 누락·폐기 문법을 정적 검출 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **TFLint Runner 초기화 (tflint/runner.go)** | [소스 코드 보기](https://github.com/terraform-linters/tflint/blob/v0.64.0/tflint/runner.go#L42-L72) | HCL 모듈을 파싱하고 규칙 플러그인에 평가 컨텍스트를 제공 |

---

## Checkov & Trivy (`Checkov v12 (3.3.10) · Trivy v0.74.0 (Action v0.36.0)`)

- **분류 · 역할**: `IaC · Dockerfile · K8s · 컨테이너 CVE 정적 보안 게이트 (CI/CD)` — Checkov 4개 프레임워크(Terraform/Docker/K8s/Actions) 하드 게이트 + Trivy IaC/컨테이너 CVE/SARIF/SBOM 이중 방어
- **공식 문서 루트**: [https://trivy.dev/latest/docs/](https://trivy.dev/latest/docs/)
- **오픈소스 저장소 (고정 기준 `4cdb2db63d52cfb5f6c9199e2d08196f2bb9dc77`)**: [https://github.com/aquasecurity/trivy](https://github.com/aquasecurity/trivy)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`.github/workflows/security.yml`](../../.github/workflows/security.yml) | Checkov 4종 프레임워크(soft_fail=false) + Trivy config/image CVE/SARIF/CycloneDX SBOM |
| [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml) | 릴리스 직전 이미지 HIGH/CRITICAL CVE 차단(exit-code=1) |
| [`deploy/gcp/main.tf`](../../deploy/gcp/main.tf) | 감사된 Checkov 인라인 예외 사유 주석(CKV_GCP_84/62/125) |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Checkov 다중 프레임워크 정책 스캔** | [바로가기](https://www.checkov.io/2.Basics/CLI%20Command%20Reference.html) | Terraform·Dockerfile·Kubernetes·GitHub Actions를 단일 정책 그래프로 검사 |
| **Trivy Misconfiguration 및 컨테이너 CVE 스캔** | [바로가기](https://trivy.dev/latest/docs/scanner/misconfiguration/) | 내장 OPA Rego 정책과 취약점 DB로 오구성과 수정 가능한 HIGH/CRITICAL CVE 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Checkov RunnerRegistry 프레임워크 디스패처** | [소스 코드 보기](https://github.com/bridgecrewio/checkov/blob/3.3.10/checkov/common/runners/runner_registry.py#L81-L111) | 4개 프레임워크 스캐너를 병렬 실행하고 정책 위반을 집계 |
| **Trivy Misconf Scanner (pkg/misconf/scanner.go)** | [소스 코드 보기](https://github.com/aquasecurity/trivy/blob/4cdb2db63d52cfb5f6c9199e2d08196f2bb9dc77/pkg/misconf/scanner.go#L148-L178) | 선언형 인프라 설정을 Rego 정책으로 정적 평가하는 스캐너 코어 |

---

## Infracost & 비용 가드레일 (`CLI v2.24.0 / v0.10.47 + scripts/cost_guard.py`)

- **분류 · 역할**: `클라우드 FinOps 월 $10 상한 게이트 (CI)` — Infracost v2/v0.10 자동 호환 비용 추정 + fail-closed $10 상한 + PR 코멘트 + 오프라인 정적 가드레일
- **공식 문서 루트**: [https://www.infracost.io/docs/](https://www.infracost.io/docs/)
- **오픈소스 저장소 (고정 기준 `v0.10.47`)**: [https://github.com/infracost/infracost](https://github.com/infracost/infracost)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`infracost.yml`](../../infracost.yml) | deploy/gcp managed 모드 변수 및 infracost-usage.yml 사용량 모델 연결 |
| [`.github/workflows/cost.yml`](../../.github/workflows/cost.yml) | 오프라인 정적 가드레일 + Infracost v2/v1 월 $10 상한 검증 및 멱등 PR 코멘트 |
| [`scripts/cost_guard.py`](../../scripts/cost_guard.py) | Infracost JSON 파싱 및 $10 초과/오류 시 fail-closed 차단 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Infracost 사용량 기반 비용 모델링** | [바로가기](https://www.infracost.io/docs/features/usage_based_resources/) | Cloud Run 요청·GCS 저장·Secret Manager 접근 사용량을 HCL 플랜과 결합해 월 비용 산출 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Infracost PriceFetcher 가격 조회기 (prices.go)** | [소스 코드 보기](https://github.com/infracost/infracost/blob/v0.10.47/internal/prices/prices.go#L45-L75) | Terraform 리소스별 비용 컴포넌트를 클라우드 요율표와 매칭해 월간 추정치 산정 |

---

## kubeconform (`v0.8.0`)

- **분류 · 역할**: `Kubernetes 매니페스트 JSON Schema 검증기 (CI)` — 클러스터 없이 deploy/k8s 순수 Kubernetes YAML 10종의 스키마 오타·잘못된 API 필드를 엄격(-strict) 차단
- **공식 문서 루트**: [https://github.com/yannh/kubeconform](https://github.com/yannh/kubeconform)
- **오픈소스 저장소 (고정 기준 `05632000e17dcc337e6f5f7c49932e80a3cfae21`)**: [https://github.com/yannh/kubeconform](https://github.com/yannh/kubeconform)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`Makefile`](../../Makefile) | make k8s-validate: kubeconform -strict -summary -skip Kustomization deploy/k8s |
| [`.github/workflows/weekly-report.yml`](../../.github/workflows/weekly-report.yml) | SHA-256 검증된 kubeconform v0.8.0으로 주간 실측 검증 리포트 생성 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **kubeconform 엄격 스키마 검증 (-strict)** | [바로가기](https://github.com/yannh/kubeconform#usage) | Kubernetes OpenAPI에서 파생된 JSON Schema에 대해 미정의 필드까지 거부하는 오프라인 검증 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **kubeconform Validator 검증 엔진 (validator.go)** | [소스 코드 보기](https://github.com/yannh/kubeconform/blob/05632000e17dcc337e6f5f7c49932e80a3cfae21/pkg/validator/validator.go#L40-L70) | GVK(Group/Version/Kind)별 JSON Schema를 로드해 매니페스트 리소스를 검증 |

---

## Gitleaks · actionlint(+ShellCheck) · source-header (`gitleaks v8.30.1 · actionlint v1.7.12 · source-header e3b8c121`)

- **분류 · 역할**: `비밀 유출 · 워크플로 · 4절 주석 계약 게이트 (CI · Git 훅)` — 커밋·푸시·CI 전 구간 비밀 유출 차단, 워크플로 YAML·내장 셸 검증, 파일 머리 YAML·4절 주석 강제
- **공식 문서 루트**: [https://github.com/rhysd/actionlint/blob/main/docs/usage.md](https://github.com/rhysd/actionlint/blob/main/docs/usage.md)
- **오픈소스 저장소 (고정 기준 `v8.30.1`)**: [https://github.com/gitleaks/gitleaks](https://github.com/gitleaks/gitleaks)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`.gitleaks.toml`](../../.gitleaks.toml) | Gitleaks 기본 규칙 확장 및 최소 허용 경로 |
| [`.githooks/pre-push`](../../.githooks/pre-push) | SSH 전용·금지 경로·gitleaks git --redact fail-closed 차단 |
| [`.githooks/pre-commit`](../../.githooks/pre-commit) | source-header fix --staged + lint --staged --strict 강제 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | source-header 전용 잡 + SHA-256 검증 actionlint v1.7.12(+shellcheck) |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Gitleaks 정규식·엔트로피 비밀 탐지** | [바로가기](https://github.com/gitleaks/gitleaks#configuration) | 키워드 프리필터와 엔트로피 검사로 커밋 이력·발신 변경분의 비밀 유출 차단 |
| **actionlint 검사 규칙 및 ShellCheck 통합** | [바로가기](https://github.com/rhysd/actionlint/blob/main/docs/checks.md) | 표현식 정적 타입 검사와 run: 블록 ShellCheck 연동으로 워크플로 오류 사전 차단 |
| **source-header 4절 주석 규격** | [바로가기](https://github.com/coralstay/source-header/blob/e3b8c121f6a47f93b2f4fe8f9902bd37998b4c17/README.md) | [왜][동작][확인][한계] 4절을 소스 파일 상단에 강제해 맥락·검증 근거 보존 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Gitleaks Detector.DetectBytes (detect.go)** | [소스 코드 보기](https://github.com/gitleaks/gitleaks/blob/v8.30.1/detect/detect.go#L196-L226) | 규칙 정규식·엔트로피·허용 목록을 평가해 비밀 유출 Finding을 산출 |
| **actionlint LintRepository (linter.go)** | [소스 코드 보기](https://github.com/rhysd/actionlint/blob/011a6d15e749bb3f2d771eed9c7aa0e7e3e10ee7/linter.go#L264-L294) | 워크플로 YAML 파싱과 내장 셸 스크립트 ShellCheck 위임을 총괄 |
| **ShellCheck Analyzer (Analyzer.hs)** | [소스 코드 보기](https://github.com/koalaman/shellcheck/blob/919d37c4d77a7ce16cfc76ebdd781dd6e8081fa5/src/ShellCheck/Analyzer.hs#L20-L50) | Bash AST 정적 분석으로 변수 인용·파이프 오류를 검출 |
| **source-header.py 린트 엔진** | [소스 코드 보기](https://github.com/coralstay/source-header/blob/e3b8c121f6a47f93b2f4fe8f9902bd37998b4c17/source-header.py#L172-L202) | 저장소 설정 로드 및 strict 4절/헤더 검증 구현 |

---

## SonarQube Community & Dependabot (`sonarqube:community · scanner 11 · Dependabot v2`)

- **분류 · 역할**: `정적 품질 게이트 · 주간 의존성 자동 패치 (CI)` — 매 PR 임시 SonarQube 컨테이너로 Python 3.14(coverage.xml) 품질 게이트 검증 + 5개 생태계 주간 그룹 패치
- **공식 문서 루트**: [https://docs.sonarsource.com/sonarqube-server/latest/](https://docs.sonarsource.com/sonarqube-server/latest/)
- **오픈소스 저장소 (고정 기준 `26.12.0.136340`)**: [https://github.com/SonarSource/sonarqube](https://github.com/SonarSource/sonarqube)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`sonar-project.properties`](../../sonar-project.properties) | Python 3.14 소스·테스트 및 coverage.xml 연동 설정 |
| [`.github/workflows/sonar.yml`](../../.github/workflows/sonar.yml) | 임시 PostgreSQL 17 + SonarQube 컨테이너 및 -Dsonar.qualitygate.wait=true |
| [`deploy/sonar/compose.yaml`](../../deploy/sonar/compose.yaml) | 로컬 개발자 SonarQube 서버(make sonar-up, 127.0.0.1:9002) |
| [`.github/dependabot.yml`](../../.github/dependabot.yml) | uv·npm·Docker·Terraform·GitHub Actions 5개 생태계 주간 그룹 업데이트 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **SonarQube Quality Gates** | [바로가기](https://docs.sonarsource.com/sonarqube-server/latest/quality-standards-administration/managing-quality-gates/introduction-to-quality-gates/) | 코드 스멜·보안 핫스팟·커버리지 기준 미달 PR 병합 자동 차단 |
| **Dependabot 그룹화 업데이트 옵션** | [바로가기](https://docs.github.com/en/code-security/dependabot/working-with-dependabot/dependabot-options-reference) | 생태계별 주간 그룹 PR로 보안 패치 지연을 줄이고 호환 불가 메이저 버전은 명시 제외 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **SonarQube QualityGateServiceImpl** | [소스 코드 보기](https://github.com/SonarSource/sonarqube/blob/26.12.0.136340/server/sonar-ce-task-projectanalysis/src/main/java/org/sonar/ce/task/projectanalysis/qualitygate/QualityGateServiceImpl.java#L32-L62) | 분석 측정값과 품질 게이트 조건을 대조해 통과/실패를 판정 |
| **dependabot-core Updater 코어** | [소스 코드 보기](https://github.com/dependabot/dependabot-core/blob/v0.409.0/updater/lib/dependabot/updater.rb#L25-L55) | uv.lock·package-lock.json·Dockerfile·Terraform 버전 업데이트 PR을 생성 |

---

## Ruff (Bandit S 포함) · mypy · vulture (`Ruff 0.17.7 · mypy 2.5.0 · vulture`)

- **분류 · 역할**: `Python 정적 분석 · 보안 SAST · 타입 검사 · 죽은 코드 탐지 (CI)` — Rust 기반 초고속 린트/보안(S 규칙)/복잡도(C901) 검사, Python 3.14 정적 타입 검사, 미사용 코드 탐지
- **공식 문서 루트**: [https://docs.astral.sh/ruff/](https://docs.astral.sh/ruff/)
- **오픈소스 저장소 (고정 기준 `7cb935d94e5ccdaefd4efee86ba454e8673a3fa6`)**: [https://github.com/astral-sh/ruff](https://github.com/astral-sh/ruff)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`pyproject.toml`](../../pyproject.toml) | [tool.ruff] target-version='py314', Bandit S, 복잡도(C901/PLR) 규칙 설정 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | ruff check + uvx mypy==2.5.0 --python-version 3.14 전체 패키지·스크립트 검사 |
| [`.github/workflows/security.yml`](../../.github/workflows/security.yml) | ruff check --select S 보안 위협 정적 스캔 |
| [`Makefile`](../../Makefile) | make lint(ruff + source-header + vulture --min-confidence 80 + actionlint) |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Ruff 규칙셋 및 flake8-bandit(S) 보안 규칙** | [바로가기](https://docs.astral.sh/ruff/rules/) | Rust AST 파서로 스타일·성능·복잡도·보안 취약점(인젝션·하드코딩 비밀 등)을 단일 패스로 검사 |
| **mypy 점진적 정적 타입 검사** | [바로가기](https://mypy.readthedocs.io/en/stable/type_inference_and_annotations.html) | PEP 484/695 타입 계약을 실행 전 검증해 None 역참조·잘못된 인자 타입 결함 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Ruff 린터 파일 검사 진입점 (linter.rs)** | [소스 코드 보기](https://github.com/astral-sh/ruff/blob/7cb935d94e5ccdaefd4efee86ba454e8673a3fa6/crates/ruff_linter/src/linter.rs#L121-L151) | Python 소스를 토큰·AST로 파싱하고 활성 규칙 체커를 단일 순회로 실행 |
| **mypy TypeChecker 코어 (mypy/checker.py)** | [소스 코드 보기](https://github.com/python/mypy/blob/23ad2a57c20ea3b8965db6b9e16c27d06541ea10/mypy/checker.py#L388-L418) | 타입 환경과 제네릭 서브타이핑 규칙을 AST 방문자로 검증하는 핵심 체커 |
| **vulture AST 미사용 코드 방문자 (vulture/core.py)** | [소스 코드 보기](https://github.com/jendrikseipp/vulture/blob/edd5806f56f0bec1d0fbb45c466c0f7a258a1795/vulture/core.py#L190-L220) | 정의된 심볼 집합과 참조된 심볼 집합의 차집합으로 신뢰도 >=80% 죽은 코드를 검출 |

---

## pytest · Hypothesis · coverage.py · mut-audit (`pytest 9.2.0 · Hypothesis 6.173.2 · coverage 7.18.0 · mut-audit`)

- **분류 · 역할**: `Python 9계층 테스트 피라미드 · 커버리지 · 변이 테스트 (CI)` — L1~L6 마커 기반 테스트 피라미드, 속성 기반 경계 탐색, 분기 포함 커버리지 >=80% 게이트, AST 변이 살상률 >=75%
- **공식 문서 루트**: [https://docs.pytest.org/en/stable/](https://docs.pytest.org/en/stable/)
- **오픈소스 저장소 (고정 기준 `9.2.0`)**: [https://github.com/pytest-dev/pytest](https://github.com/pytest-dev/pytest)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`pyproject.toml`](../../pyproject.toml) | [tool.pytest.ini_options] L1~L6 마커(unit/arch/slice/contract/integration/e2e) 등록 |
| [`document-core/tests/test_portable_markdown.py`](../../document-core/tests/test_portable_markdown.py) | Hypothesis 속성 기반 테스트로 포터블 마크다운 왕복 불변식 검증 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | L1~L4 고속 게이트, --cov-branch --cov-fail-under=80 L9 게이트, L5/L6 Docker 스택 통합/E2E |
| [`Makefile`](../../Makefile) | test-mutation: mut-audit.py 코어 3종 모듈 AST 변이 테스트(--min-score 75) |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **pytest 마커 및 픽스처 프로토콜** | [바로가기](https://docs.pytest.org/en/stable/how-to/mark.html) | 계층별 마커(-m unit/arch/slice/contract/integration/e2e)로 빠른 피드백과 무거운 통합 검증 분리 |
| **Hypothesis 전략 생성 및 축소(Shrinking)** | [바로가기](https://hypothesis.readthedocs.io/en/latest/quickstart.html) | 바이트 스트림 기반 전략 생성기로 반례를 탐색하고 가장 단순한 실패 입력으로 자동 축소 |
| **coverage.py 분기(Branch) 커버리지 계측** | [바로가기](https://coverage.readthedocs.io/en/latest/branch.html) | 줄 실행뿐 아니라 조건 분기의 참/거짓 양쪽 아크(arc) 실행 여부를 함께 추적 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **pytest 테스트 실행 프로토콜 (runner.py)** | [소스 코드 보기](https://github.com/pytest-dev/pytest/blob/9.2.0/src/_pytest/runner.py#L115-L145) | setup → call → teardown 3단계 훅 프로토콜로 픽스처 수명과 예외 보고를 조율 |
| **Hypothesis @given 데코레이터 엔진 (core.py)** | [소스 코드 보기](https://github.com/HypothesisWorks/hypothesis/blob/v6.177.1/hypothesis/src/hypothesis/core.py#L1946-L1976) | Conjecture 바이트 생성기와 데이터베이스 캐시·축소 루프를 테스트 함수에 감싸는 진입점 |
| **coverage.py Coverage 수집 컨트롤러 (control.py)** | [소스 코드 보기](https://github.com/nedbat/coveragepy/blob/7.18.0/coverage/control.py#L97-L127) | sys.monitoring/추적 훅으로 실행된 줄·분기 아크 데이터를 수집하고 XML/JSON 리포트 생성 |
| **mut-audit.py AST 변이 감사기 (engineering-baselines)** | [소스 코드 보기](https://github.com/coralstay/engineering-baselines/blob/ba90e4a806467dae5f417d212c9ea7fa5a77857b/mut-audit.py#L68-L98) | 표준 ast.NodeTransformer로 조건·연산자 변이체를 생성하고 pytest 병렬 워커로 살상률 계측 |

---

## Grafana k6 (`k6 (L7 비기능 부하 벤치마크)`)

- **분류 · 역할**: `성능 · 부하 벤치마크` — 대량 PDF 문서 업로드 부하 시나리오와 p95 지연·오류율 비기능 임계치 검증
- **공식 문서 루트**: [https://grafana.com/docs/k6/latest/](https://grafana.com/docs/k6/latest/)
- **오픈소스 저장소 (고정 기준 `006583cf0feebccbb106a05ef3ea705759b4be00`)**: [https://github.com/grafana/k6](https://github.com/grafana/k6)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`benchmarks/k6/document_load_test.js`](../../benchmarks/k6/document_load_test.js) | 대량 PDF 멀티파트 업로드 및 작업 상태 조회 부하 벤치마크 |
| [`Makefile`](../../Makefile) | make bench 및 make test-nfr L7 비기능 검증 타깃 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **k6 시나리오 및 임계치(Thresholds)** | [바로가기](https://grafana.com/docs/k6/latest/using-k6/thresholds/) | p95 지연과 오류율 SLO를 코드로 선언해 임계치 초과 시 0이 아닌 종료 코드로 실패 처리 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **k6 RampingVUs 실행기 (ramping_vus.go)** | [소스 코드 보기](https://github.com/grafana/k6/blob/006583cf0feebccbb106a05ef3ea705759b4be00/lib/executor/ramping_vus.go#L27-L57) | 단계별 부하 곡선에 따라 Go 고루틴 가상 사용자를 동적으로 스케줄링 |

---

## OpenTelemetry Python · Prometheus · Alertmanager · structlog (`OTEL 1.46.1 · prometheus-client 0.26.0 · Prom 3.2.1 · structlog 26.1.0`)

- **분류 · 역할**: `관측성 · 메트릭 · 경보 · 구조화 로깅` — W3C 분산 추적, /metrics 문서 처리·피크 RSS 지표 노출, 7대 이상탐지 경보 규칙, 비밀 자동 마스킹 JSON 로깅
- **공식 문서 루트**: [https://opentelemetry.io/docs/languages/python/](https://opentelemetry.io/docs/languages/python/)
- **오픈소스 저장소 (고정 기준 `dafdd76828eac5ee36c85a220b8bd3b2256984a9`)**: [https://github.com/open-telemetry/opentelemetry-python](https://github.com/open-telemetry/opentelemetry-python)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`platform/src/media_platform/observability.py`](../../platform/src/media_platform/observability.py) | OpenTelemetry TracerProvider, Prometheus 커스텀 지표, structlog 비밀 마스킹 프로세서 통합 |
| [`gateway-fastapi/src/gateway_fastapi/app.py`](../../gateway-fastapi/src/gateway_fastapi/app.py) | /metrics Prometheus 텍스트 노출 및 요청별 trace_id 바인딩 |
| [`deploy/observability/prometheus/alerts.yml`](../../deploy/observability/prometheus/alerts.yml) | 7대 운영 이상탐지 Prometheus 경보 규칙(실패율·DLQ·지연·메모리 등) |
| [`deploy/observability/alertmanager/alertmanager.yml`](../../deploy/observability/alertmanager/alertmanager.yml) | Alertmanager 경보 라우팅 및 중복 억제 구성 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **OpenTelemetry Python SDK 분산 추적** | [바로가기](https://opentelemetry.io/docs/languages/python/instrumentation/) | TracerProvider와 SpanProcessor로 HTTP·워커·스토리지 구간을 단일 trace_id로 연결 |
| **Prometheus 지표 모델 및 경보 규칙** | [바로가기](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) | PromQL 표현식이 지속 시간(for) 동안 임계치를 넘으면 Alertmanager로 경보 발행 |
| **structlog 프로세서 파이프라인** | [바로가기](https://www.structlog.org/en/stable/processors.html) | 로그 이벤트 딕셔너리를 프로세서 체인에 통과시켜 API 키·토큰을 마스킹한 뒤 JSON 직렬화 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **OpenTelemetry Python TracerProvider (__init__.py)** | [소스 코드 보기](https://github.com/open-telemetry/opentelemetry-python/blob/dafdd76828eac5ee36c85a220b8bd3b2256984a9/opentelemetry-sdk/src/opentelemetry/sdk/trace/__init__.py#L1379-L1409) | 리소스·샘플러·스팬 프로세서를 결합해 Python 분산 추적 스팬을 생성·내보내기 |
| **prometheus-client MetricWrapperBase (metrics.py)** | [소스 코드 보기](https://github.com/prometheus/client_python/blob/v0.27.0/prometheus_client/metrics.py#L65-L95) | Counter/Gauge/Histogram의 레이블 차원과 멀티프로세스 스레드 안전 값 갱신을 구현 |
| **Alertmanager Dispatcher.Run() 경보 그룹화 (dispatch.go)** | [소스 코드 보기](https://github.com/prometheus/alertmanager/blob/v0.35.1/dispatch/dispatch.go#L159-L189) | 유사 경보를 그룹화하고 group_wait/repeat_interval에 따라 알림 폭풍을 억제 |
| **structlog.configure() 파이프라인 설정 (_config.py)** | [소스 코드 보기](https://github.com/hynek/structlog/blob/41cbe4d57059553215429c03c0b879a4a1c0cdef/src/structlog/_config.py#L205-L235) | 컨텍스트 바인딩·마스킹·JSON 렌더러 프로세서 체인을 전역 로거 팩토리에 조립 |

---

## docsync (`v2.1.0 (pinned SHA 72af3e402252)`)

- **분류 · 역할**: `오프라인 결정론적 문서 매트릭스·README 가독성 검증·슬롯 주입·SVG 배지 엔진 (CI · 로컬 CLI)` — 프로젝트 유형별 필수 문서 매트릭스·통일 README 가독성(5단 요약·5절·220줄 상한) 검증, 원시 리포트 재파싱 기반 facts.v1.json 생성, 마커 슬롯 자동 주입 및 오프라인 WCAG SVG 배지 생성
- **공식 문서 루트**: [https://github.com/coralstay/docsync](https://github.com/coralstay/docsync)
- **오픈소스 저장소 (고정 기준 `72af3e40225236dafcda09ea668db8650ca8585f`)**: [https://github.com/coralstay/docsync](https://github.com/coralstay/docsync)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`.docsync.json`](../../.docsync.json) | 선언적 schema_version 2 매니페스트(project_type·documents·readme_format·raw_collectors·slots·badges) |
| [`Makefile`](../../Makefile) | docsync-sync 및 docsync-check 로컬 검증 타깃 |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | source-header 잡 내 40자리 커밋 해시 고정 복합 액션으로 오프라인 문서일치 게이트 강제 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **docsync 표준 문서 포맷 v2 · 프로젝트 유형별 필수 문서 매트릭스 · 통일 README 5단 요약·5절 규격** | [바로가기](https://github.com/coralstay/docsync/blob/72af3e40225236dafcda09ea668db8650ca8585f/docs/DOCUMENT_FORMAT_SPEC.md) | T1~T7 프로젝트 유형별 필수 문서 매트릭스, 5단 요약·5절 README 가독성 상한, facts.v1.json·evidence.v1.json 2-평면 원장 및 .legacy 아카이브를 정본으로 정의 |
| **docsync 생성 산출물 CC0-1.0 라이선스 예외 부여 및 프로세스 외 격리 규격** | [바로가기](https://github.com/coralstay/docsync/blob/72af3e40225236dafcda09ea668db8650ca8585f/LICENSE-OUTPUT-GRANT.md) | AGPL-3.0-only 엔진 본체와 별개로 생성 JSON·마크다운·SVG·워크플로 호출 조각을 CC0-1.0으로 개방해 프로세스 외 격리 실행 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **docsync_core/commands.py::run_sync 오프라인 동기화 오케스트레이터** | [소스 코드 보기](https://github.com/coralstay/docsync/blob/72af3e40225236dafcda09ea668db8650ca8585f/docsync_core/commands.py#L145-L182) | 구조화 원시 XML/JSON 파싱 결과를 facts.v1.json·VERIFICATION.md·슬롯·SVG 배지로 결정론적 렌더링하고 포맷·문서 매트릭스를 검사 |
| **docsync_core/commands.py::run_check 오프라인 무결성·매트릭스·포맷 검증기** | [소스 코드 보기](https://github.com/coralstay/docsync/blob/72af3e40225236dafcda09ea668db8650ca8585f/docsync_core/commands.py#L198-L226) | 원시 파일 재파싱 무결성·본문 1:1 일치·슬롯·배지·프로젝트 유형별 문서 매트릭스·README 가독성 포맷을 오프라인 <5초로 검증 |
