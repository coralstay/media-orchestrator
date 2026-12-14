# ---
# title: pipeline_orchestrator
# description: 0단계 사전검문부터 3단계 구조화·정본 4종 산출물(md·json·chunks·report) 생성까지 조율하는 순수 코어 오케스트레이터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 백엔드 워커와 오프라인 실패 재현 CLI(doc-repro)가 동일한 코어 파이프라인을 한 줄로 호출할 수 있어야
#   운영 환경과 코어 팀 로컬 재현 결과 사이의 드리프트가 사라진다.
#   참고: 『만들면서 배우는 클린아키텍처』 Ch.4(유스케이스 경계), 『관찰 가능성 엔지니어링』(단계별 텔레메트리).
# [동작] 입력: PDF 경로·job_id·DocumentProcessingOptions·선택적 VlmClient → 처리: Stage 0(Preflight) →
#   Stage 1(Extractor) → Stage 1-B/2(선택적 VLM) + Quality Gate(R1~R9) → Stage 3(Structuring & Inclusion Audit) →
#   출력: PipelineOutput(CanonicalDocument + ContentInclusionReport + 4종 산출물 원자적 저장).
# [확인] document-core/tests/test_document_core_pipeline.py에서 VLM 미사용·Mock VLM·예외 차단 전 경로를 검증한다.
# [한계] 프로세스 격리와 작업 큐 재시도 제어는 상위 worker-document 계층이 이 오케스트레이터를 감싸 수행한다.
"""순수 도큐먼트 코어 통합 파이프라인 오케스트레이터 및 정본 4종 산출물 기록기."""
from __future__ import annotations

import json
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from document_core import ENGINE_VERSION
from document_core.extractors import ExtractedPage, PageExtractorPort, build_extractor
from document_core.ingestion.preflight import run_pdf_preflight
from document_core.pipeline.portable_markdown import (
    render_portable_markdown,
    validate_portable_markdown,
)
from document_core.quality.reading_order_metrics import has_repetition_loop
from document_core.quality.verify_rules import PageVerifyOptions, auto_verify_page
from document_core.shared.atomic_io import atomic_write_text
from document_core.shared.errors import PermanentDocumentError
from document_core.structuring import (
    ContentInclusionReport,
    parse_pages_into_units,
    verify_content_inclusion,
)
from document_core.vlm import GeminiVlmClient, MockVlmClient, VllmCircuitBreaker, VllmOpenAiClient, VlmClient
from document_core.vlm.two_stage_pipeline import TwoStagePageOptions, run_two_stage_page
from media_contracts.document.v1.schemas import (
    CanonicalDocument,
    CanonicalPage,
    DocumentChunk,
    DocumentProcessingOptions,
    ExtractorBackend,
    OutputFormat,
    PageQualitySummary,
    StageTelemetry,
    VlmBackend,
)

__all__ = [
    "ArtifactPaths",
    "DocumentPipeline",
    "PipelineOutput",
    "write_canonical_artifacts",
]


@dataclass(frozen=True, slots=True)
class ArtifactPaths:
    """디스크에 원자적으로 기록된 산출물 파일 경로 묶음."""

    markdown_path: Path | None = None
    json_path: Path | None = None
    chunks_path: Path | None = None
    report_path: Path | None = None


@dataclass(frozen=True, slots=True)
class PipelineOutput:
    """단일 문서 파이프라인 실행의 정본 결과와 포함관계 감사 보고서."""

    document: CanonicalDocument
    inclusion_report: ContentInclusionReport
    report_payload: dict[str, Any]


def _current_rss_mb() -> float:
    rss_bytes = psutil.Process().memory_info().rss
    return round(rss_bytes / (1024 * 1024), 2)


def _record_stage(
    stages: list[StageTelemetry],
    stage: str,
    started: float,
    *,
    ok: bool,
    detail: str,
) -> None:
    """단일 파이프라인 단계의 소요 시간(ms)과 RSS 메모리(MB)를 기록한다."""
    stages.append(
        StageTelemetry(
            stage=stage,
            duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
            peak_rss_mb=_current_rss_mb(),
            ok=ok,
            detail=detail,
        )
    )


_SHARED_VLLM_CIRCUIT_BREAKER = VllmCircuitBreaker()
_DEFAULT_VLLM_MODEL = "Qwen/Qwen2.5-VL-7B-Instruct"
_DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"


