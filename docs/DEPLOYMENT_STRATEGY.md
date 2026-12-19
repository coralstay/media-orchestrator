---
title: media-orchestrator 배포 전략 — 서버리스 카나리 배포 및 A/B 테스트 결합 명세
description: '카나리 배포를 A/B 테스트에 활용하는 업계 1차 근거·직접 검증 링크와 media-orchestrator Cloud Run 서버리스 카나리·CNCF OpenFeature 기능 플래그·승인 게이트·롤백 전략 단일 명세'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# media-orchestrator 배포 전략 — 서버리스 카나리 배포 및 A/B 테스트 결합 명세

이 문서는 **① "카나리 배포를 A/B 테스트에 함께 태우는 방식이 실제로 쓰이는가?"에 대한 1차 공식 출처 검증 링크**와 **② `media-orchestrator` Google Cloud Run 서버리스 카나리 배포(`1% → 5% → 25% → 50%`)·`50:50` A/B 실험 창·Cloud Native Computing Foundation OpenFeature (오픈피처) 기능 플래그·승인 게이트·롤백 전략의 단일 정본(Single Source of Truth)**을 한 파일로 정리합니다.

---

## 1. 사실 확인 (Fact-Check): 카나리 배포를 A/B 테스트에 활용하는 방식은 사실인가?

**결론: 사실입니다.** 다만 아무 조건 없이 `1%` 무작위 카나리를 곧바로 A/B 테스트로 쓰는 것이 아니라, **점진적 배포(Progressive Delivery) 인프라의 트래픽 분할·대조군(`baseline`)·세션 고정(Session Affinity)·애플리케이션 기능 플래그 버킷팅을 결합**해 단계별로 역할(`1%~5%` 안전성 가드레일 → `50:50` 또는 결정론적 해시 고정 A/B 실험 창)을 나누는 방식이 오픈소스 표준과 빅테크 실무에서 정립되어 있습니다.

아래 모든 링크는 **2026-12-19 기준 실시간 `HTTP 200` 응답을 직접 확인한 1차 정본 출처**이며, 클릭해 원문을 바로 검증할 수 있습니다.

