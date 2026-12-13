# ---
# title: worker_subprocess_runner
# description: 워커 프로세스와 완전히 격리된 자식 프로세스에서 document-core 파이프라인을 실행하는 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] PyMuPDF 등 네이티브 C 파서가 손상된 PDF에서 세그멘테이션 오류나 메모리 폭주를 일으켜도
#   부모 Celery 워커 프로세스가 함께 죽지 않도록 OS 프로세스 경계로 격리한다.
#   참고: 『Building Secure and Reliable Systems』 Ch.6(장애 격리), 『데이터 중심 어플리케이션 설계』 Ch.8.
# [동작] 입력 JSON(pdf_path, output_dir, job_id, source_filename, options, vllm_base_url)을 읽어
#   DocumentPipeline.process + write_canonical_artifacts를 실행하고 결과·오류 JSON을 결과 파일에 기록한다.
# [확인] worker-document/tests/test_worker_processor.py에서 격리 실행·오류 전파·타임아웃을 검증한다.
# [한계] OS 메모리 제한(RLIMIT_AS)은 macOS와 리눅스 동작이 달라 리눅스 컨테이너(cgroups)와 타임아웃을 주 방어선으로 삼는다.
"""하위 프로세스 격리 문서 처리 실행기(`python -m document_worker.subprocess_runner`)."""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

from document_core.pipeline.orchestrator import (
    ArtifactPaths,
    DocumentPipeline,
    PipelineOutput,
    write_canonical_artifacts,
)
from document_core.shared.atomic_io import atomic_write_text
from document_core.shared.errors import DocumentCoreError
from media_contracts.document.v1 import DocumentProcessingOptions, ErrorCategory


def _write_json_response(response_path: Path, payload: dict[str, Any]) -> None:
    """하위 프로세스 응답 JSON을 원자적으로 기록한다."""
    atomic_write_text(response_path, json.dumps(payload, ensure_ascii=False))


def _build_error_payload(exc: Exception) -> dict[str, Any]:
    """코어 도메인 예외 또는 미처리 예외를 워커 역직렬화 계약 사전으로 변환한다."""
    stack_excerpt = traceback.format_exc()[-2000:]
    if isinstance(exc, DocumentCoreError):
        return {
            "ok": False,
            "error_category": exc.category.value,
            "error_code": exc.error_code,
            "error_message": exc.message,
            "stage": exc.stage,
            "page_number": exc.page_number,
            "retry_after_seconds": exc.retry_after_seconds,
            "stack_excerpt": stack_excerpt,
        }
    return {
        "ok": False,
        "error_category": ErrorCategory.PERMANENT.value,
        "error_code": f"UNHANDLED_{type(exc).__name__.upper()}",
        "error_message": str(exc) or type(exc).__name__,
        "stage": "core_subprocess",
        "page_number": None,
        "retry_after_seconds": None,
        "stack_excerpt": stack_excerpt,
    }


def _build_success_payload(output: PipelineOutput, artifact_paths: ArtifactPaths) -> dict[str, Any]:
    """성공적으로 생성된 정본 문서 요약과 산출물 경로를 응답 사전으로 조립한다."""
    return {
        "ok": True,
        "engine_version": output.document.engine_version,
        "pages": [page.quality.model_dump() for page in output.document.pages],
        "stages": [stage.model_dump() for stage in output.document.stages],
        "artifacts": {
            "portable_markdown": str(artifact_paths.markdown_path) if artifact_paths.markdown_path else None,
            "json": str(artifact_paths.json_path) if artifact_paths.json_path else None,
            "chunks": str(artifact_paths.chunks_path) if artifact_paths.chunks_path else None,
            "report": str(artifact_paths.report_path) if artifact_paths.report_path else None,
        },
    }


def _run_payload(request_path: Path, response_path: Path) -> int:
    """요청 JSON을 읽어 파이프라인을 실행하고 성공(0) 또는 오류(1) 응답 파일을 기록한다."""
    req = json.loads(request_path.read_text(encoding="utf-8"))
    options = DocumentProcessingOptions.model_validate(req["options"])
    pipeline = DocumentPipeline(
        vllm_base_url=str(req.get("vllm_base_url") or "http://localhost:8000"),
        vllm_api_key=req.get("vllm_api_key") or None,
    )
    try:
        output = pipeline.process(
            Path(req["pdf_path"]),
            job_id=str(req["job_id"]),
            options=options,
            source_filename=str(req["source_filename"]),
        )
        artifact_paths = write_canonical_artifacts(output, Path(req["output_dir"]), options)
    except Exception as exc:
        _write_json_response(response_path, _build_error_payload(exc))
        return 1

    _write_json_response(response_path, _build_success_payload(output, artifact_paths))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print("사용법: python -m document_worker.subprocess_runner <req.json> <res.json>", file=sys.stderr)
        return 2
    return _run_payload(Path(args[0]), Path(args[1]))


if __name__ == "__main__":
    raise SystemExit(main())
