# ---
# title: Makefile
# description: 9계층 파이썬 테스트 피라미드·정적 보안·컨테이너 스택·부하 벤치마크 통합 명령 허브
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-19'
# ---
PYTHON ?= .venv/bin/python
PYTEST ?= .venv/bin/pytest
RUFF ?= ruff

.PHONY: help hooks lint security sbom test test-unit test-arch test-slice test-contract test-integration test-e2e test-nfr test-mutation test-coverage report report-check ops-report ops-report-check docsync-sync docsync-check tech-stack tech-stack-check tech-links-check deploy-status rollout-status rollout-advance rollout-rollback branch-protection-check contract-update proto-gen up down bench onprem-check gcp-validate k8s-validate verify-cost cost pricing sonar-up sonar-down frontend-test frontend-build

help: ## 사용 가능한 타깃 목록 출력
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-20s %s\n", $$1, $$2}'

hooks: ## git pre-commit 훅(.githooks) 활성화 — 커밋 직전 source-header --strict 강제
	git config core.hooksPath .githooks

lint: ## 정적 분석·보안 규칙(Ruff S 포함)·죽은 코드(vulture)·소스 헤더·GitHub Actions 린트
	$(RUFF) check contracts document-core platform gateway-fastapi worker-document tests deploy scripts
	source-header lint --strict .
	@if command -v vulture >/dev/null 2>&1; then vulture document-core/src contracts/src platform/src gateway-fastapi/src worker-document/src scripts --min-confidence 80 --exclude "*_pb2*" --ignore-names cls; fi
	@if command -v actionlint >/dev/null 2>&1 && [ -d .github/workflows ]; then actionlint; fi

security: ## 비밀 유출(gitleaks)·코드 위협(Ruff S)·인프라/컨테이너 취약점(trivy) 일괄 스캔
	$(RUFF) check --select S contracts document-core platform gateway-fastapi worker-document deploy scripts
	@if command -v gitleaks >/dev/null 2>&1; then gitleaks detect --source . --no-git --redact --config .gitleaks.toml; fi
	@if command -v trivy >/dev/null 2>&1; then trivy config --exit-code 1 --severity HIGH,CRITICAL --skip-dirs references --skip-dirs .venv --skip-dirs frontend/node_modules --skip-dirs deploy/gcp/.terraform --skip-dirs docs/reports .; fi

sbom: ## CycloneDX 1.6 소프트웨어 자재 명세서(SBOM) 생성 (NIST SSDF / SLSA 공급망 표준)
	trivy image --format cyclonedx --output sbom.cdx.json media-orchestrator:local

test: lint test-unit test-arch test-slice test-contract ## 빠른 개발자 기본 게이트(린트 + L1~L4: 컨테이너 불필요)

test-unit: ## L1 순수 도메인·코어 단위 및 Hypothesis 속성 테스트
	$(PYTEST) -m unit

test-arch: ## L2 파이썬판 ArchUnit 아키텍처 피트니스(계층 방향·순환 의존·마커 감사)
	$(PYTEST) -m arch

test-slice: ## L3 FastAPI TestClient · MockTransport 슬라이스 테스트
	$(PYTEST) -m slice

test-contract: ## L4 OpenAPI 스펙 · 오류 코드 · 포터블 마크다운(.pmd.md) 계약 테스트
	$(PYTEST) -m contract

contract-update: ## 커밋된 OpenAPI 계약 파일(contracts/openapi/document-v1.openapi.json) 재생성
	$(PYTHON) -m gateway_fastapi.export_openapi contracts/openapi/document-v1.openapi.json

proto-gen: ## Protocol Buffers v3(.proto) -> Python gRPC 스텁 재생성
	$(PYTHON) -m grpc_tools.protoc -I contracts/proto --python_out=contracts/src --grpc_python_out=contracts/src contracts/proto/coralstay/document/v1/document_engine.proto

test-integration: ## L5 실제 컨테이너(PostgreSQL·RabbitMQ·Redis·MinIO) 통합 테스트
	$(PYTEST) -m integration

test-e2e: ## L6 전체 스택 블랙박스 종단간 테스트 (docker-compose 기동 필요)
	$(PYTEST) -m e2e

test-nfr: security ## L7 비기능 테스트(보안 감사 + k6 부하 벤치마크)
	@if command -v k6 >/dev/null 2>&1; then k6 run benchmarks/k6/document_load_test.js; fi

test-mutation: ## L8 핵심 코어 3종 모듈 AST 변이 테스트(보안·포터블 마크다운·텍스트 정규화)
	$(PYTHON) ../dev-tools/engineering-baselines/mut-audit.py \
		document-core/src/document_core/ingestion/preflight.py \
		document-core/src/document_core/pipeline/portable_markdown.py \
		document-core/src/document_core/shared/text_normalization.py \
		--workers 4 \
		--python $(PYTHON) \
		--test-cmd "-m pytest -q document-core/tests/test_preflight_and_security.py document-core/tests/test_portable_markdown.py" \
		--min-score 75 --json

test-coverage: ## L9 줄·분기 커버리지 하한 검증 + SonarQube용 coverage.xml 생성
	$(PYTEST) -m "unit or arch or slice or contract" --cov=document_core --cov=media_contracts --cov=media_platform --cov=gateway_fastapi --cov=document_worker --cov-branch --cov-report=term-missing --cov-report=xml:coverage.xml --cov-fail-under=80

report: ## 각 검증 도구의 네이티브 원시 출력(docs/reports/raw/)과 기계 요약 리포트 자동 생성
	$(PYTHON) scripts/generate_verification_reports.py

