# ---
# title: test_repro_bundle
# description: 운영 실패 재현 번들 생성·TarSlip 보안 차단·doc-repro CLI 오프라인 재현 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 운영 장애가 코어 팀에 전달될 때 동일 오류 코드로 100% 오프라인 재현되고,
#   악성 타르 아카이브(TarSlip 경로 탈출)는 해제 전 차단됨을 보장한다.
# [동작] 악성 PDF 실패를 번들로 저장한 뒤 inspect/replay 함수와 doc-repro CLI, TarSlip 아카이브를 검증한다.
# [확인] .venv/bin/pytest document-core/tests/test_repro_bundle.py 실행으로 검증한다.
# [한계] 실제 객체 스토리지 업로드·다운로드는 백엔드 스토리지 어댑터 테스트에서 검증한다.
"""실패 재현 번들(repro_bundle.tar.gz) 및 doc-repro CLI 단위 테스트."""
from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import pytest

from document_core.pipeline.orchestrator import DocumentPipeline
from document_core.repro.failure_bundle import (
    create_repro_bundle,
    inspect_repro_bundle,
    replay_repro_bundle,
)
from document_core.repro.replay_cli import main as repro_cli_main
from document_core.shared.errors import SecurityRejectedError
from media_contracts.document.v1 import DocumentProcessingOptions, ErrorCategory


@pytest.mark.unit
def test_repro_bundle_roundtrip_and_cli_deterministic_replay(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bad_pdf = tmp_path / "malicious.pdf"
    bad_pdf.write_bytes(b"%PDF-1.7\n<< /S /Java#53cript >>\n%%EOF\n")
    options = DocumentProcessingOptions()

    with pytest.raises(SecurityRejectedError) as raised:
        DocumentPipeline().process(bad_pdf, job_id="job-prod-99", options=options)

    archive_path = tmp_path / "repro_bundle.tar.gz"
    written, manifest = create_repro_bundle(
        archive_path,
        job_id="job-prod-99",
        error=raised.value,
        options=options,
        source_filename="customer_contract.pdf",
        input_pdf_path=bad_pdf,
        trace_id="trace-abc-123",
    )
    assert written == archive_path
    assert manifest.error_code == "DOC_DANGEROUS_PDF_TAGS"
    assert manifest.error_category == ErrorCategory.SECURITY_BLOCKED

    loaded = inspect_repro_bundle(archive_path)
    assert loaded.job_id == "job-prod-99"
    assert loaded.trace_id == "trace-abc-123"

    outcome = replay_repro_bundle(archive_path)
    assert outcome.reproduced
    assert outcome.replayed_error_code == "DOC_DANGEROUS_PDF_TAGS"

    assert repro_cli_main(["inspect", str(archive_path)]) == 0
    inspect_out = json.loads(capsys.readouterr().out)
    assert inspect_out["job_id"] == "job-prod-99"

    assert repro_cli_main(["replay", str(archive_path)]) == 0
    replay_out = json.loads(capsys.readouterr().out)
    assert replay_out["reproduced"] is True


@pytest.mark.unit
def test_repro_bundle_blocks_tarslip_path_traversal(tmp_path: Path) -> None:
    evil_archive = tmp_path / "evil.tar.gz"
    with tarfile.open(evil_archive, mode="w:gz") as tar:
        payload = b"pwned"
        info = tarfile.TarInfo(name="../../escape.txt")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    with pytest.raises(SecurityRejectedError) as exc:
        inspect_repro_bundle(evil_archive)
    assert exc.value.error_code == "REPRO_TARSLIP_BLOCKED"
