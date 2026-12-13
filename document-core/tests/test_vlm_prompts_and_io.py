# ---
# title: test_vlm_prompts_and_io
# description: 2단계 VLM 프롬프트·불일치 추출·자기교정 파이프라인·POSIX 원자 I/O·PDF 원시 탐색 L1 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 2단 비전 언어 모델 전사/구조화 파이프라인, 광학 혼동 추출기, POSIX 원자 입출력(flock·권한 강화·심볼릭 링크 교체),
#   PDF 프레이밍·탐색기의 경계 예외가 실무 운영 장애로 이어지지 않도록 단위 계층에서 철저히 검증한다.
# [동작] 가짜 VlmClient, 임시 POSIX 디렉터리, 합성 PDF 바이트로 모든 성공·오류·자가교정 경로를 실행한다.
# [확인] make test-unit 및 make test-coverage 실행으로 검증한다.
# [한계] 실제 GPU vLLM 추론 서버 네트워크 통합은 test_document_core_pipeline의 MockTransport 및 deploy/gpu로 검증한다.
"""VLM 프롬프트·2단계 파이프라인·원자 I/O·PDF 원시 유틸리티 L1 단위 테스트."""
from __future__ import annotations

import os
import stat
import zlib
from pathlib import Path

import pytest

from document_core.ingestion.pdf_audit_models import LocalPdfAudit, PdfByteInspection, VerdictStatus, VtVerdict
from document_core.ingestion.pdf_byte_inspector import inspect_pdf_bytes
from document_core.ingestion.pdf_primitives import check_pdf_framing, discover_local_pdfs
from document_core.shared.atomic_io import (
    FileMode,
    atomic_replace_symlink,
    atomic_write_bytes,
    atomic_write_text,
    compute_sha256,
    enforce_secret_file_permissions,
    file_lock,
)
from document_core.shared.errors import StorageBoundaryError
from document_core.vlm.ports import VlmCallResult
from document_core.vlm.prompts import (
    detect_optical_confusion,
    extract_disagreements,
    format_disagreements,
    parse_elements,
)
from document_core.vlm.two_stage_pipeline import (
    TwoStagePageOptions,
    classify_stage2_failure_for_escalation,
    detect_visual_consult_triggers,
    run_two_stage_page,
)