report-check: ## 커밋된 원시 리포트 SHA-256과 VERIFICATION_REPORT.md 1:1 무결성 검증
	$(PYTHON) scripts/generate_verification_reports.py --check

ops-report: ## 라이브 가용성·TLS·서울 단가·공급망·활동 주간 운영 리포트 생성
	python3 scripts/generate_ops_report.py --preserve-missing

ops-report-check: ## 커밋된 주간 운영 리포트 원시 JSON SHA-256과 OPS_REPORT.md 1:1 무결성 검증
	python3 scripts/generate_ops_report.py --check

docsync-sync: ## docsync 단일 사실 원장·표준 VERIFICATION.md·README 슬롯·SVG 배지 동기화
	../bin/docsync sync .

docsync-check: ## docsync 오프라인 재파싱 무결성·슬롯·배지·산문 주장 린트 검증
	../bin/docsync check . --strict

tech-stack: ## 기술 스택·공식 문서·오픈소스 원리 퍼머링크 허브(docs/tech-stack/) 재생성
	python3 scripts/generate_tech_stack_docs.py

tech-stack-check: ## 기술 스택 정본(catalog.json) 오프라인 계약 및 마크다운 1:1 무결성 검증
	python3 scripts/generate_tech_stack_docs.py --check

tech-links-check: ## 기술 스택 외부 공식 문서 HTTP 200 및 오픈소스 퍼머링크 줄 범위 실측
	python3 scripts/generate_tech_stack_docs.py --check --verify-links

deploy-status: ## 실시간 Cloud Run·Cloud Storage 배포 상태 및 고아 과금 자원 0건 점검
	python3 scripts/check_deploy_status.py

rollout-status: ## Cloud Run 카나리·롤아웃 현재 트래픽 분할 및 다음 단계 조회 (canary-rollout-lab 연동)
	PYTHONPATH="../canary-rollout-lab" python3 ../canary-rollout-lab/engine/canary_rollout.py --manifest deploy/rollout.json status

rollout-advance: ## 사람 승인 후 카나리 다음 단계(1->5->25->50->100%) 1단계 전진
	PYTHONPATH="../canary-rollout-lab" python3 ../canary-rollout-lab/engine/canary_rollout.py --manifest deploy/rollout.json advance

rollout-rollback: ## 카나리 중단(stable=100) 또는 승격 후 10초 비상 수동 롤백(prev-stable=100)
	PYTHONPATH="../canary-rollout-lab" python3 ../canary-rollout-lab/engine/canary_rollout.py --manifest deploy/rollout.json rollback

branch-protection-check: ## GitHub main 브랜치 보호 정책(필수 검사 9종·enforce_admins·서명) 드리프트 점검
	python3 scripts/check_branch_protection.py

up: ## 로컬·온프레미스 전체 스택 기동(docker-compose)
	docker compose up -d --build

down: ## 로컬 전체 스택 중지 및 볼륨 정리
	docker compose down -v

bench: ## k6 대량 문서 업로드 부하 벤치마크 실행
	k6 run benchmarks/k6/document_load_test.js

onprem-check: ## 온프레미스·폐쇄망 사전 환경 점검 및 기동 후 검수 실행
	$(PYTHON) deploy/onprem/preflight_check.py

gcp-validate: ## Google Cloud Platform Terraform 포맷·유효성·오프라인 목 단위 테스트(terraform test)·tflint
	terraform -chdir=deploy/gcp fmt -check -recursive
	terraform -chdir=deploy/gcp init -backend=false -input=false
	terraform -chdir=deploy/gcp validate
	terraform -chdir=deploy/gcp test
	tflint --chdir=deploy/gcp

k8s-validate: ## 온프레미스 Kubernetes 매니페스트 스키마 검증(kubeconform)
	kubeconform -strict -summary -skip Kustomization deploy/k8s

verify-cost: ## 오프라인 Terraform 정적 비용 가드레일 및 단가·상한 단위 테스트 검증
	python3 deploy/gcp/check_cost_guardrails.py
	$(PYTEST) -v tests/unit/test_cost_guardrails.py tests/unit/test_cost_guard.py tests/unit/test_live_pricing.py

cost: verify-cost ## 오프라인 비용 가드레일 + Infracost 월간 GCP 비용 추정 및 $10 상한 가드 실행 (v0.10 · v2 자동 호환)
	@REPORT="$$(mktemp -t media-orchestrator-infracost.XXXXXX.json)"; \
	trap 'rm -f "$$REPORT"' EXIT; \
	if infracost scan --help >/dev/null 2>&1; then \
		infracost scan && infracost inspect --json > "$$REPORT"; \
	else \
		infracost breakdown --config-file=infracost.yml --format=json --out-file="$$REPORT"; \
	fi && \
	python3 scripts/cost_guard.py "$$REPORT" --max-monthly-usd 10.0

pricing: ## Google Cloud Billing Catalog 서울 리전 실시간 단가 조회 및 문서당 단위 원가 시뮬레이션
	python3 scripts/live_pricing.py --region asia-northeast3 --include-infracost

sonar-up: ## 로컬 SonarQube Community 서버 기동 (http://127.0.0.1:9002)
	docker compose -f deploy/sonar/compose.yaml up -d

sonar-down: ## 로컬 SonarQube Community 서버 중지 및 정리
	docker compose -f deploy/sonar/compose.yaml down -v

frontend-test: ## 프론트엔드(Vite+React+TypeScript) Vitest 단위·슬라이스 테스트 실행
	cd frontend && npm run test

frontend-build: ## 프론트엔드 정적 번들(frontend/dist) 타입 검사 및 빌드
	cd frontend && npm run build
