---
title: media-orchestrator 기술 스택 추적 — 04. 인프라 · 지속적 배포(CD) · 공급망
description: 'Google Cloud Run, Artifact Registry, Secret Manager, Cloud Billing, Terraform 1.16, Docker/Compose, Kubernetes/Kustomize, Caddy, 카나리·A/B 롤아웃, Workload Identity Federation, CycloneDX SBOM, SLSA v1.0'
authors: [coralstay]
license: AGPL-3.0-only
status: draft
created_date: '2026-12-19'
updated_date: '2026-12-19'
---

# 04. 인프라 · 지속적 배포(CD) · 공급망 (`media-orchestrator`)

> 상위 지도: [`docs/tech-stack/README.md`](README.md) · 단일 정본: [`catalog.json`](catalog.json)

Google Cloud Run, Artifact Registry, Secret Manager, Cloud Billing, Terraform 1.16, Docker/Compose, Kubernetes/Kustomize, Caddy, 카나리·A/B 롤아웃, Workload Identity Federation, CycloneDX SBOM, SLSA v1.0

## 목차

- [Google Cloud Run (v2) (`Cloud Run v2 (hashicorp/google 6.50.0)` — 서버리스 컨테이너 런타임 (CD 타깃))](#google-cloud-run-v2-cloud-run-v2-hashicorpgoogle-6500)
- [Google Artifact Registry · Secret Manager · Billing Budget (`hashicorp/google 6.50.0 · Billing Catalog API v1` — 클라우드 레지스트리 · 비밀 관리 · 비용 예산)](#google-artifact-registry-secret-manager-billing-budget-hashicorpgoogle-6500-billing-catalog-api-v1)
- [Terraform (IaC · Test · Check · Drift) (`1.16.0 (hashicorp/google 6.50.0 잠금)` — 코드형 인프라 (Infrastructure as Code))](#terraform-iac-test-check-drift-1160-hashicorpgoogle-6500-잠금)
- [Docker & Docker Compose (온프레미스 · 폐쇄망 번들) (`Dockerfile 1.7 · Compose v5` — 컨테이너 패키징 · 온프레미스 오케스트레이션)](#docker-docker-compose-온프레미스-폐쇄망-번들-dockerfile-17-compose-v5)
- [Kubernetes & Kustomize (`K8s apps/v1 · Kustomize v1beta1` — 온프레미스 컨테이너 오케스트레이션)](#kubernetes-kustomize-k8s-appsv1-kustomize-v1beta1)
- [Caddy (온프레미스 엣지 리버스 프록시) (`Caddy v2 (HTTP/1.1 · HTTP/2 · HTTP/3 QUIC)` — 엣지 리버스 프록시 · 자동 TLS)](#caddy-온프레미스-엣지-리버스-프록시-caddy-v2-http11-http2-http3-quic)
- [Progressive Delivery & Canary/A-B Rollout (canary-rollout-lab) (`pinned SHA a5539614c402` — 점진적 배포 · S08 상태 공유 · 자동 롤백)](#progressive-delivery-canarya-b-rollout-canary-rollout-lab-pinned-sha-a5539614c402)
- [Workload Identity Federation · CycloneDX SBOM · SLSA v1.0 (`auth v3 · CycloneDX 1.6 · attest-build-provenance v4` — CD 무키 인증 · 공급망 무결성 증명)](#workload-identity-federation-cyclonedx-sbom-slsa-v10-auth-v3-cyclonedx-16-attest-build-provenance-v4)

---

## Google Cloud Run (v2) (`Cloud Run v2 (hashicorp/google 6.50.0)`)

- **분류 · 역할**: `서버리스 컨테이너 런타임 (CD 타깃)` — 단일 게이트웨이(FastAPI + 정적 React 번들) 스케일-투-제로(min=0, max=1, cpu_idle=true) 무트래픽 dev 프리뷰 및 카나리 운영
- **공식 문서 루트**: [https://cloud.google.com/run/docs](https://cloud.google.com/run/docs)
- **오픈소스 저장소 (고정 기준 `v8.12.0`)**: [https://github.com/hashicorp/terraform-provider-google](https://github.com/hashicorp/terraform-provider-google)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/gcp/main.tf`](../../deploy/gcp/main.tf) | min=0, max=1, cpu=1, memory=1Gi, cpu_idle=true, /readyz·/healthz 프로브, ignore_changes |
| [`deploy/gcp/checks.tf`](../../deploy/gcp/checks.tf) | managed_scale_to_zero_and_least_privilege 연속 검증 |
| [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml) | --no-traffic --tag=dev --session-affinity 프리뷰 및 prod 카나리 1단계 개방 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Cloud Run 리비전 태그 및 카나리 트래픽 분할** | [바로가기](https://cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration) | 불변 다이제스트 리비전을 0% 태그 URL에서 사전 검수 후 1→5→25→50→100% 단계적 승격 |
| **세션 어피니티 (Session Affinity)** | [바로가기](https://cloud.google.com/run/docs/configuring/session-affinity) | 카나리·A/B 실험 중 동일 클라이언트 요청을 일관된 리비전 인스턴스로 유도 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Terraform Google Provider Cloud Run v2 리소스** | [소스 코드 보기](https://github.com/hashicorp/terraform-provider-google/blob/v8.12.0/google/services/cloudrunv2/resource_cloud_run_v2_service.go#L96-L126) | 리비전 템플릿·스케일링·프로브·Secret Manager 환경 변수를 Cloud Run v2 API로 관리 |

---

## Google Artifact Registry · Secret Manager · Billing Budget (`hashicorp/google 6.50.0 · Billing Catalog API v1`)

- **분류 · 역할**: `클라우드 레지스트리 · 비밀 관리 · 비용 예산` — 불변 @sha256 컨테이너 보관(keep_count=10), 제로 트러스트 API 키 주입, 월 14,000원 예산 경보 및 서울 단가 실측
- **공식 문서 루트**: [https://cloud.google.com/secret-manager/docs](https://cloud.google.com/secret-manager/docs)
- **오픈소스 저장소 (고정 기준 `v8.12.0`)**: [https://github.com/hashicorp/terraform-provider-google](https://github.com/hashicorp/terraform-provider-google)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/gcp/main.tf`](../../deploy/gcp/main.tf) | Artifact Registry(keep_count=10), client/admin API 키 Secret Manager, 월 14,000 KRW Budget |
| [`scripts/live_pricing.py`](../../scripts/live_pricing.py) | 서울 리전 4개 서비스·9개 SKU 실시간 단가 조회 및 문서당 단위 원가 산정 |
| [`deploy/gcp/check_cost_guardrails.py`](../../deploy/gcp/check_cost_guardrails.py) | 오프라인 정적 비용 가드레일(Cloud SQL/GKE/GPU 금지, keep_count<=10, 예산 상한 강제) |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Artifact Registry 자동 정리 정책** | [바로가기](https://cloud.google.com/artifact-registry/docs/repositories/cleanup-policy) | 최근 10개 버전만 보존해 무료 티어(0.5 GiB) 초과 스토리지 비용 누적 방지 |
| **Cloud Billing 예산 임계치 및 예측 경보** | [바로가기](https://cloud.google.com/billing/docs/how-to/budgets) | 실제 지출(50/80/100%)과 예측 지출(100%) 경보로 월 14,000원 예산 보호 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Terraform Artifact Registry 리소스** | [소스 코드 보기](https://github.com/hashicorp/terraform-provider-google/blob/v8.12.0/google/services/artifactregistry/resource_artifact_registry_repository.go#L253-L283) | Docker 저장소 및 cleanup_policies를 선언적으로 동기화 |
| **Terraform Secret Manager 리소스** | [소스 코드 보기](https://github.com/hashicorp/terraform-provider-google/blob/v8.12.0/google/services/secretmanager/resource_secret_manager_secret.go#L122-L152) | 평문을 tfstate에 남기지 않고 비밀 컨테이너와 최소 권한 IAM 바인딩을 관리 |
| **Terraform Billing Budget 리소스** | [소스 코드 보기](https://github.com/hashicorp/terraform-provider-google/blob/v8.12.0/google/services/billingbudgets/resource_billing_budget.go#L107-L137) | user_project_override 별칭 프로바이더로 월간 예산 규칙을 선언 |

---

## Terraform (IaC · Test · Check · Drift) (`1.16.0 (hashicorp/google 6.50.0 잠금)`)

- **분류 · 역할**: `코드형 인프라 (Infrastructure as Code)` — 전체 GCP 인프라 선언적 관리, GCS 원격 상태, 생명주기 조건·연속 check·오프라인 mock 테스트 6종·일일 드리프트 감지
- **공식 문서 루트**: [https://developer.hashicorp.com/terraform/docs](https://developer.hashicorp.com/terraform/docs)
- **오픈소스 저장소 (고정 기준 `b32cc59736f35b2498b267aa683ae043cbb05a59`)**: [https://github.com/hashicorp/terraform](https://github.com/hashicorp/terraform)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/gcp/versions.tf`](../../deploy/gcp/versions.tf) | backend 'gcs' 원격 상태 및 기본/billing 이중 프로바이더 구성 |
| [`deploy/gcp/checks.tf`](../../deploy/gcp/checks.tf) | 연속 검증 check 블록 2종(스케일-투-제로/최소 권한 + WIF 브랜치 잠금) |
| [`deploy/gcp/tests/gcp_stack.tftest.hcl`](../../deploy/gcp/tests/gcp_stack.tftest.hcl) | 6개 오프라인 mock_provider 단위 테스트(4 긍정 + 2 expect_failures) |
| [`.github/workflows/drift-check.yml`](../../.github/workflows/drift-check.yml) | 매일 09:40 KST 읽기 전용 plan -detailed-exitcode -lock=false 드리프트 감지 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Terraform 테스트 프레임워크 (mock_provider)** | [바로가기](https://developer.hashicorp.com/terraform/language/tests) | 클라우드 API 호출 없이 managed/vm_compose 분기와 보안·비용 불변식을 단위 검증 |
| **연속 검증 check 블록** | [바로가기](https://developer.hashicorp.com/terraform/language/checks) | 매 plan/드리프트 실행마다 인프라 불변 조건 위반을 감지해 알림 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Terraform test 실행 커맨드 (command/test.go)** | [소스 코드 보기](https://github.com/hashicorp/terraform/blob/b32cc59736f35b2498b267aa683ae043cbb05a59/internal/command/test.go#L108-L138) | 오프라인 mock_provider와 expect_failures 시나리오를 실행하는 테스트 런타임 |
| **Terraform check 평가 노드 (node_check.go)** | [소스 코드 보기](https://github.com/hashicorp/terraform/blob/b32cc59736f35b2498b267aa683ae043cbb05a59/internal/terraform/node_check.go#L153-L183) | 인프라 플랜 완료 후 연속 불변식 assert를 평가하는 그래프 노드 |

---

## Docker & Docker Compose (온프레미스 · 폐쇄망 번들) (`Dockerfile 1.7 · Compose v5`)

- **분류 · 역할**: `컨테이너 패키징 · 온프레미스 오케스트레이션` — 3단계 멀티스테이지 최소 비루트 이미지(UID 10001), 8개 서비스 풀스택 Compose, SHA-256 검증 폐쇄망 tar 번들러
- **공식 문서 루트**: [https://docs.docker.com/](https://docs.docker.com/)
- **오픈소스 저장소 (고정 기준 `v27.5.0`)**: [https://github.com/moby/moby](https://github.com/moby/moby)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`Dockerfile`](../../Dockerfile) | Node SPA 빌드 -> uv 잠금 Python 빌드 -> pip 제거 비루트(UID 10001) 런타임 |
| [`docker-compose.yml`](../../docker-compose.yml) | PostgreSQL·RabbitMQ·Redis·MinIO·migrate·gateway·worker·Prometheus·Alertmanager 스택 |
| [`deploy/onprem/bundle_airgap.py`](../../deploy/onprem/bundle_airgap.py) | docker save/load + SHA-256 매니페스트 검증 폐쇄망 반입 번들러 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Dockerfile 멀티스테이지 및 최소 런타임 보안** | [바로가기](https://docs.docker.com/build/building/multi-stage/) | 빌드 도구(Node, uv, pip)를 최종 런타임에서 제거해 이미지 CVE 공격 표면 축소 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Moby BuildKit 빌더 (builder.go)** | [소스 코드 보기](https://github.com/moby/moby/blob/v27.5.0/builder/builder-next/builder.go#L242-L272) | 멀티스테이지 의존성 그래프를 병렬 실행하고 캐시 레이어를 합성 |
| **Docker Compose Up 오케스트레이터 (up.go)** | [소스 코드 보기](https://github.com/docker/compose/blob/ed976f1cd44706721029ef2b9e02371e558b5228/pkg/compose/up.go#L45-L75) | depends_on service_healthy 조건에 따라 migrate 완료 후 게이트웨이·워커를 기동 |

---

## Kubernetes & Kustomize (`K8s apps/v1 · Kustomize v1beta1`)

- **분류 · 역할**: `온프레미스 컨테이너 오케스트레이션` — Pod Security Standard restricted 네임스페이스, 비루트 읽기 전용 루트 Deployment, 최소 권한 NetworkPolicy 선언
- **공식 문서 루트**: [https://kubernetes.io/docs/home/](https://kubernetes.io/docs/home/)
- **오픈소스 저장소 (고정 기준 `v1.32.0`)**: [https://github.com/kubernetes/kubernetes](https://github.com/kubernetes/kubernetes)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/k8s/namespace.yaml`](../../deploy/k8s/namespace.yaml) | Pod Security Admission restricted(enforce/audit/warn) 레이블 적용 |
| [`deploy/k8s/gateway-deployment.yaml`](../../deploy/k8s/gateway-deployment.yaml) | automountServiceAccountToken=false, readOnlyRootFilesystem, capabilities drop ALL, seccomp |
| [`deploy/k8s/networkpolicy.yaml`](../../deploy/k8s/networkpolicy.yaml) | 게이트웨이·워커·인프라 포트 최소 허용 NetworkPolicy |
| [`deploy/k8s/kustomization.yaml`](../../deploy/k8s/kustomization.yaml) | Kustomize 리소스 조합 진입점 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Kubernetes Pod Security Standards (Restricted)** | [바로가기](https://kubernetes.io/docs/concepts/security/pod-security-standards/) | 비루트 실행·권한 상승 금지·모든 리눅스 capability 제거·seccomp 프로필을 클러스터 수준 강제 |
| **Kubernetes NetworkPolicy 최소 권한 격리** | [바로가기](https://kubernetes.io/docs/concepts/services-networking/network-policies/) | 파드 레이블 기준으로 허용된 인그레스/이그레스 포트 외 모든 내부 트래픽 차단 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **DeploymentController 롤링 업데이트 (rolling.go)** | [소스 코드 보기](https://github.com/kubernetes/kubernetes/blob/v1.32.0/pkg/controller/deployment/rolling.go#L31-L61) | maxSurge/maxUnavailable 제약 하에 신규 ReplicaSet 스케일업과 구버전 축소를 무중단 조정 |
| **Kustomize Kustomizer.Run() 합성 엔진 (kustomizer.go)** | [소스 코드 보기](https://github.com/kubernetes-sigs/kustomize/blob/6e4452f7b136fb9a261afe60830867a875183a71/api/krusty/kustomizer.go#L55-L85) | 템플릿 구문 없이 선언적 오버레이·패치로 최종 Kubernetes YAML을 결정론적으로 합성 |

---

## Caddy (온프레미스 엣지 리버스 프록시) (`Caddy v2 (HTTP/1.1 · HTTP/2 · HTTP/3 QUIC)`)

- **분류 · 역할**: `엣지 리버스 프록시 · 자동 TLS` — HTTP/3 QUIC(Alt-Svc)·zstd/gzip 압축·보안 헤더 주입·/metrics 외부 차단·선택적 h2c gRPC 내부 라우팅
- **공식 문서 루트**: [https://caddyserver.com/docs/](https://caddyserver.com/docs/)
- **오픈소스 저장소 (고정 기준 `v2.11.9`)**: [https://github.com/caddyserver/caddy](https://github.com/caddyserver/caddy)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/edge/Caddyfile`](../../deploy/edge/Caddyfile) | protocols h1 h2 h3, zstd/gzip, HSTS/보안 헤더, /metrics 403 차단, /v1/* 프록시 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **Caddy reverse_proxy 및 HTTP/3 QUIC** | [바로가기](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) | 자동 HTTPS/TLS와 HTTP/1.1·2·3 프로토콜 다중화를 단일 선언 파일로 구성 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **Caddy reverseproxy Handler.ServeHTTP** | [소스 코드 보기](https://github.com/caddyserver/caddy/blob/v2.11.9/modules/caddyhttp/reverseproxy/reverseproxy.go#L507-L537) | 업스트림 선택·헤더 변환·스트리밍 양방향 프록시 및 오류 재시도를 처리 |

---

## Progressive Delivery & Canary/A-B Rollout (canary-rollout-lab) (`pinned SHA a5539614c402`)

- **분류 · 역할**: `점진적 배포 · S08 상태 공유 · 자동 롤백` — 0% 사전 검수(프로브 15건 + acceptance_check.py) → 1→5→25→50→100% 카나리 · 50:50 A/B 창 · 30분 감시 자동 롤백
- **공식 문서 루트**: [https://github.com/coralstay/canary-rollout-lab](https://github.com/coralstay/canary-rollout-lab)
- **오픈소스 저장소 (고정 기준 `a5539614c402d0f6f22ab72b8574348c93c4350f`)**: [https://github.com/coralstay/canary-rollout-lab](https://github.com/coralstay/canary-rollout-lab)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/rollout.json`](../../deploy/rollout.json) | 1,5,25,50 단계·불변 다이제스트 필수·15건 합성 프로브·acceptance_check 훅 정의 |
| [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml) | dev 0% 프리뷰 또는 prod 카나리 1단계 개방 + 실패 시 S11 자동 롤백 |
| [`.github/workflows/rollout-control.yml`](../../.github/workflows/rollout-control.yml) | 사람 승인 advance/promote 및 즉시 비상 rollback |
| [`.github/workflows/canary-watchdog.yml`](../../.github/workflows/canary-watchdog.yml) | 30분 주기 Cloud Monitoring 기준선 대비 카나리 퇴행 감시·자동 롤백 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **14대 점진적 배포 시나리오 단일 정본 (canary-rollout-lab)** | [바로가기](https://github.com/coralstay/canary-rollout-lab/blob/a5539614c402d0f6f22ab72b8574348c93c4350f/README.md) | S01 맹목 승격 차단·S08 공유 GCS 상태 폴백·S11 자동 롤백·S14 불변 다이제스트 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **카나리 롤아웃 엔진 (canary_rollout.py)** | [소스 코드 보기](https://github.com/coralstay/canary-rollout-lab/blob/a5539614c402d0f6f22ab72b8574348c93c4350f/engine/canary_rollout.py#L52-L82) | 매니페스트 검증·0% 합성 프로브·트래픽 분할·자동 롤백 상태 머신 |

---

## Workload Identity Federation · CycloneDX SBOM · SLSA v1.0 (`auth v3 · CycloneDX 1.6 · attest-build-provenance v4`)

- **분류 · 역할**: `CD 무키 인증 · 공급망 무결성 증명` — 무키 OIDC GCP 인증(main 브랜치 잠금), 릴리스 컨테이너 CycloneDX SBOM 생성, @sha256 SLSA v1.0 출처 증명
- **공식 문서 루트**: [https://slsa.dev/spec/v1.0/provenance](https://slsa.dev/spec/v1.0/provenance)
- **오픈소스 저장소 (고정 기준 `v4.2.2`)**: [https://github.com/actions/attest-build-provenance](https://github.com/actions/attest-build-provenance)

### 우리 저장소 사용 위치

| 파일 경로 | 적용 내용 |
| :--- | :--- |
| [`deploy/gcp/main.tf`](../../deploy/gcp/main.tf) | WIF 풀·OIDC 프로바이더 및 repository_owner/repository/refs/heads/main 조건 잠금 |
| [`.github/workflows/deploy.yml`](../../.github/workflows/deploy.yml) | 무키 OIDC 인증 + Trivy CycloneDX SBOM + actions/attest-build-provenance SLSA v1.0 |
| [`.github/workflows/security.yml`](../../.github/workflows/security.yml) | 보안 스캔마다 CycloneDX SBOM 생성·보관 |

### 공식 문서 세부 기술 절

| 세부 기술 · 개념 | 공식 문서 절 링크 | 동작 원리 및 적용 포인트 |
| :--- | :--- | :--- |
| **GCP Workload Identity Federation (배포 파이프라인)** | [바로가기](https://cloud.google.com/iam/docs/workload-identity-federation-with-deployment-pipelines) | 정적 서비스 계정 키 대신 GitHub OIDC JWT를 단기 GCP 액세스 토큰으로 교환 |
| **OWASP CycloneDX SBOM 명세** | [바로가기](https://cyclonedx.org/specification/overview/) | 컨테이너 내부 모든 Python/OS 패키지와 버전·라이선스를 표준 자재 명세서로 기록 |
| **SLSA v1.0 Build Provenance 명세** | [바로가기](https://slsa.dev/spec/v1.0/provenance) | 배포 이미지 다이제스트가 공식 워크플로와 소스 커밋에서 생성되었음을 암호화 서명 증명 |

### 오픈소스 구현 원리 · 예시 추적

| 추적 대상 | 고정 퍼머링크 (태그 / 커밋 해시) | 원리 및 코드 포인트 |
| :--- | :--- | :--- |
| **google-github-actions/auth OIDC 토큰 교환** | [소스 코드 보기](https://github.com/google-github-actions/auth/blob/7c6bc770dae815cd3e89ee6cdf493a5fab2cc093/src/main.ts#L62-L92) | GitHub OIDC ID 토큰을 GCP STS로 교환해 단기 자격 증명을 발급 |
| **CycloneDX 1.6 공식 JSON 스키마** | [소스 코드 보기](https://github.com/CycloneDX/specification/blob/1.7.2/schema/bom-1.6.schema.json#L2-L32) | 소프트웨어 구성 요소와 의존성 그래프를 기술하는 공식 스키마 |
| **actions/attest-build-provenance 액션 명세** | [소스 코드 보기](https://github.com/actions/attest-build-provenance/blob/v4.2.2/action.yml#L1-L36) | 컨테이너 @sha256 다이제스트에 Sigstore 서명 SLSA v1.0 증명서를 바인딩 |