def _resolve_vlm_client(
    options: DocumentProcessingOptions,
    *,
    vlm_client: VlmClient | None,
    vllm_base_url: str,
    vllm_api_key: str | None,
) -> VlmClient | None:
    if vlm_client is not None:
        return vlm_client
    if options.vlm_backend == VlmBackend.NONE:
        return None
    if options.vlm_backend == VlmBackend.VLLM:
        return VllmOpenAiClient(
            base_url=vllm_base_url,
            model=options.vlm_model,
            api_key=vllm_api_key,
            timeout_seconds=options.vlm_timeout_seconds,
            circuit_breaker=_SHARED_VLLM_CIRCUIT_BREAKER,
        )
    if options.vlm_backend == VlmBackend.GEMINI:
        gemini_model = _DEFAULT_GEMINI_MODEL if options.vlm_model == _DEFAULT_VLLM_MODEL else options.vlm_model
        return GeminiVlmClient(model=gemini_model)
    return MockVlmClient()


def _transcribe_page_with_vlm(
    page: ExtractedPage,
    *,
    source_name: str,
    options: DocumentProcessingOptions,
    vlm_client: VlmClient,
    started: float,
) -> tuple[str, PageQualitySummary]:
    """VLM 2단계 전사 파이프라인을 실행하고 마크다운과 품질 요약을 반환한다."""
    two_stage = run_two_stage_page(
        vlm_client,
        page.image_path,
        page.text,
        options=TwoStagePageOptions(
            document_name=source_name,
            page=page.page_number,
            stage1_thinking_budget=options.vlm_thinking_budget,
            stage2_thinking_budget=options.vlm_thinking_budget,
        ),
    )
    verdict = two_stage.stage2_verdict
    failed_set = {rule for rule, passed in verdict.rules.items() if not passed}
    if not two_stage.stage1_verdict.page_passed:
        failed_set.update(f"stage1:{rule}" for rule, passed in two_stage.stage1_verdict.rules.items() if not passed)
    failed_rules = tuple(sorted(failed_set))
    quality = PageQualitySummary(
        page_number=page.page_number,
        passed=two_stage.page_passed,
        failed_rules=failed_rules,
        repetition_loop=has_repetition_loop(two_stage.markdown),
        reading_order_nid=float(verdict.metrics.get("reading_order", 1.0)),
        lexical_recall=two_stage.lexical_diff.token_recall,
        numeric_recall=two_stage.lexical_diff.numeric_recall,
        escalated=two_stage.escalated_to_stage1,
        vlm_tokens=two_stage.total_tokens,
        latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )
    return two_stage.markdown, quality


def _verify_extracted_page(
    page: ExtractedPage,
    *,
    options: DocumentProcessingOptions,
    started: float,
) -> tuple[str, PageQualitySummary]:
    """VLM 없이 1단계 추출 텍스트에 R1~R9 품질 게이트를 적용한다."""
    markdown = page.text
    failed_rules: tuple[str, ...] = ()
    passed = True
    reading_nid = 1.0
    if options.enable_quality_gate and markdown.strip():
        verdict = auto_verify_page(markdown, page.text, options=PageVerifyOptions(engine=options.extractor.value))
        failed_rules = tuple(sorted(rule for rule, ok in verdict.rules.items() if not ok))
        passed = verdict.page_passed
        reading_nid = float(verdict.metrics.get("reading_order", 1.0))

    quality = PageQualitySummary(
        page_number=page.page_number,
        passed=passed,
        failed_rules=failed_rules,
        repetition_loop=has_repetition_loop(markdown),
        reading_order_nid=reading_nid,
        latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
    )
    return markdown, quality


def _process_single_page(
    page: ExtractedPage,
    *,
    source_name: str,
    options: DocumentProcessingOptions,
    vlm_client: VlmClient | None,
) -> CanonicalPage:  # ---- 1
    """단일 추출 페이지를 VLM 전사 또는 텍스트 품질 게이트 경로로 정규화한다."""
    started = time.perf_counter()
    if vlm_client is not None and options.vlm_backend != VlmBackend.NONE:
        markdown, quality = _transcribe_page_with_vlm(
            page,
            source_name=source_name,
            options=options,
            vlm_client=vlm_client,
            started=started,
        )
    else:
        markdown, quality = _verify_extracted_page(page, options=options, started=started)

    return CanonicalPage(
        page_number=page.page_number,
        width_pt=page.width_pt,
        height_pt=page.height_pt,
        raw_text=page.text,
        markdown=markdown,
        has_images=page.has_images,
        quality=quality,
    )


def _assemble_document_markdown(pages: list[CanonicalPage]) -> str:
    sections = [f"<!-- page:{page.page_number} -->\n{page.markdown}".strip() for page in pages]
    return "\n\n---\n\n".join(sections) + ("\n" if sections else "")


