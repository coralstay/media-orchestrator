---
title: cicd-and-code-review-guide
description: pdf-flow-server(구 media-orchestrator) 지속적 통합·배포 파이프라인, 보안·비용 게이트, 매주 월요일 기계 실측 리포트 및 개인 구독 기반 GitHub Copilot 코드 리뷰 동작 방식 운영 가이드
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-14'
updated_date: '2026-12-19'
---

# 지속적 통합·배포 파이프라인 및 주간 코드 리뷰 운영 가이드 (`pdf-flow-server`)

이 문서는 `pdf-flow-server`(구 `media-orchestrator`) 저장소에 구성된 모든 `GitHub Actions` 워크플로, 폐쇄망 대응 `.gitlab-ci.yml`, `Dependabot` 정책, 그리고 매주 월요일 자동 실행되는 기계 실측 리포트와 `GitHub Copilot(깃허브 코파일럿)` 파일 기반 코드 리뷰의 동작 원리와 운영 절차를 정리합니다.

---

## 1. 브랜치 전략: 확장형 트렁크 기반 개발 (`Scaled Trunk-Based Development`)

이 저장소는 `trunkbaseddevelopment.com`과 Google Cloud `DORA (DevOps Research and Assessment)` 표준에 따라 **단일 영구 트렁크(`main`) + 단기 브랜치 + Pull Request (풀 리퀘스트) 자동 게이트 + `Squash and merge (스쿼시 병합)`** 전략을 사용합니다.