| 출처 · 조직 | 1차 정본 검증 링크 | 원문에서 직접 확인할 사실 · 근거 |
| :--- | :--- | :--- |
| **Google Cloud Run 공식 문서** | [Rollbacks, gradual rollouts, and traffic migration](https://docs.cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration) | Cloud Run 리비전 트래픽 분할(`gcloud run services update-traffic --to-revisions=...`)과 리비전 태그(`--tag`)를 점진적 롤아웃(카나리)·롤백·트래픽 분할 실험의 기본 메커니즘으로 명시 |
| **Google Cloud Run 세션 고정 문서** | [Configure session affinity](https://docs.cloud.google.com/run/docs/configuring/session-affinity) | Cloud Run `session_affinity`가 **최선형(Best-effort)** 쿠키 기반 고정임을 명시(인스턴스 스케일-투-제로·재시작 시 재할당 가능 → 엄밀한 사용자 고정 A/B 시 애플리케이션 결정론적 해시 버킷팅 필요 근거) |
| **Flux Flagger 공식 문서** *(CNCF 생태계)* | [Flagger Deployment Strategies — A/B Testing](https://docs.flagger.app/usage/deployment-strategies#a-b-testing) | `Canary` 커스텀 리소스 자체에 **`A/B Testing`** 모드가 1급 전략으로 내장됨. `spec.analysis.match`에 HTTP 헤더(`x-canary`)나 쿠키(`canary=always`) 조건을 지정하면 카나리 컨트롤러가 세션 고정 기반 A/B 실험으로 전환 |
| **Argo Rollouts 공식 문서** *(CNCF)* | [Argo Rollouts Canary](https://argo-rollouts.readthedocs.io/en/stable/features/canary/) · [Argo Rollouts Experiment](https://argo-rollouts.readthedocs.io/en/stable/features/experiment/) | 카나리 단계 도중 `Experiment` 리소스로 기존 버전(`baseline`)과 신규 버전(`canary`)을 나란히 실행하고 `AnalysisRun`으로 동시 메트릭·A/B 비교 후 승격·롤백 |
| **Google Site Reliability Engineering (사이트 신뢰성 공학) 워크북** | [Google SRE Workbook — Canarying Releases](https://sre.google/workbook/canarying-releases/) | 카나리 릴리스를 **"일부 사용자 집단에 대한 제어된 실험(A/B 비교)"** 관점으로 설명하며, 시간대별 트래픽 교란을 막기 위한 동일 시점 대조군 비교와 자동화 검증 원칙을 명세 |
| **Netflix & Google — Kayenta (자동 카나리 분석)** | [Google Cloud & Netflix Kayenta 공식 발표](https://cloud.google.com/blog/products/gcp/introducing-kayenta-an-open-automated-canary-analysis-tool-from-google-and-netflix) · [Spinnaker Kayenta 가이드](https://spinnaker.io/docs/guides/user/canary/) · [spinnaker/kayenta GitHub](https://github.com/spinnaker/kayenta) | 동일 규모 전용 `baseline`(A) 대 `canary`(B) 클러스터의 시계열 지표에 비모수 **Mann-Whitney U 검정(맨-휘트니 U 검정)**을 적용해 자동 승격/롤백을 판정하며, 판정기 오탐 검증용 **A/A 테스트**를 권장 |
| **Martin Fowler** | [CanaryRelease](https://martinfowler.com/bliki/CanaryRelease.html) · [Feature Toggles](https://martinfowler.com/articles/feature-toggles.html) | 카나리 릴리스와 A/B 테스트가 **트래픽 라우팅 메커니즘을 공유**함을 명시하면서도, 목적(운영 리스크 완화 vs 제품 가설 검정)과 기능 토글(Feature Toggle) 분리 원칙을 구분 |
| **Ron Kohavi · Diane Tang · Ya Xu** *(Microsoft · Google · LinkedIn)* | [Trustworthy Online Controlled Experiments 공식 안내](https://experimentguide.com/) · [Cambridge University Press 정본](https://www.cambridge.org/core/books/trustworthy-online-controlled-experiments/D97B26382EB0EB2DC2019A7A7B518F59) | 점진적 노출 램프업(`1% → 5% → 10% → 50%`)과 온라인 A/B 실험을 단일 파이프라인으로 통합하는 표준 방법론 정립(초기 `1~5%` 안전성 검증, `50:50` 최대 검정력 판정, 표본 비율 불일치·심슨의 역설 차단) |

---

## 2. 왜 이 전략이 필요한가 (Why · 문제와 설계 배경)

1. **PDF 파싱·추론 회귀의 전면 전파 차단**: `media-orchestrator`는 외부 PDF 업로드·검증·포터블 마크다운(`.pmd.md`) 변환을 처리하는 공개 게이트웨이이므로, 파서 회귀·메모리 초과·보안 필터 오동작이 전체 요청으로 퍼지기 전에 `0%` 사전 검수 + `1%` 카나리에서 조기 차단하고 10~20초 안에 `prev-stable`로 복구해야 합니다.
2. **카나리 교차 리비전 작업 상태 단절 방지 (`S08`)**: Cloud Run 월 $10 서버리스 모드(`managed`)는 상시 데이터베이스 대신 컨테이너 내부 `/tmp/media_orch.db`를 쓰므로, 카나리(`1~50%`) 중 리비전 A에 등록한 작업을 리비전 B가 조회할 때 `404`가 날 수 있습니다. 이를 막기 위해 공유 `StoragePort` (`Google Cloud Storage`) 상태 폴백([test_shared_job_state_canary_s08.py](../tests/unit/test_shared_job_state_canary_s08.py))을 선행 구현했습니다.
3. **인프라 배포와 제품 기능 실험의 2계층 분리 + 월 $10 비용 가드 유지**: 추가 상시 로드밸런서(월 $18+)나 외부 상용 실험 플랫폼 없이, **① Cloud Run 네이티브 카나리(`coralstay/canary-rollout-lab`)**와 **② 애플리케이션 내장 Cloud Native Computing Foundation OpenFeature 객체지향 피처 플래그(`media_platform.feature_flags`)**의 2계층으로 추가 클라우드 비용 `$0.00/월`을 유지합니다.

---

## 3. 어떻게 동작하는가 (How · 2계층 배포 및 카나리-A/B 흐름)

```mermaid
flowchart TD
    PUSH["단기 브랜치 PR -> main Squash 병합 (서명 필수)"] --> CI["ci.yml (L1~L4 · Ruff/Bandit · mypy · actionlint · Coverage >= 80% · Terraform · Frontend)"]
    CI --> DISPATCH["사람 수동 실행: deploy.yml (dev / prod)"]
    DISPATCH --> GATE{"GitHub Environment: production (coralstay 승인 필수)"}
    GATE -->|승인| BUILD["이미지 빌드 -> Trivy 0-CVE -> CycloneDX SBOM -> @sha256 푸시 -> SLSA v1.0 증명"]
    BUILD --> PROBE["0% 사전 검수: 워밍업 3회 + 합성 프로브 15건(/v1/health·/readyz·/v1/capabilities) + Zero Trust acceptance_check.py"]
    PROBE --> C1["media-orchestrator-gateway (ingress=all · session_affinity=true): 99% stable : 1% canary + 120s 관찰"]
    C1 -->|장애 · 실패| RB["Safety Cleanup Rollback (S11): prev-stable=100% 자동 복구"]
    C1 -->|정상| STEP5["rollout-control.yml (production 승인): 1% -> 5% -> 25%"]
    STEP5 --> AB50["50% : 50% 정지 구간 — K_REVISION 인프라 A/B 또는 OpenFeature 단조 SHA-256 버킷 실험 창"]
    AB50 -->|B 우세 · 비열등| PROMOTE["rollout-control.yml (promote): 신규 100% 승격 (prev-stable 보존)"]
    AB50 -->|B 열화 · 이상| MANUAL_RB["rollout-control.yml (rollback): 10~20초 내 prev-stable 100% 복구"]
```

### 3.1 계층 1 — 인프라 카나리 계약 ([deploy.yml](../.github/workflows/deploy.yml) · [rollout.json](../deploy/rollout.json))

| 항목 | 구성 값 · 계약 |
| :--- | :--- |
| **배포 대상 서비스** | `media-orchestrator-gateway` (`ingress: all`, `session_affinity: true`, 서울 리전 `asia-northeast3`) |
| **고정 롤아웃 엔진** | `coralstay/canary-rollout-lab@2d801cc4d86bc4e79bd6151cab74896bca72e79c` (40자리 불변 커밋 고정) |
| **사전 검증 (0% 트래픽)** | 불변 `@sha256` 검증(`S14`) → 워밍업 3회 + 읽기 전용 합성 프로브 3종(`/v1/health`, `/readyz`, `/v1/capabilities`) × 5라운드 = **15건**(`min_canary_requests: 15`, `S01` 맹목 승격 차단) + Zero Trust 인증 포함 `deploy/onprem/acceptance_check.py` (익명 `401` 차단 · 정상 PDF→`.pmd.md` 변환 · 악성 PDF `403` 차단) |
| **기본 단계 · 관찰 시간** | `1% → 5% → 25% → 50%` · 개방·승격 직후 `soak_seconds: 120` 집중 관찰 |
| **자동 중단·롤백 임계치** | 오류율 `> 2.0%` (또는 대조군 대비 `+1.5%p`, `25%` 이상 즉시 중단), 95번째 백분위수 지연 `> 3,000ms` (또는 대조군 `2배` 초과 & `250ms` 이상 회귀), 인스턴스 크래시 `> 0`, 합성 점검 실패 `> 0` |
| **지속 감시 · 비상 롤백** | [canary-watchdog.yml](../.github/workflows/canary-watchdog.yml) 30분 주기 자동 대조 감시(`max_canary_age_hours: 24.0`), [rollout-control.yml](../.github/workflows/rollout-control.yml) `rollback`으로 빌드 없이 10~20초 내 `prev-stable=100%` 복구 |

### 3.2 계층 2 — 카나리 중 A/B 테스트 및 CNCF OpenFeature 피처 플래그 결합

1. **`1% → 5% → 25%` 구간 (안전성 가드레일 전용)**:
   - 통계적 A/B 승부 구간이 아니라 장애·파서 회귀·보안 차단 이상을 조기 검출하는 안전망으로 사용합니다.
   - 리비전 간 작업 상태 조회 불일치는 공유 `StoragePort` (`Google Cloud Storage`) 상태 폴백(`S08`)으로 방지합니다.
2. **`50% : 50%` 정지 구간 (인프라 리비전 A/B 창)**:
   - [rollout-control.yml](../.github/workflows/rollout-control.yml)에서 `advance`로 `50%`에 도달한 뒤 즉시 `promote`하지 않고, 동일 시간 창에서 Cloud Run `K_REVISION` 기준으로 A(`stable`) vs B(`canary`)의 응답 지연 분포·문서 변환 성공률·품질 규칙(`R1~R9`) 통과율을 비교합니다(이전 `1%`·`5%` 구간 데이터와 합산하지 않아 심슨의 역설을 차단).
3. **애플리케이션 결정론적 A/B (CNCF OpenFeature 내장 엔진)**:
   - 다중 요청·재방문 고객 단위의 엄밀한 고정 배정(Sticky Assignment)이 필요할 때는 Cloud Run 최선형 `session_affinity`에만 의존하지 않고, 이미 구현된 [`media_platform.feature_flags`](../platform/src/media_platform/feature_flags/__init__.py)의 **단조 `SHA-256` 비율 버킷팅(`PercentageRolloutRule` · `compute_rollout_bucket`, `1% → 5% → 25% → 50% → 100%`)**, `AuditTelemetryHook`, `FeatureStrategyRouter`, `FlagLifecycleAuditor`([test_openfeature_oop.py](../tests/unit/test_openfeature_oop.py))를 사용합니다.

### 3.3 승인 게이트 및 권한 경계
- **사람 승인 필수 경계**: [deploy.yml](../.github/workflows/deploy.yml)의 `prod` 실행과 [rollout-control.yml](../.github/workflows/rollout-control.yml)의 `advance`/`promote`는 모두 GitHub Environment `production` (`required_reviewers: [coralstay]`) 승인을 통과해야 실행됩니다.
- **비상 롤백 경계**: [rollout-control.yml](../.github/workflows/rollout-control.yml)의 `rollback`은 `production-rollback` 환경으로 분리되어 장애 시 10~20초 안에 즉시 `prev-stable=100%`로 되돌립니다.

---

## 4. 무엇으로 확인하는가 (Verify · 직접 실행 검증 절차)

```bash
# 1) 워크플로 계약·OpenFeature A/B 버킷팅·S08 카나리 공유 상태 단위/아키텍처 테스트
.venv/bin/pytest -v tests/architecture/test_ci_cd_pipeline_contract.py \
  tests/unit/test_openfeature_oop.py \
  tests/unit/test_shared_job_state_canary_s08.py

# 2) source-header 엄격 검사 및 GitHub Actions 문법 검사
~/githubs/bin/source-header lint --strict .
~/githubs/bin/actionlint .github/workflows/*.yml

# 3) GitHub main 브랜치 보호 및 production 환경 필수 리뷰어 드리프트 점검
python3 scripts/check_branch_protection.py

# 4) 운영 Cloud Run 현재 트래픽 분배·태그(stable/canary/prev-stable) 즉시 조회
gh workflow run rollout-control.yml --ref main -f action=status

# 5) 운영 카나리 1단계(1%) 시작 요청 (GitHub production 환경에서 coralstay 클릭 승인 필요)
gh workflow run deploy.yml --ref main -f deploy_env=prod -f canary_steps=1,5,25,50
```

---

## 5. 어디까지이고 대가·한계는 무엇인가 (Limit & Trade-off)

- **보안·규약 불변식 불침범 (도메인 경계)**: Zero Trust 인증(`client`/`admin` 역할 분리), 악성 PDF 차단(`403`), 업로드 용량 상한(`30 MiB`), 포터블 마크다운(`.pmd.md`) 규격 계약과 데이터베이스 스키마 호환성은 A/B 실험 대상에서 제외합니다. 실험 대상은 파서·전사 품질 개선, 프론트엔드 업로드 사용자 경험(User Experience), 진단 출력 전략 등 하위 호환 범위로 한정합니다.
- **Cloud Run 기본 `session_affinity` 한계**: Cloud Run의 최선형 세션 고정은 스케일-투-제로나 인스턴스 재시작 시 동일 사용자가 다른 리비전으로 재할당될 수 있으므로, 다중 일자·재방문 사용자 단위 A/B에는 내장 CNCF OpenFeature `SHA-256` 해시 버킷팅을 사용해야 합니다.
- **월 $10 서버리스 임시 SQLite 제약**: Cloud Run `managed` 모드는 유휴 스케일 0 전환 시 로컬 `/tmp/media_orch.db` 이력이 초기화되며, 카나리 중 활성 작업 상태만 공유 `Google Cloud Storage` 폴백(`S08`)으로 일관성을 보장합니다. 영구 비동기 이력이 필요한 환경은 `docker-compose.yml` / `vm_compose` (`PostgreSQL 17` + `RabbitMQ 4` + `Redis 7`)를 사용합니다.
- **동시 1개 리비전 A/B 제약**: 리비전 트래픽 분할 기반 A/B는 서비스당 동시에 1개 실험만 수행할 수 있으며, 복수 동시 실험이 필요할 때는 애플리케이션 OpenFeature 플래그 계층으로 분리합니다.
