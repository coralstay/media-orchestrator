# ---
# title: Makefile
# description: 9계층 파이썬 테스트 피라미드·정적 보안·컨테이너 스택·부하 벤치마크 통합 명령 허브
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
PYTHON ?= .venv/bin/python
PYTEST ?= .venv/bin/pytest
RUFF ?= ruff

.PHONY: help lint security sbom test test-unit test-arch test-slice test-contract test-integration test-e2e test-nfr test-mutation test-coverage contract-update proto-gen up down bench onprem-check gcp-validate

help: ## 사용 가능한 타깃 목록 출력
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-20s %s\n", $$1, $$2}'

lint: ## 정적 분석·보안 규칙(Ruff S 포함)·소스 헤더·GitHub Actions 린트
	$(RUFF) check contracts document-core platform gateway-fastapi worker-document tests deploy
	source-header lint --strict .
	@if command -v actionlint >/dev/null 2>&1 && [ -d .github/workflows ]; then actionlint; fi

security: ## 비밀 유출(gitleaks)·코드 위협(Ruff S)·인프라/컨테이너 취약점(checkov·trivy) 일괄 스캔
	$(RUFF) check --select S contracts document-core platform gateway-fastapi worker-document deploy
	@if command -v gitleaks >/dev/null 2>&1; then gitleaks detect --source . --no-git --redact --config .gitleaks.toml; fi
	@if command -v trivy >/dev/null 2>&1; then trivy config --exit-code 0 --severity HIGH,CRITICAL --skip-dirs references --skip-dirs .venv --skip-dirs deploy/gcp/.terraform .; fi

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

test-mutation: ## L8 핵심 코어 AST 변이 테스트(단언 강도 검증)
	$(PYTHON) ../dev-tools/engineering-baselines/mut-audit.py document-core/src/document_core/ingestion/preflight.py --python $(PYTHON) --test-cmd "-m pytest -q document-core/tests/test_preflight_and_security.py" --min-score 75 --json

test-coverage: ## L9 줄·분기 커버리지 하한 검증 + SonarQube용 coverage.xml 생성
	$(PYTEST) -m "unit or arch or slice or contract" --cov=document_core --cov=media_contracts --cov=gateway_fastapi --cov=document_worker --cov-branch --cov-report=term-missing --cov-report=xml:coverage.xml --cov-fail-under=80

up: ## 로컬·온프레미스 전체 스택 기동(docker-compose)
	docker compose up -d --build

down: ## 로컬 전체 스택 중지 및 볼륨 정리
	docker compose down -v

bench: ## k6 대량 문서 업로드 부하 벤치마크 실행
	k6 run benchmarks/k6/document_load_test.js

onprem-check: ## 온프레미스·폐쇄망 사전 환경 점검 및 기동 후 검수 실행
	$(PYTHON) deploy/onprem/preflight_check.py

gcp-validate: ## Google Cloud Platform Terraform 포맷·유효성 검사
	terraform -chdir=deploy/gcp fmt -check -recursive
	terraform -chdir=deploy/gcp init -backend=false -input=false
	terraform -chdir=deploy/gcp validate
