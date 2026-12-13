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

from document_core.pipeline.orchestrator import DocumentPipeline, write_canonical_artifacts
from document_core.shared.atomic_io import atomic_write_text
from document_core.shared.errors import DocumentCoreError
from media_contracts.document.v1 import DocumentProcessingOptions, ErrorCategory


def _run_payload(request_path: Path, response_path: Path) -> int:
    req = json.loads(request_path.read_text(encoding="utf-8"))
    pdf_path = Path(req["pdf_path"])
    output_dir = Path(req["output_dir"])
    job_id = str(req["job_id"])
    source_filename = str(req["source_filename"])
    options = DocumentProcessingOptions.model_validate(req["options"])
    vllm_base_url = str(req.get("vllm_base_url") or "http://localhost:8000")
    vllm_api_key = req.get("vllm_api_key") or None

    pipeline = DocumentPipeline(vllm_base_url=vllm_base_url, vllm_api_key=vllm_api_key)
    try:
        output = pipeline.process(
            pdf_path,
            job_id=job_id,
            options=options,
            source_filename=source_filename,
        )
        artifact_paths = write_canonical_artifacts(output, output_dir, options)
    except DocumentCoreError as exc:
        atomic_write_text(
            response_path,
            json.dumps(
                {
                    "ok": False,
                    "error_category": exc.category.value,
                    "error_code": exc.error_code,
                    "error_message": exc.message,
                    "stage": exc.stage,
                    "page_number": exc.page_number,
                    "retry_after_seconds": exc.retry_after_seconds,
                    "stack_excerpt": traceback.format_exc()[-2000:],
                },
                ensure_ascii=False,
            ),
        )
        return 1
    except Exception as exc:
        atomic_write_text(
            response_path,
            json.dumps(
                {
                    "ok": False,
                    "error_category": ErrorCategory.PERMANENT.value,
                    "error_code": f"UNHANDLED_{type(exc).__name__.upper()}",
                    "error_message": str(exc) or type(exc).__name__,
                    "stage": "core_subprocess",
                    "page_number": None,
                    "retry_after_seconds": None,
                    "stack_excerpt": traceback.format_exc()[-2000:],
                },
                ensure_ascii=False,
            ),
        )
        return 1

    atomic_write_text(
        response_path,
        json.dumps(
            {
                "ok": True,
                "engine_version": output.document.engine_version,
                "pages": [p.quality.model_dump() for p in output.document.pages],
                "stages": [s.model_dump() for s in output.document.stages],
                "artifacts": {
                    "portable_markdown": str(artifact_paths.markdown_path) if artifact_paths.markdown_path else None,
                    "json": str(artifact_paths.json_path) if artifact_paths.json_path else None,
                    "chunks": str(artifact_paths.chunks_path) if artifact_paths.chunks_path else None,
                    "report": str(artifact_paths.report_path) if artifact_paths.report_path else None,
                },
            },
            ensure_ascii=False,
        ),
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print("사용법: python -m document_worker.subprocess_runner <req.json> <res.json>", file=sys.stderr)
        return 2
    return _run_payload(Path(args[0]), Path(args[1]))


if __name__ == "__main__":
    raise SystemExit(main())