class _ScriptedVlmClient:
    """단계별 응답 시퀀스를 순서대로 반환하는 테스트용 가짜 VLM 클라이언트."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: int = 0

    def call_prompt(
        self,
        prompt: str,
        *,
        image: Path | None = None,
        thinking_budget: int = 0,
    ) -> VlmCallResult:
        del prompt, image, thinking_budget
        self.calls += 1
        text = self._responses.pop(0) if self._responses else ""
        return VlmCallResult(text=text, tokens=30, prompt_tokens=10, candidate_tokens=20, seconds=0.01)


@pytest.mark.unit
def test_vlm_prompts_optical_confusion_disagreements_and_element_parser() -> None:
    assert "숫자" in detect_optical_confusion("108", "100")
    assert "연산자" in detect_optical_confusion("=", "-")
    assert "호모글리프" in detect_optical_confusion("rn", "m")
    assert "호모글리프" in detect_optical_confusion("ltem", "1tem")
    assert "한글" in detect_optical_confusion("문서처리", "문서처라")
    assert detect_optical_confusion("same", "same") == ""

    vlm_md = (
        "# Chapter 1\n\n"
        "매출은 108억원이고 문서처리 엔진은 빠릅니다.\n\n"
        "```python\n"
        "# [Python 변환 코드]\n"
        "translated_only = 1\n"
        "```\n\n"
        "```python\n"
        "ltem = 10\n"
        "```\n\n"
        "| 지표 | 값 |\n| --- | --- |\n| 지연 | 15 |\n\n"
        "$$x = 10$$\n\n"
        "```figure\n"
        "type: chart\n"
        "caption: 매출 그래프\n"
        "labels:\n"
        "  - Q1\n"
        "  - Q2\n"
        "```\n"
    )
    ocr_txt = "Chapter 1 매출은 100억원이고 문서처라 엔진은 빠릅니다. 1tem = 10 지표 값 지연 15 추가단어"
    diffs = extract_disagreements(vlm_md, ocr_txt, max_items=10)
    assert diffs
    formatted = format_disagreements(diffs)
    assert "1." in formatted
    assert "[교체]" in formatted or "[1차 추출에만 있음]" in formatted

    assert parse_elements('{"elements": ["Code", "Table", "Formula", "unknown"]}') == ["code", "formula", "table"]
    assert parse_elements("code and formula detected") == ["code", "formula"]


@pytest.mark.unit
def test_two_stage_pipeline_self_corrects_stage2_syntax_error() -> None:
    ocr_text = "Chapter 1. 시스템 설계\n처리량은 250건입니다.\ndef add(a, b):\n    return a + b"
    stage1_ok = "Chapter 1. 시스템 설계\n처리량은 250건입니다.\ndef add(a, b):\n    return a + b"
    stage2_bad_first = "# Chapter 1. 시스템 설계\n\n처리량은 250건입니다.\n\n```python\ndef add(a, b:\n    return a + b\n```"
    stage2_fixed = "# Chapter 1. 시스템 설계\n\n처리량은 250건입니다.\n\n```python\ndef add(a, b):\n    return a + b\n```"

    client = _ScriptedVlmClient([stage1_ok, stage2_bad_first, stage2_fixed])
    result = run_two_stage_page(
        client,
        None,
        ocr_text,
        options=TwoStagePageOptions(
            document_name="sample",
            page=1,
            allow_self_correct=True,
            allow_escalation=False,
        ),
    )
    assert result.stage1_verdict.page_passed
    assert result.stage2_verdict.page_passed
    assert result.markdown.startswith("# Chapter 1.")
    assert client.calls == 3

    triggers = detect_visual_consult_triggers(
        "그림 1.1 아키텍처 흐름\nA -> B -> C\n\\begin{matrix}1&2\\\\3&4\\end{matrix}",
        document_name="sample",
        page=1,
    )
    assert triggers
    esc = classify_stage2_failure_for_escalation(
        stage1_ok,
        stage2_bad_first,
        result.stage2_verdict,
        document_name="sample",
        page=1,
    )
    assert esc is None


@pytest.mark.unit
def test_atomic_io_permissions_symlink_lock_and_sha256(tmp_path: Path) -> None:
    target = tmp_path / "out.txt"
    atomic_write_text(target, "hello atomic", readonly=True)
    assert target.read_text(encoding="utf-8") == "hello atomic"
    assert stat.S_IMODE(target.stat().st_mode) == int(FileMode.READONLY)
    os.chmod(target, 0o644)

    exec_file = tmp_path / "run.sh"
    atomic_write_bytes(exec_file, b"#!/bin/sh\n", executable=True)
    assert stat.S_IMODE(exec_file.stat().st_mode) == int(FileMode.EXECUTABLE)

    secret_file = tmp_path / "secret.key"
    atomic_write_text(secret_file, "top-secret", secret=True)
    assert stat.S_IMODE(secret_file.stat().st_mode) == int(FileMode.SECRET)
    enforce_secret_file_permissions(secret_file, reject_insecure=True)

    # 과도한 권한 부여 시 reject_insecure=True는 차단, False는 0600으로 자동 강화
    os.chmod(secret_file, 0o644)
    with pytest.raises(PermissionError):
        enforce_secret_file_permissions(secret_file, reject_insecure=True)
    enforce_secret_file_permissions(secret_file, reject_insecure=False)
    assert stat.S_IMODE(secret_file.stat().st_mode) == int(FileMode.SECRET)

    with pytest.raises(ValueError, match="동시에"):
        atomic_write_bytes(tmp_path / "bad.bin", b"x", mode=FileMode.SECRET, executable=True)
    with pytest.raises(ValueError, match="하나만"):
        atomic_write_bytes(tmp_path / "bad2.bin", b"x", secret=True, readonly=True)

    link_path = tmp_path / "current"
    atomic_replace_symlink(link_path, "out.txt")
    assert link_path.is_symlink() and os.readlink(link_path) == "out.txt"
    with pytest.raises(PermissionError):
        enforce_secret_file_permissions(link_path)

    dir_obstacle = tmp_path / "existing_dir"
    dir_obstacle.mkdir()
    with pytest.raises(StorageBoundaryError):
        atomic_replace_symlink(dir_obstacle, "out.txt")

    with file_lock(tmp_path / "worker.lock") as locked:
        assert locked.exists()

    digest = compute_sha256(target, chunk_size=4)
    assert len(digest) == 64
    with pytest.raises(ValueError):
        compute_sha256(target, chunk_size=0)


@pytest.mark.unit
def test_pdf_primitives_audit_models_and_byte_inspector_edge_cases(tmp_path: Path) -> None:
    missing = tmp_path / "missing.pdf"
    assert check_pdf_framing(missing) == (False, False)

    tiny = tmp_path / "tiny.pdf"
    tiny.write_bytes(b"%PDF")
    assert check_pdf_framing(tiny) == (False, False)

    valid_pdf = tmp_path / "sub" / "ok.pdf"
    valid_pdf.parent.mkdir()
    valid_pdf.write_bytes(b"%PDF-1.7\n1 0 obj<<>>endobj\n%%EOF\n")
    (tmp_path / "sub" / "note.txt").write_text("ignore", encoding="utf-8")
    broken_link = tmp_path / "sub" / "broken.pdf"
    broken_link.symlink_to(tmp_path / "nonexistent.pdf")

    assert check_pdf_framing(valid_pdf) == (True, True)
    errors: list[OSError] = []
    found = discover_local_pdfs([tmp_path, valid_pdf, tmp_path / "absent"], on_error=errors.append)
    assert set(found) == {tiny, valid_pdf}
    assert len(errors) == 1

    with pytest.raises(StorageBoundaryError):
        discover_local_pdfs([broken_link], raise_on_error=True)

    compressed_evil = zlib.compress(b"<< /S /Java#53cript /JS (app.alert(1)) >>")
    suspicious_pdf = tmp_path / "suspicious.pdf"
    suspicious_pdf.write_bytes(
        b"%PDF-1.7\n"
        b"1 0 obj << /Type /ObjStm /Filter /FlateDecode /Length "
        + str(len(compressed_evil)).encode()
        + b" >>\nstream\n"
        + compressed_evil
        + b"\nendstream\nendobj\n"
        b"2 0 obj << /OpenAction << /S /Launch /F (cmd) >> >> endobj\n"
        b"%%EOF\n"
    )
    insp = inspect_pdf_bytes(suspicious_pdf)
    assert insp.valid_header and insp.valid_eof
    assert "/JavaScript" in insp.dangerous_tags
    assert "/Launch" in insp.dangerous_tags
    assert len(insp) == 3
    assert insp[0] is True
    assert list(insp) == [True, True, insp.dangerous_tags]
    assert insp == (True, True, insp.dangerous_tags)
    assert hash(insp) == hash(PdfByteInspection(True, True, insp.dangerous_tags))

    verdict = VtVerdict(sha256="a" * 64, status=VerdictStatus.MALICIOUS, malicious=3)
    assert verdict.is_flagged
    assert not verdict.is_error
    err_verdict = VtVerdict(sha256="b" * 64, status=VerdictStatus.ERROR)
    assert err_verdict.is_error
    audit = LocalPdfAudit(
        path=str(suspicious_pdf),
        sha256="a" * 64,
        valid_pdf_header=True,
        valid_pdf_eof=True,
        dangerous_tags=insp.dangerous_tags,
        vt_verdict=verdict,
    )
    assert not audit.is_safe
    safe_audit = LocalPdfAudit(
        path=str(valid_pdf),
        sha256="b" * 64,
        valid_pdf_header=True,
        valid_pdf_eof=True,
    )
    assert safe_audit.is_safe