| 항목 | 적용 규칙 (GitHub 서버 측 강제 포함) |
| :--- | :--- |
| **영구 브랜치** | `main` 단 1개 (`develop` 장기 통합 브랜치 미사용, 항상 배포 가능 상태 유지) |
| **단기 작업 브랜치** | `feat/*`, `fix/*`, `chore/*`, `docs/*`, `dependabot/*`, `chore/weekly-*` — **수명 수 시간~최대 1~2일** 목표, 소규모 배치로 자주 통합 |
| **병합 방식** | **`Squash and merge` 전용** (`allow_squash_merge: true`, `allow_merge_commit: false`, `allow_rebase_merge: false`, `required_linear_history: true`, `allow_auto_merge: true`) |
| **브랜치 정리** | 병합 직후 단기 브랜치 자동 삭제 (`delete_branch_on_merge: true`) |
| **보호 및 무결성** | `main` 필수 상태 검사 9종(`fast-gates`, `coverage`, `integration-and-e2e`, `secret-and-sast`, `iac-and-container-scan`, `frontend`, `sonar`, `Source Header`, `Terraform Cost Policy & Infracost ($10 Monthly Gate)`) · 병합 전 최신화(`strict: true`) · 관리자 우회 차단(`enforce_admins: true`) · 서명 커밋 필수(`required_signatures: true`) · 모든 외부 GitHub Actions 40자리 불변 커밋 `SHA` 고정 · 강제 푸시/삭제 차단 |
| **릴리스 및 구버전 핫픽스** | **배포 버튼은 사람이 직접 실행(지속적 전달, `workflow_dispatch` 전용)** — [`coralstay/canary-rollout-lab`](https://github.com/coralstay/canary-rollout-lab) 40자리 커밋 해시 고정 엔진 연동: `deploy.yml`(`dev` 0% 프리뷰 또는 `prod` 불변 다이제스트 0% 검수 후 카나리 1단계 `1%` 개방) → `rollout-control.yml`(빌드 없이 10~20초 고속 `advance` `1%→5%→25%→50%→100%` / `promote` / 비상 수동 `rollback`) + `canary-watchdog.yml`(카나리 활성 중 30분 주기 자동 감시·롤백). 화면·기능 분기는 서버 단일 정본(`/v1/capabilities`)과 `enforce_feature()` + 프론트엔드 `FeatureGate`로 제어. 온프레미스 구버전 긴급 패치가 실제 필요할 때만 태그(`vX.Y.Z`)에서 `release/vX.Y`를 **사후 분기**해 `cherry-pick` |

---

## 2. 전체 자동화 파이프라인 한눈에 보기

```mermaid
flowchart TD
    PR["풀 리퀘스트 · 브랜치 푸시"] --> CI["ci.yml (L1~L6 테스트 · 커버리지 >=80% · Terraform)"]
    PR --> SEC["security.yml (Gitleaks · Ruff S · npm audit · Checkov · Trivy · CycloneDX)"]
    PR --> SONAR["sonar.yml (임시 SonarQube 품질 게이트)"]
    PR --> COST["cost.yml (정적 비용 가드 · Infracost 월 $10 상한)"]

    MAIN["main 브랜치 병합 · 푸시"] --> CI
    MAIN --> SEC
    MAIN --> COST
    MANUAL["사람 수동 배포 버튼 (workflow_dispatch: dev / prod)"] --> DEPLOY["deploy.yml (ci.yml 재호출 -> CVE 차단 -> SLSA 증명 -> dev 프리뷰 태그 또는 prod 후보 검수 후 무중단 전환)"]

    DAILY["매일 03:00 한국 표준시 (18:00 협정 세계시)"] --> SEC

    MON0900["매주 월요일 09:00 한국 표준시"] --> DEP["dependabot.yml (uv · Docker · Terraform · Actions · npm)"]
    MON0900 --> WREP["weekly-report.yml (12종 도구 실측 -> docs/reports/ 풀 리퀘스트)"]
    MON0915["매주 월요일 09:15 한국 표준시"] --> WOPS["weekly-ops-report.yml (라이브 가용성·TLS·단가·공급망 -> docs/ops-reports/ 풀 리퀘스트)"]
    MON0930["매주 월요일 09:30 한국 표준시"] --> WREV["weekly-copilot-review.yml (증분 변경분 읽기 전용 리뷰 -> docs/reviews/ 풀 리퀘스트)"]
```

---

## 3. 워크플로 및 자동화 구성 전체 표

| 구성 파일 | 트리거 · 주기 | 핵심 검증·처리 단계 | 산출물 · 반영 방식 | 필요 비밀값 · 저장소 변수 |
| :--- | :--- | :--- | :--- | :--- |
| [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) | 풀 리퀘스트, `chore/weekly-*`·`_staging/**` 제외 푸시(`main` 포함), `workflow_call` | ① `fast-gates`: `Ruff` + `Bandit S`, `pytest` L1~L4, `Terraform fmt/validate/test`, 오프라인 비용 가드레일<br>② `frontend`: `npm ci`, `Vitest` 보고서, 빌드<br>③ `coverage`: 줄·분기 커버리지 `>=80%`, `docs/reports/` 무결성 대조(`--check`)<br>④ `integration-and-e2e`: `Docker Compose` 전체 스택 기동 후 L5 통합·L6 종단간 테스트 | `frontend-vitest-report`, `coverage-xml`, `verification-reports-raw` 아티팩트 및 실행 요약 출력 | 없음 (기본 `GITHUB_TOKEN`) |
| [`.github/workflows/security.yml`](../../.github/workflows/security.yml) | 풀 리퀘스트, `main` 푸시, 매일 03:00 한국 표준시(`0 18 * * *`), 수동 실행 | ① `secret-and-sast`: 전체 이력 `Gitleaks`, `Ruff --select S`, 프론트엔드 `npm audit --audit-level=high`<br>② `iac-and-container-scan`: `Checkov`(하드 게이트, `soft_fail: false`), `Trivy` 설정·컨테이너 취약점 차단(`HIGH`/`CRITICAL`), `SARIF` 보안 탭 업로드, `CycloneDX` 소프트웨어 자재 명세서 생성 | GitHub Security `SARIF` 경고, `container-sbom-cyclonedx` 아티팩트 | 기본 `GITHUB_TOKEN` |
| [`.github/workflows/sonar.yml`](../../.github/workflows/sonar.yml) | 풀 리퀘스트, 수동 실행 | 임시 `PostgreSQL 17` + `SonarQube Community` 서비스 컨테이너 기동, L1~L4 분기 커버리지 생성 후 `sonar-scanner-cli` 품질 게이트 대기 | 품질 게이트 통과/차단 | 없음 (매 실행마다 임시 관리자 비밀번호·토큰 자동 생성) |
| [`.github/workflows/cost.yml`](../../.github/workflows/cost.yml) | `deploy/gcp/**`·`infracost*.yml`·`scripts/cost_guard.py` 변경 풀 리퀘스트/`main` 푸시, 수동 실행 | 오프라인 정적 비용 가드레일(`deploy/gcp/check_cost_guardrails.py`) 항상 강제 → 인증 토큰 존재 시 `Infracost` v2 또는 v0.10 실행 후 `scripts/cost_guard.py`로 월 `$10 USD` 상한 강제 | `$GITHUB_STEP_SUMMARY` 요약표 및 멱등 풀 리퀘스트 비용표 코멘트(v2·v0.10 모두 지원), 상한 초과 시 차단 | 선택: `INFRACOST_CLI_AUTHENTICATION_TOKEN` 또는 `INFRACOST_API_KEY` |
| [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml) | **사람 수동 실행 전용(`workflow_dispatch`, `deploy_env: dev \| prod`, `canary_steps: 1,5,25,50`, `main` 전용)** | ① `ci.yml` 재호출 전체 통과 필수<br>② 불변 이미지 빌드 → `Trivy` 취약점 차단 → `CycloneDX` 소프트웨어 자재 명세서 → `Artifact Registry` 푸시 및 `@sha256:` 다이제스트 캡처 → `SLSA v1.0` 출처 증명<br>③ `dev`: `--no-traffic --tag=dev` 0% 개발 프리뷰 검수 / `prod`: 고정 해시 `coralstay/canary-rollout-lab` 엔진으로 `0%` 검수·워밍업 후 카나리 1단계(`1%`) 개방 및 집중 관찰(실패·취소 시 자동 `stable=100` 롤백) | `release-sbom-cyclonedx`, `SLSA` 증명, `dev` 프리뷰 태그 주소 또는 `prod` 카나리 1단계 요약 | 변수: `GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_DEPLOY_SERVICE_ACCOUNT` |
| [`.github/workflows/rollout-control.yml`](../../.github/workflows/rollout-control.yml) | **사람 수동 실행 전용(`workflow_dispatch`, `action: status \| advance \| promote \| rollback`)** | 빌드 없이 10~20초 만에 Cloud Run 카나리 단계 전진(`1%→5%→25%→50%→100%`), `prev-stable` 보존 승격, 또는 승격 후 비상 수동 롤백(`prev-stable=100`) 수행 | `$GITHUB_STEP_SUMMARY` JSON 결과 | 변수: `GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_DEPLOY_SERVICE_ACCOUNT` |
| [`.github/workflows/canary-watchdog.yml`](../../.github/workflows/canary-watchdog.yml) | 매 30분 스케줄(`*/30 * * * *`), 수동 실행 | 카나리 비활성 시 3초 만에 종료; 활성 카나리가 있으면 Cloud Monitoring `stable` 대 `canary` 지표 및 읽기 전용 프로브 대조 → 이상 시 즉시 `stable=100` 자동 롤백 | `$GITHUB_STEP_SUMMARY` 워치독 판정 | 변수: `GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_DEPLOY_SERVICE_ACCOUNT` |
| [`.github/workflows/weekly-report.yml`](../../.github/workflows/weekly-report.yml) | 매주 월요일 09:00 한국 표준시(`0 0 * * 1`), 수동 실행 | `SHA-256` 검증된 `gitleaks`·`trivy`·`kubeconform`·`actionlint` 설치 후 `scripts/generate_verification_reports.py` 실행 및 `--check` 무결성 검증 | `docs/reports/` 갱신 시 `chore/weekly-verification-report` 브랜치 풀 리퀘스트 생성·갱신 | 기본 `GITHUB_TOKEN` |
| [`.github/workflows/weekly-ops-report.yml`](../../.github/workflows/weekly-ops-report.yml) | 매주 월요일 09:15 한국 표준시(`15 0 * * 1`), 수동 실행 | [`scripts/generate_ops_report.py`](../../scripts/generate_ops_report.py)로 라이브 엔드포인트·`TLS` 만료·보안 헤더·서울 리전 실시간 단가·의존성 공급망·주간 활동을 원시 JSON으로 수집하고 `--check` 무결성 검증 | `docs/ops-reports/OPS_REPORT.md` 및 원시 JSON 갱신 시 `chore/weekly-ops-report` 브랜치 풀 리퀘스트 생성·갱신 | 기본 `GITHUB_TOKEN` (선택: Google Cloud 워크로드 신원 연합 변수) |
| [`.github/workflows/weekly-copilot-review.yml`](../../.github/workflows/weekly-copilot-review.yml) | 매주 월요일 09:30 한국 표준시(`30 0 * * 1`), 수동 실행 | 2단계 권한 분리 잡: ① `review` 잡(`contents: read`, 버전 고정 `@github/copilot@1.0.125`)으로 증분 변경분 읽기 전용 코드 리뷰·검증·아티팩트 업로드 → ② `open-pr` 잡(`contents: write`, `pull-requests: write`, `COPILOT_GITHUB_TOKEN` 미접근)으로 아티팩트 재검증 후 풀 리퀘스트 생성 | `docs/reviews/weekly/YYYY-MM-DD.md`·`docs/reviews/LATEST.md`를 `chore/weekly-copilot-review` 브랜치 풀 리퀘스트로 생성·갱신 | 필수 비밀값: `COPILOT_GITHUB_TOKEN` (개인 구독 세분화 개인 접근 토큰, `review` 잡에만 주입) |
| [`.github/dependabot.yml`](../../.github/dependabot.yml) | 매주 월요일 09:00 한국 표준시 | `uv`, `docker`, `terraform(/deploy/gcp)`, `github-actions`, `npm(/frontend)` 5개 생태계 묶음 업데이트 | 생태계별 그룹 풀 리퀘스트 자동 생성 | 없음 |
| [`.gitlab-ci.yml`](../../.gitlab-ci.yml) | 폐쇄망 `GitLab Runner` 파이프라인 | `lint_and_arch` → `unit_slice_contract`(커버리지 `>=80%`)·`frontend_test_build` → `security_sast`(`Ruff S`) | 온프레미스·폐쇄망 환경 지속적 통합 검증 | 없음 |

---

## 4. 주간 GitHub Copilot 파일 기반 코드 리뷰 동작 방식

### 4.1 기계 실측 리포트와 분리한 이유 (`Why · How · Verify · Limit`)

- **왜 분리했는가**: `weekly-report.yml`은 테스트·커버리지·보안 스캔 같은 **결정적 기계 실측(`docs/reports/`)**이며 `SHA-256` 무결성 검사와 연동됩니다. 반면 코파일럿 코드 리뷰는 **비결정적 대규모 언어 모델(Large Language Model) 정성 리뷰**이므로, 별도 워크플로·시차(09:00 vs 09:30)·별도 브랜치(`chore/weekly-copilot-review`)·별도 디렉터리(`docs/reviews/`)로 분리해 토큰 만료나 요청 한도 초과가 실측 리포트를 깨뜨리지 않게 격리했습니다.
- **어떻게 동작하는가**:
  1. `actions/checkout@v7.0.1`(`fetch-depth: 0`)으로 전체 커밋 이력을 내려받습니다.
  2. `COPILOT_GITHUB_TOKEN` 비밀값 존재 여부를 선행 검사합니다(미설정 시 실행 요약에 안내를 남기고 즉시 실패).
  3. [`scripts/weekly_copilot_review.py`](../../scripts/weekly_copilot_review.py)가 `docs/reviews/weekly/*.md` 중 가장 최근 파일의 기계 판독 메타데이터(`<!-- copilot-review-meta: {...} -->`)에서 직전 `head_commit`을 읽어 이번 비교 기준(`base_commit`)으로 삼습니다. 최초 실행이라 이전 파일이 없으면 최근 7일 커밋 범위의 직전 부모(또는 빈 트리)를 기준으로 잡습니다.
  4. 아래 잡음·순환 경로를 `git diff`에서 제외합니다.
     - `docs/reviews/**` (지난주 리뷰 문서를 다시 리뷰하는 순환 차단)
     - `docs/reports/**`, `references/**`, `**/*.bak`
     - 잠금 파일 및 생성 코드(`uv.lock`, `**/package-lock.json`, `**/pnpm-lock.yaml`, `**/yarn.lock`, `**/*_pb2.py`, `**/*_pb2_grpc.py`, `**/*.min.js`, `**/*.min.css`)
  5. 제외 후 변경 파일이 0건이면 코파일럿을 호출하지 않고 정상 종료합니다(요청 한도 절약).
  6. 변경 패치는 기본 `65,000`바이트(전체 프롬프트 `110,000`바이트) 상한 이내로 줄 단위 절단하며, 절단 시 생략 바이트 수를 문서 메타데이터에 명시합니다.
  7. [`copilot-instructions.md`](../../.github/copilot-instructions.md) 지침과 변경분을 전달해 버전 고정된 `@github/copilot@1.0.125` 명령줄 도구를 **읽기 전용 잡(`review`, `contents: read`)** 안에서 호출합니다.
     - 허용: `--allow-tool=read`
     - 차단: `--deny-tool=write`, `--deny-tool=shell`, `--deny-tool=url`, `--deny-tool=memory`, `--deny-tool=read(.env)`
  8. 응답에서 중복 메타데이터 주석을 살균한 뒤 `source-header` 규격 YAML 머리글과 메타데이터가 포함된 `docs/reviews/weekly/YYYY-MM-DD.md`(같은 날짜에 이미 파일이 있으면 `YYYY-MM-DD-2.md` 순번 할당)로 저장하고, 전체 주차 인덱스 `docs/reviews/LATEST.md`를 갱신합니다.
  9. `review` 잡에서 `python3 scripts/weekly_copilot_review.py --check`와 `docs/reviews/` 외부 무변경 가드를 통과하면 결과물을 `weekly-copilot-reviews` 아티팩트로 업로드합니다. 이후 별도 `open-pr` 잡(`contents: write`, `pull-requests: write`, `COPILOT_GITHUB_TOKEN` 비노출)이 아티팩트를 내려받아 `--check`와 외부 무변경 가드를 재검증한 뒤 `chore/weekly-copilot-review` 브랜치로 푸시해 풀 리퀘스트를 생성하거나 갱신합니다(`dry_run: true`이면 `open-pr` 잡을 건너뜁니다).
- **무엇으로 확인하는가**:
  - 로컬 단위 테스트(`pytest -m unit tests/unit/test_weekly_copilot_review.py`), 정적 검사(`ruff check`, `actionlint`, `source-header lint`), 로컬 미리보기(`python3 scripts/weekly_copilot_review.py --dry-run`)로 로직을 검증합니다.
  - 원격에서는 `workflow_dispatch` 1회 수동 실행으로 실제 리뷰 파일과 풀 리퀘스트 생성을 확인합니다.
- **대가와 한계**:
  - **기준 커밋 전진 조건**: 열린 `chore/weekly-copilot-review` 풀 리퀘스트를 `main`에 병합해야 다음 주 월요일 실행 시 그 파일의 `head_commit`이 새 기준점이 됩니다. 병합하지 않고 두면 다음 주에도 직전 `main` 기준 커밋부터 누적 비교합니다.
  - **대규모 변경 절단**: 주간 변경분이 `65,000`바이트를 넘으면 초과 패치가 절단되며, 대규모 언어 모델 특성상 오탐 가능성은 검토자가 최종 판정합니다.
  - **60일 비활성 중지**: 저장소에 60일 이상 커밋이 없으면 GitHub 정책상 정기 스케줄이 자동 비활성화되므로, 필요 시 `Actions` 탭에서 수동 재활성화해야 합니다.

---

## 5. 개인 구독 인증 (`COPILOT_GITHUB_TOKEN`) 및 자동 풀 리퀘스트용 개인 `GitHub App` 설정

이 저장소는 **권한 분리 원칙**에 따라 두 종류의 인증을 완전히 분리해 사용합니다.

### 5.1 주간 코드 리뷰 읽기 전용 인증 (`COPILOT_GITHUB_TOKEN`)
1. GitHub 웹 화면 우측 상단 프로필 → `Settings` → 좌측 하단 `Developer settings` → `Personal access tokens` → `Fine-grained tokens` → `Generate new token`으로 이동합니다.
2. 토큰 이름(예: `coralstay-weekly-copilot-review`)과 만료 기한(예: 90일 또는 180일)을 지정합니다.
3. 권한(`Account permissions`)에서 **`Copilot Requests`** 권한만 활성화하고 토큰을 발급합니다.
4. `media-orchestrator` 저장소의 `Settings` → `Secrets and variables` → `Actions` → `New repository secret`에 `COPILOT_GITHUB_TOKEN`으로 등록합니다(`review` 잡에만 주입됨).

### 5.2 자동 풀 리퀘스트 생성 및 서명 커밋용 개인 `GitHub App` (A안)
`main` 브랜치는 필수 상태 검사 7종과 커밋 서명 강제(`required_signatures: true`)를 요구하므로, 주간 리포트·운영 리포트·코드 리뷰 워크플로는 **`actions/create-github-app-token@v3.4.0`**과 [`scripts/create_verified_pr_commit.py`](../../scripts/create_verified_pr_commit.py)(`GraphQL createCommitOnBranch`)로 **1시간 유효 일회용 토큰**과 **GitHub 서명 검증(`Verified`) 커밋**을 생성합니다.

1. GitHub `Settings` → `Developer settings` → `GitHub Apps` → `New GitHub App`으로 이동합니다.
   - 이름: 예 `coralstay-weekly-pr-bot` (개인 계정 전용 `Only on this account`, Webhook `Active` 체크 해제)
   - Repository permissions: **`Contents: Read and write`**, **`Pull requests: Read and write`** (2개만 부여)
2. 생성 후 앱 화면에서 **`Client ID`**를 복사하고, 하단 `Private keys`에서 **`Generate a private key`**로 `.pem` 키 파일을 내려받습니다.
3. 좌측 `Install App`에서 본인 계정의 대상 저장소(`media-orchestrator`, `settlebook`, `coralstay`)에만 선택 설치합니다.
4. 각 저장소의 `Settings` → `Secrets and variables` → `Actions`에 아래 2개 항목을 등록합니다.
   - Variables 탭 → `PR_APP_CLIENT_ID`: 2단계에서 복사한 `Client ID`
   - Secrets 탭 → `PR_APP_PRIVATE_KEY`: 2단계 `.pem` 파일 전문
5. 설정이 끝나면 주간 워크플로가 연 풀 리퀘스트가 즉시 `Verified` 서명 커밋을 포함하고 `ci.yml`·`security.yml`·`sonar.yml` 필수 검사를 자동 실행합니다(미설정 시 `GITHUB_TOKEN`으로 안전 폴백).

---

## 6. 일상 운영 및 수동 검증 명령

### 원격 수동 실행 (`workflow_dispatch`)

GitHub `Actions` → `weekly-copilot-review` → `Run workflow`에서 아래 입력을 선택할 수 있습니다.

- `review_mode`:
  - `incremental` (기본값): 직전 리뷰 이후(또는 최근 7일) 변경분만 리뷰
  - `full-snapshot`: 저장소 전체 기준 스냅샷 리뷰(최초 점검이나 대규모 재점검 시 사용)
- `base_ref`: 특정 커밋 해시나 태그(예: `HEAD~5`)부터 강제 비교할 때 입력
- `model`: 기본 코파일럿 모델 대신 특정 모델을 지정하고 싶을 때 입력
- `dry_run`: `true` 선택 시 리뷰 파일 생성·`--check` 무결성 검증·아티팩트 업로드까지만 수행하고 풀 리퀘스트는 생략

### 로컬 점검 명령

```bash
# 1. 주간 리뷰 변경 범위·절단 여부·프롬프트 크기 미리보기 (Copilot 호출 없음)
python3 scripts/weekly_copilot_review.py --dry-run

# 2. 주간 리뷰 스크립트 단위 테스트 및 린트
.venv/bin/ruff check scripts tests/unit/test_weekly_copilot_review.py
.venv/bin/pytest -v -m unit tests/unit/test_weekly_copilot_review.py

# 3. 워크플로 문법 및 파일 헤더 규칙 점검
actionlint .github/workflows/*.yml
source-header lint --strict .

# 4. act로 풀 리퀘스트 푸시 전 로컬 GitHub Actions 잡 사전 검증 (.actrc 자동 적용)
act pull_request -W .github/workflows/ci.yml -j source-header
act pull_request -W .github/workflows/cost.yml -j cost-guardrails

# 5. 실시간 Google Cloud 서버리스 배포 상태·고아 과금 자원(GKE·Cloud SQL·고정 IP·포워딩 규칙·VPC 커넥터) 0건 일괄 점검
python3 scripts/check_deploy_status.py
python3 scripts/check_deploy_status.py --json

# 6. GitHub main 브랜치 보호 정책(필수 검사 9종·enforce_admins·서명) 드리프트 점검
python3 scripts/check_branch_protection.py
```
