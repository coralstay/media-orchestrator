# ---
# title: test_openapi_and_pmd_contract
# description: OpenAPI 스펙 신선도·필수 엔드포인트·포터블 마크다운(.pmd.md) 계약 L4 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] Java 프로젝트의 OpenApiContractTest처럼 커밋된 OpenAPI 계약 파일과 런타임 FastAPI 스펙의
#   불일치를 차단하고, 포터블 마크다운 출력 규약이 외부 소비자 기대와 어긋나지 않게 고정한다.
# [동작] build_openapi_dict()와 contracts/openapi/document-v1.openapi.json을 대조하고 필수 경로 및 PMD 계약을 검증한다.
# [확인] make test-contract (.venv/bin/pytest -m contract) 실행으로 검증한다.
# [한계] OpenAPI 스펙 변경 후에는 make contract-update로 계약 파일을 함께 갱신해야 한다.
"""OpenAPI 3.1 계약 및 포터블 마크다운(.pmd.md) L4 계약 테스트."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from document_core.pipeline.portable_markdown import PMD_SCHEMA_VERSION, validate_portable_markdown
from gateway_fastapi.export_openapi import build_openapi_dict

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_FILE = REPO_ROOT / "contracts/openapi/document-v1.openapi.json"


@pytest.mark.contract
def test_openapi_contract_matches_committed_spec() -> None:
    assert CONTRACT_FILE.is_file(), "contracts/openapi/document-v1.openapi.json이 없습니다. make contract-update를 실행하세요."
    committed = json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))
    live = build_openapi_dict()
    assert live == committed, "OpenAPI 스펙이 커밋된 계약과 다릅니다. `make contract-update`를 실행해 계약을 갱신하세요."

    paths = live.get("paths", {})
    assert isinstance(paths, dict)
    for required_path in (
        "/v1",
        "/v1/capabilities",
        "/v1/preview/diagnostics",
        "/v1/documents/jobs",
        "/v1/documents/jobs/{job_id}",
        "/v1/documents/jobs/{job_id}/artifacts/{output_format}",
        "/v1/documents/jobs/{job_id}/repro-bundle",
        "/v1/documents/jobs/{job_id}/redrive",
        "/healthz",
        "/readyz",
        "/metrics",
    ):
        assert required_path in paths, f"필수 OpenAPI 경로 누락: {required_path}"


@pytest.mark.contract
def test_proto3_contract_follows_google_aip_and_style_guide() -> None:
    proto_path = REPO_ROOT / "contracts/proto/coralstay/document/v1/document_engine.proto"
    content = proto_path.read_text(encoding="utf-8")
    assert 'syntax = "proto3";' in content
    assert "package coralstay.document.v1;" in content
    assert "service DocumentEngineService" in content
    assert "EXTRACTOR_BACKEND_UNSPECIFIED = 0;" in content
    assert "VLM_BACKEND_UNSPECIFIED = 0;" in content
    assert "OUTPUT_FORMAT_UNSPECIFIED = 0;" in content


@pytest.mark.contract
def test_rabbitmq_dlx_queue_topology_contract_matches_between_gateway_and_worker() -> None:
    """게이트웨이 발행 큐와 워커 소비 큐의 DLX 인자가 정확히 일치해 AMQP 406 PRECONDITION_FAILED를 방지한다."""
    from document_worker.celery_app import DOCUMENT_QUEUES
    from gateway_fastapi.task_dispatcher import GATEWAY_DOCUMENT_QUEUES

    gw_map = {q.name: (q.exchange.name, q.routing_key, q.queue_arguments) for q in GATEWAY_DOCUMENT_QUEUES}
    wk_map = {q.name: (q.exchange.name, q.routing_key, q.queue_arguments) for q in DOCUMENT_QUEUES}
    assert gw_map == wk_map


@pytest.mark.contract
def test_portable_markdown_contract_fixture_validates_cleanly() -> None:
    sample_pmd = (
        "---\n"
        f'pmd_version: "{PMD_SCHEMA_VERSION}"\n'
        'job_id: "doc_contract_01"\n'
        'source_filename: "spec.pdf"\n'
        f'source_sha256: "{"0" * 64}"\n'
        'engine_version: "0.1.0"\n'
        "page_count: 2\n"
        "pages_passed: 2\n"
        'generated_at_utc: "2026-12-14T00:00:00+00:00"\n'
        "---\n\n"
        "<!-- page:1 -->\n# 1장 개요\n\n본문입니다.\n\n---\n\n"
        "<!-- page:2 -->\n## 1.1 세부 규격\n\n```python\nprint('ok')\n```\n"
    )
    report = validate_portable_markdown(sample_pmd)
    assert report.valid, f"포터블 마크다운 계약 위반: {report.violations}"
    assert report.page_anchors == (1, 2)