def _structure_pages_into_chunks(
    job_id: str,
    source_sha256: str,
    canonical_pages: list[CanonicalPage],
) -> tuple[tuple[DocumentChunk, ...], ContentInclusionReport]:
    """정규화 페이지 목록을 의미 단위 청크로 분할하고 원문 포함관계 감사를 수행한다."""
    page_pairs = [(page.page_number, page.markdown) for page in canonical_pages]
    units = parse_pages_into_units(page_pairs)
    inclusion = verify_content_inclusion(page_pairs, units)
    chunks = tuple(
        DocumentChunk(
            chunk_id=f"{job_id}_c{unit.chapter_num:02d}_u{idx:04d}",
            job_id=job_id,
            source_sha256=source_sha256,
            chapter_num=unit.chapter_num,
            section_dir=unit.section_dir,
            section_title=unit.section_title,
            page=unit.page,
            line=unit.line,
            title=unit.title,
            text="\n".join(unit.prose_lines).strip(),
            tables=tuple(unit.tables),
            formulas=tuple(unit.formulas),
            figures=tuple(unit.figures),
            code_blocks=tuple(unit.code_blocks),
        )
        for idx, unit in enumerate(units, start=1)
    )
    return chunks, inclusion


def _build_report_payload(
    document: CanonicalDocument,
    inclusion: ContentInclusionReport,
) -> dict[str, Any]:
    """정본 문서와 포함관계 감사 결과를 운영·검수용 `report.v1` JSON 사전으로 조립한다."""
    return {
        "schema_version": "report.v1",
        "job_id": document.job_id,
        "engine_version": document.engine_version,
        "source_filename": document.source_filename,
        "source_sha256": document.source_sha256,
        "page_count": document.page_count,
        "pages_passed": sum(p.quality.passed for p in document.pages),
        "total_vlm_tokens": sum(p.quality.vlm_tokens for p in document.pages),
        "dangerous_tags_detected": list(document.dangerous_tags_detected),
        "inclusion_audit": {
            "passed": inclusion.passed,
            "token_recall": inclusion.token_recall,
            "code_block_recall": inclusion.code_block_recall,
            "table_recall": inclusion.table_recall,
            "formula_recall": inclusion.formula_recall,
            "figure_recall": inclusion.figure_recall,
            "missing_tokens": list(inclusion.missing_tokens),
        },
        "stages": [stage.model_dump() for stage in document.stages],
        "pages": [page.quality.model_dump() for page in document.pages],
    }


def write_canonical_artifacts(output: PipelineOutput, output_dir: Path, options: DocumentProcessingOptions) -> ArtifactPaths:  # ---- 2
    """선택된 output_formats 규격에 맞춰 정본 4종 산출물을 원자적으로 디스크에 기록한다."""
    output_dir.mkdir(parents=True, exist_ok=True)
    wanted = set(options.output_formats)

    md_path: Path | None = None
    json_path: Path | None = None
    chunks_path: Path | None = None
    report_path: Path | None = None

    if OutputFormat.PORTABLE_MARKDOWN in wanted:
        pmd_text = render_portable_markdown(output.document)
        pmd_report = validate_portable_markdown(pmd_text)
        if not pmd_report.valid:
            raise PermanentDocumentError(
                f"포터블 마크다운 불변식 위반: {'; '.join(pmd_report.violations)}",
                error_code="DOC_PMD_INVARIANT_VIOLATION",
                stage="render",
            )
        md_path = atomic_write_text(output_dir / "document.pmd.md", pmd_text)
    if OutputFormat.JSON in wanted:
        json_path = atomic_write_text(
            output_dir / "document.json",
            output.document.model_dump_json(indent=2),
        )
    if OutputFormat.CHUNKS in wanted:
        lines = [chunk.model_dump_json() for chunk in output.document.chunks]
        chunks_path = atomic_write_text(output_dir / "chunks.jsonl", "\n".join(lines) + ("\n" if lines else ""))
    if OutputFormat.REPORT in wanted:
        report_path = atomic_write_text(
            output_dir / "report.json",
            json.dumps(output.report_payload, ensure_ascii=False, indent=2),
        )
    return ArtifactPaths(
        markdown_path=md_path,
        json_path=json_path,
        chunks_path=chunks_path,
        report_path=report_path,
    )


