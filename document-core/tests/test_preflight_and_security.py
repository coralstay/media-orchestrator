# ---
# title: test_preflight_and_security
# description: 0단계 사전 검문(심볼릭 링크·빈 파일·용량 초과·스푸핑·#XX 난독화·/ObjStm 악성 태그) 예외 차단 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 악의적이거나 손상된 입력 파일이 문서 파싱 엔진에 도달하기 전에 0단계에서 정확한 예외 코드와 분류로
#   차단되는지 검증한다.
# [동작] 임시 디렉터리에 8가지 경계 입력 파일을 생성해 run_pdf_preflight의 예외 타입·error_code·is_retryable을 단언한다.
# [확인] .venv/bin/pytest document-core/tests/test_preflight_and_security.py 실행으로 검증한다.
# [한계] 64MiB 초과 파일의 압축 스트림 전수 스캔은 의도적 상한 밖이므로 다루지 않는다.
"""0단계 PDF 사전 검문 및 정적 보안 감사 단위 테스트."""
from __future__ import annotations

import zlib
from pathlib import Path

import pytest

from document_core.ingestion.preflight import run_pdf_preflight
from document_core.shared.errors import (
    CorruptedDocumentError,
    ResourceLimitError,
    SecurityRejectedError,
)
from media_contracts.document.v1 import DocumentProcessingOptions, ErrorCategory


@pytest.mark.unit
def test_preflight_rejects_missing_empty_oversized_and_symlink(tmp_path: Path) -> None:
    opts = DocumentProcessingOptions(max_file_bytes=2048)

    with pytest.raises(CorruptedDocumentError) as missing_exc:
        run_pdf_preflight(tmp_path / "does_not_exist.pdf", opts)
    assert missing_exc.value.error_code == "DOC_FILE_NOT_FOUND"
    assert not missing_exc.value.is_retryable

    empty_pdf = tmp_path / "empty.pdf"
    empty_pdf.write_bytes(b"")
    with pytest.raises(CorruptedDocumentError) as empty_exc:
        run_pdf_preflight(empty_pdf, opts)
    assert empty_exc.value.error_code == "DOC_EMPTY_FILE"

    big_pdf = tmp_path / "big.pdf"
    big_pdf.write_bytes(b"%PDF-1.7\n" + (b"A" * 3000) + b"\n%%EOF\n")
    with pytest.raises(ResourceLimitError) as big_exc:
        run_pdf_preflight(big_pdf, opts)
    assert big_exc.value.error_code == "DOC_FILE_TOO_LARGE"

    # 정확히 max_file_bytes와 동일한 경계 크기는 통과해야 하고 file_size_bytes를 정확히 반환해야 한다.
    exact_prefix = b"%PDF-1.7\n"
    exact_suffix = b"\n%%EOF\n"
    exact_payload = exact_prefix + (b"B" * (2048 - len(exact_prefix) - len(exact_suffix))) + exact_suffix
    assert len(exact_payload) == 2048
    exact_pdf = tmp_path / "exact_limit.pdf"
    exact_pdf.write_bytes(exact_payload)
    exact_report = run_pdf_preflight(exact_pdf, opts)
    assert exact_report.file_size_bytes == 2048
    assert exact_report.valid_header and exact_report.valid_eof

    real_pdf = tmp_path / "real.pdf"
    real_pdf.write_bytes(b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n")
    link_pdf = tmp_path / "link.pdf"
    link_pdf.symlink_to(real_pdf)
    with pytest.raises(SecurityRejectedError) as sym_exc:
        run_pdf_preflight(link_pdf, opts)
    assert sym_exc.value.error_code == "DOC_SYMLINK_REJECTED"
    assert sym_exc.value.category == ErrorCategory.SECURITY_BLOCKED


@pytest.mark.unit
def test_preflight_rejects_spoofed_truncated_and_obfuscated_dangerous_pdfs(tmp_path: Path) -> None:
    opts = DocumentProcessingOptions()

    spoofed = tmp_path / "fake.pdf"
    spoofed.write_bytes(b"<html><body>not a pdf</body></html>")
    with pytest.raises(CorruptedDocumentError) as spoof_exc:
        run_pdf_preflight(spoofed, opts)
    assert spoof_exc.value.error_code == "DOC_INVALID_PDF_FRAMING"

    truncated = tmp_path / "truncated.pdf"
    truncated.write_bytes(b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\n")
    with pytest.raises(CorruptedDocumentError):
        run_pdf_preflight(truncated, opts)

    hex_obfuscated = tmp_path / "obf.pdf"
    hex_obfuscated.write_bytes(b"%PDF-1.7\n<< /S /Java#53cript >>\n%%EOF\n")
    with pytest.raises(SecurityRejectedError) as obf_exc:
        run_pdf_preflight(hex_obfuscated, opts)
    assert obf_exc.value.error_code == "DOC_DANGEROUS_PDF_TAGS"

    compressed_payload = zlib.compress(b"<< /Type /Action /S /Launch >>")
    compressed = tmp_path / "objstm.pdf"
    compressed.write_bytes(
        b"%PDF-1.7\n<< /Filter /FlateDecode >>\nstream\n" + compressed_payload + b"\nendstream\n%%EOF\n"
    )
    with pytest.raises(SecurityRejectedError):
        run_pdf_preflight(compressed, opts)

    audit_opts = DocumentProcessingOptions(reject_dangerous_pdf=False)
    report = run_pdf_preflight(hex_obfuscated, audit_opts)
    assert "/JavaScript" in report.dangerous_tags
    assert len(report.sha256) == 64

    bomb_pdf = tmp_path / "filter_bomb.pdf"
    bomb_pdf.write_bytes(
        b"%PDF-1.7\n1 0 obj\n<< /Filter [/FlateDecode /FlateDecode /FlateDecode /FlateDecode /FlateDecode] >>\nendobj\n%%EOF\n"
    )
    with pytest.raises(ResourceLimitError) as bomb_exc:
        run_pdf_preflight(bomb_pdf, opts)
    assert bomb_exc.value.error_code == "DOC_PDF_DECOMPRESSION_BOMB"
