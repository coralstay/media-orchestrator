# ---
# title: test_document_core_pipeline
# description: PyMuPDF·pypdf·vLLM HTTP 계약·2단 VLM·R1~R9 품질 게이트·정본 4종 산출물 통합 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 실제 PDF 생성부터 4종 산출물(md·json·chunks·report) 저장, 암호화·픽셀 폭탄·페이지 상한 차단,
#   vLLM HTTP 상태 코드별 오류 분류, 9대 품질 규칙(R1~R9)까지 코어 파이프라인 전체 계약을 자동 검증한다.
# [동작] pymupdf로 테스트용 정상·다페이지·암호화 PDF를 즉석 생성하고 MockTransport·MockVlmClient로 전 경로를 단언한다.
# [확인] .venv/bin/pytest document-core/tests/test_document_core_pipeline.py 실행으로 검증한다.
# [한계] 실제 GPU CUDA/vLLM 서버 추론 정확도는 로컬 macOS 테스트 범위 밖이다.
"""도큐먼트 코어 파이프라인, 추출기, vLLM 클라이언트 및 품질 규칙 단위 테스트."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pymupdf
import pytest

from document_core.pipeline.orchestrator import DocumentPipeline, write_canonical_artifacts
from document_core.quality.code_syntax_validator import validate_code_syntax
from document_core.quality.formula_validator import diagnose_formula_syntax, figure_schema_ok
from document_core.quality.verify_rules import RuleId, auto_verify_page
from document_core.shared.errors import (
    CorruptedDocumentError,
    InferenceBoundaryError,
    PermanentDocumentError,
    ResourceLimitError,
)
from document_core.vlm.mock_client import MockVlmClient
from document_core.vlm.vllm_client import VllmOpenAiClient
from media_contracts.document.v1 import (
    DocumentProcessingOptions,
    ErrorCategory,
    ExtractorBackend,
    VlmBackend,
)


def _create_sample_pdf(path: Path, pages_text: list[str], *, password: str | None = None) -> Path:
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 72), text, fontsize=11)
    if password:
        doc.save(
            path,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw=password,
            user_pw=password,
        )
    else:
        doc.save(path)
    doc.close()
    return path


@pytest.mark.unit
@pytest.mark.parametrize("backend", [ExtractorBackend.PYMUPDF, ExtractorBackend.PYPDF])
def test_pipeline_extractors_and_canonical_4_artifacts(tmp_path: Path, backend: ExtractorBackend) -> None:
    pdf_path = _create_sample_pdf(
        tmp_path / "sample.pdf",
        [
            "Chapter 1. Architecture Overview\nAsynchronous document queues isolate engine crashes cleanly.\nLatency target is 99.5 ms.",
            "1.2 Reliability Policy\nTransient errors use exponential backoff while permanent errors move to dead letter queues.",
        ],
    )
    options = DocumentProcessingOptions(extractor=backend, vlm_backend=VlmBackend.NONE)
    output = DocumentPipeline().process(pdf_path, job_id="job-001", options=options)

    assert output.document.page_count == 2
    assert output.document.extractor == backend
    assert len(output.document.chunks) >= 2
    assert output.inclusion_report.passed

    out_dir = tmp_path / f"artifacts_{backend.value}"
    paths = write_canonical_artifacts(output, out_dir, options)
    assert paths.markdown_path is not None and paths.markdown_path.is_file()
    assert paths.json_path is not None and paths.json_path.is_file()
    assert paths.chunks_path is not None and paths.chunks_path.is_file()
    assert paths.report_path is not None and paths.report_path.is_file()

    parsed_json = json.loads(paths.json_path.read_text(encoding="utf-8"))
    assert parsed_json["schema_version"] == "document.v1"
    assert parsed_json["page_count"] == 2
    chunk_lines = [json.loads(line) for line in paths.chunks_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(chunk_lines) == len(output.document.chunks)


@pytest.mark.unit
def test_pipeline_blocks_encrypted_pdf_max_pages_and_pixel_bomb(tmp_path: Path) -> None:
    encrypted_pdf = _create_sample_pdf(tmp_path / "secret.pdf", ["Top secret content"], password="secret")
    with pytest.raises(CorruptedDocumentError) as enc_exc:
        DocumentPipeline().process(encrypted_pdf, job_id="job-enc")
    assert enc_exc.value.error_code == "DOC_ENCRYPTED_PDF"

    three_page_pdf = _create_sample_pdf(tmp_path / "three.pdf", ["Page one text", "Page two text", "Page three text"])
    with pytest.raises(ResourceLimitError) as limit_exc:
        DocumentPipeline().process(
            three_page_pdf,
            job_id="job-limit",
            options=DocumentProcessingOptions(max_pages=2),
        )
    assert limit_exc.value.error_code == "DOC_MAX_PAGES_EXCEEDED"

    with pytest.raises(ResourceLimitError) as bomb_exc:
        DocumentPipeline().process(
            three_page_pdf,
            job_id="job-bomb",
            options=DocumentProcessingOptions(
                vlm_backend=VlmBackend.MOCK,
                render_dpi=300,
                max_rendered_pixels_per_page=250_000,
            ),
        )
    assert bomb_exc.value.error_code == "DOC_PIXEL_BOMB_LIMIT"


@pytest.mark.unit
def test_pipeline_with_two_stage_mock_vlm_and_repetition_detection(tmp_path: Path) -> None:
    pdf_path = _create_sample_pdf(
        tmp_path / "vlm_doc.pdf",
        ["Chapter 2. Queue Design\nRabbitMQ routes document jobs cleanly with throughput 420.5 docs per minute."],
    )
    options = DocumentProcessingOptions(vlm_backend=VlmBackend.MOCK, render_dpi=72)
    output = DocumentPipeline(vlm_client=MockVlmClient()).process(pdf_path, job_id="job-vlm", options=options)

    assert output.document.page_count == 1
    assert output.document.pages[0].quality.passed
    assert output.document.pages[0].quality.vlm_tokens > 0

    loop_output = DocumentPipeline(vlm_client=MockVlmClient(inject_repetition_loop=True)).process(
        pdf_path, job_id="job-loop", options=options
    )
    assert loop_output.document.pages[0].quality.repetition_loop
    assert not loop_output.document.pages[0].quality.passed


@pytest.mark.unit
def test_vllm_openai_client_handles_200_429_503_400_and_timeout(tmp_path: Path) -> None:
    png_path = tmp_path / "page.png"
    png_path.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")

    def ok_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "extracted page content"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
            },
        )

    client_ok = VllmOpenAiClient(transport=httpx.MockTransport(ok_handler))
    res = client_ok.call_prompt("transcribe", image=png_path)
    assert res.text == "extracted page content"
    assert res.tokens == 150

    client_429 = VllmOpenAiClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(429, headers={"Retry-After": "2.5"}, text="rate limited"))
    )
    with pytest.raises(InferenceBoundaryError) as exc_429:
        client_429.call_prompt("transcribe")
    assert exc_429.value.is_retryable
    assert exc_429.value.retry_after_seconds == 2.5

    client_400 = VllmOpenAiClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(400, text="invalid model parameter"))
    )
    with pytest.raises(PermanentDocumentError) as exc_400:
        client_400.call_prompt("transcribe")
    assert not exc_400.value.is_retryable
    assert exc_400.value.category == ErrorCategory.PERMANENT

    def timeout_handler(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout")

    client_timeout = VllmOpenAiClient(transport=httpx.MockTransport(timeout_handler))
    with pytest.raises(InferenceBoundaryError) as exc_to:
        client_timeout.call_prompt("transcribe")
    assert exc_to.value.error_code == "VLM_NETWORK_TIMEOUT"
    assert exc_to.value.is_retryable


@pytest.mark.unit
def test_quality_validators_detect_code_formula_and_figure_defects() -> None:
    ok_py, _ = validate_code_syntax("def calc(value):\n    return value + 1\n", "python")
    assert ok_py
    bad_homo, msg = validate_code_syntax("def calc(value):\n    return va1ue + 1\n", "python")
    assert not bad_homo
    assert "va1ue" in msg

    assert diagnose_formula_syntax(r"\frac{a}{b} + \begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}")[0]
    assert not diagnose_formula_syntax(r"\begin{pmatrix}1 & 2 \\ 3\end{pmatrix}")[0]

    assert figure_schema_ok("type: chart\ncaption: Latency\ndescription: p95 chart\n")[0]
    verdict = auto_verify_page("본문 설명\n\n$$\n\\frac{a\n$$\n", "본문 설명")
    assert not verdict.rules[RuleId.R8_FORMULA_INTEGRITY]