class DocumentPipeline:  # ---- 3
    """Stage 0 -> Stage 1 -> Stage 1-B/2 -> Stage 3 순수 코어 문서 처리 파이프라인."""

    def __init__(
        self,
        *,
        extractor: PageExtractorPort | None = None,
        vlm_client: VlmClient | None = None,
        vllm_base_url: str = "http://localhost:8000",
        vllm_api_key: str | None = None,
    ) -> None:
        self._extractor = extractor
        self._vlm_client = vlm_client
        self._vllm_base_url = vllm_base_url
        self._vllm_api_key = vllm_api_key

    def _extract_and_normalize_pages(
        self,
        pdf_path: Path,
        *,
        job_id: str,
        display_name: str,
        options: DocumentProcessingOptions,
        stages: list[StageTelemetry],
    ) -> list[CanonicalPage]:
        """Stage 1(텍스트/이미지 추출)과 Stage 2(VLM 전사·R1~R9 품질 검증)를 실행한다."""
        if (
            self._extractor is None
            and options.extractor == ExtractorBackend.PYPDF
            and options.vlm_backend in {VlmBackend.VLLM, VlmBackend.GEMINI}
        ):
            raise PermanentDocumentError(
                "pypdf 추출기는 페이지 이미지 렌더링을 지원하지 않아 VLM 백엔드와 함께 사용할 수 없습니다. pymupdf를 선택하세요.",
                error_code="DOC_PYPDF_VLM_UNSUPPORTED",
                stage="extract",
            )
        extractor = self._extractor or build_extractor(options.extractor)
        active_vlm = _resolve_vlm_client(
            options,
            vlm_client=self._vlm_client,
            vllm_base_url=self._vllm_base_url,
            vllm_api_key=self._vllm_api_key,
        )
        with tempfile.TemporaryDirectory(prefix=f"doc_core_{job_id}_") as tmp_dir:
            render_dir = Path(tmp_dir) / "pages" if active_vlm is not None else None
            extract_started = time.perf_counter()
            extracted = extractor.extract(pdf_path, options, render_dir=render_dir)
            _record_stage(
                stages,
                "extract",
                extract_started,
                ok=True,
                detail=f"extractor={extracted.extractor_name},pages={len(extracted.pages)}/{extracted.total_pages}",
            )

            page_started = time.perf_counter()
            canonical_pages = [
                _process_single_page(page, source_name=display_name, options=options, vlm_client=active_vlm)
                for page in extracted.pages
            ]
            _record_stage(
                stages,
                "vlm_and_quality" if active_vlm is not None else "quality_gate",
                page_started,
                ok=all(page.quality.passed for page in canonical_pages),
                detail=f"passed={sum(page.quality.passed for page in canonical_pages)}/{len(canonical_pages)}",
            )
            return canonical_pages

    def process(
        self,
        pdf_path: Path,
        *,
        job_id: str,
        options: DocumentProcessingOptions | None = None,
        source_filename: str | None = None,
    ) -> PipelineOutput:
        """단일 PDF를 4단계(사전검문 → 추출 → 전사·품질 → 구조화·보고서)로 처리한다."""
        opts = options or DocumentProcessingOptions()
        display_name = source_filename or pdf_path.name
        stages: list[StageTelemetry] = []

        # Stage 0: 보안·무결성 사전검문
        preflight_started = time.perf_counter()
        preflight = run_pdf_preflight(pdf_path, opts)
        _record_stage(stages, "preflight", preflight_started, ok=True, detail=f"bytes={preflight.file_size_bytes}")

        # Stage 1~2: 페이지 추출 + VLM 전사/품질 게이트
        canonical_pages = self._extract_and_normalize_pages(
            pdf_path,
            job_id=job_id,
            display_name=display_name,
            options=opts,
            stages=stages,
        )

        # Stage 3: 의미 청크 구조화 및 포함관계 감사
        struct_started = time.perf_counter()
        chunks, inclusion = _structure_pages_into_chunks(job_id, preflight.sha256, canonical_pages)
        _record_stage(
            stages,
            "structuring",
            struct_started,
            ok=inclusion.passed,
            detail=f"chunks={len(chunks)},token_recall={inclusion.token_recall:.4f}",
        )

        document = CanonicalDocument(
            job_id=job_id,
            engine_version=ENGINE_VERSION,
            source_filename=display_name,
            source_sha256=preflight.sha256,
            page_count=len(canonical_pages),
            extractor=opts.extractor,
            vlm_backend=opts.vlm_backend,
            dangerous_tags_detected=preflight.dangerous_tags,
            markdown=_assemble_document_markdown(canonical_pages),
            pages=tuple(canonical_pages),
            chunks=chunks,
            stages=tuple(stages),
        )
        return PipelineOutput(
            document=document,
            inclusion_report=inclusion,
            report_payload=_build_report_payload(document, inclusion),
        )


# ======== 노트 ========
# 1 단일 페이지 처리 분기
#   설명: VLM 백엔드 활성화 시 2단 파이프라인(Stage 1-B/2 + 역추적)을 돌고, 비활성화 시 1단계 추출 텍스트에 R1~R9 품질 게이트를 바로 적용한다.
# 2 정본 4종 산출물 원자적 기록
#   설명: document.md · document.json · chunks.jsonl · report.json 모두 atomic_write_text로 기록해 워커 중도 종료 시 부분 파일을 남기지 않는다.
# 3 웹·큐 무의존 코어 진입점
#   설명: worker-document와 doc-repro CLI가 모두 이 클래스를 그대로 호출해 운영과 로컬 재현 동작이 100% 일치한다.
