# ---
# title: preflight
# description: 문서 엔진 호출 전 심볼릭 링크·크기·프레이밍·SHA-256·위험 태그를 검증하는 0단계 사전 검문 게이트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 파싱 엔진(PyMuPDF·pypdf)에 비신뢰 파일을 그대로 넘기면 대용량 메모리 폭주, 심볼릭 링크 탈출,
#   손상 파일 크래시, 악성 PDF 스크립트 실행 위험에 노출된다.
#   참고: 『Building Secure and Reliable Systems』 Ch.6, 『굳코드 배드코드』 Ch.4(Fail Loudly),
#   CWE-22 · CWE-59 · CWE-400 · OWASP ASVS v5.0 V5.2.
# [동작] 입력: PDF 파일 경로·DocumentProcessingOptions → 처리: 심볼릭 링크 거부, 정규 파일·크기 상한 검사,
#   SHA-256 계산, ISO 32000-1 프레이밍·위험 태그 바이트 검사 → 출력: 불변 PreflightReport 또는 구조화 예외.
# [확인] document-core/tests/test_document_core_pipeline.py에서 심볼릭 링크·빈 파일·초대용량·위험 태그 차단을 단언한다.
# [한계] 암호화 여부의 최종 판정은 1단계 추출기(PyMuPDF/pypdf)의 비밀번호 필요 여부 검사에서 한 번 더 확인한다.
"""도큐먼트 처리 파이프라인 0단계 사전 검문(Preflight) 게이트."""
from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from document_core.ingestion.pdf_byte_inspector import inspect_pdf_bytes
from document_core.shared.atomic_io import PathLike, compute_sha256
from document_core.shared.errors import (
    CorruptedDocumentError,
    ResourceLimitError,
    SecurityRejectedError,
)
from media_contracts.document.v1.schemas import DocumentProcessingOptions

__all__ = [
    "PreflightReport",
    "run_pdf_preflight",
]


@dataclass(frozen=True, slots=True)
class PreflightReport:
    """0단계 사전 검문 통과 결과 불변 요약."""

    path: Path
    file_size_bytes: int
    sha256: str
    valid_header: bool
    valid_eof: bool
    dangerous_tags: tuple[str, ...]


def _check_regular_file_and_size(pdf_path: Path, max_file_bytes: int) -> int:
    try:
        file_stat = os.lstat(pdf_path)
    except FileNotFoundError as exc:
        raise CorruptedDocumentError(
            f"입력 PDF 파일을 찾을 수 없습니다: {pdf_path.name}",
            error_code="DOC_FILE_NOT_FOUND",
            stage="preflight",
        ) from exc

    if stat.S_ISLNK(file_stat.st_mode):  # ---- 1
        raise SecurityRejectedError(
            f"심볼릭 링크 입력은 보안 정책상 허용되지 않습니다: {pdf_path.name}",
            error_code="DOC_SYMLINK_REJECTED",
            stage="preflight",
        )
    if not stat.S_ISREG(file_stat.st_mode):
        raise CorruptedDocumentError(
            f"정규 파일이 아닌 입력입니다: {pdf_path.name}",
            error_code="DOC_NOT_REGULAR_FILE",
            stage="preflight",
        )

    size_bytes = file_stat.st_size
    if size_bytes == 0:
        raise CorruptedDocumentError(
            f"빈 파일(0 바이트)은 처리할 수 없습니다: {pdf_path.name}",
            error_code="DOC_EMPTY_FILE",
            stage="preflight",
        )
    if size_bytes > max_file_bytes:
        raise ResourceLimitError(
            f"파일 크기({size_bytes} 바이트)가 허용 상한({max_file_bytes} 바이트)을 초과했습니다.",
            error_code="DOC_FILE_TOO_LARGE",
            stage="preflight",
        )
    return size_bytes


_BOMB_SCAN_BYTES = 2_097_152
_NESTED_FILTER_CHAIN_RE = re.compile(
    rb"/Filter\s*\[(?:\s*/(?:FlateDecode|Fl|ASCIIHexDecode|AHx|ASCII85Decode|A85|LZWDecode|LZW|RunLengthDecode|RL)\b){5,}",
    re.IGNORECASE,
)


def _check_decompression_bomb(pdf_path: Path) -> None:
    """단일 스트림에 압축 필터를 5단계 이상 중첩한 PDF 압축 폭탄(CWE-409)을 사전에 차단한다."""
    with pdf_path.open("rb") as fh:
        sample = fh.read(_BOMB_SCAN_BYTES)
    if _NESTED_FILTER_CHAIN_RE.search(sample):
        raise ResourceLimitError(
            "다중 압축 필터 체인(PDF 압축 폭탄 패턴)이 감지되어 문서를 차단했습니다.",
            error_code="DOC_PDF_DECOMPRESSION_BOMB",
            stage="preflight",
        )


def run_pdf_preflight(path: PathLike, options: DocumentProcessingOptions) -> PreflightReport:  # ---- 2
    """PDF 파일의 물리 경계·용량·프레이밍·압축 폭탄·위험 태그를 검증하고 통과 시 PreflightReport를 반환한다."""
    pdf_path = Path(path)
    size_bytes = _check_regular_file_and_size(pdf_path, options.max_file_bytes)
    _check_decompression_bomb(pdf_path)
    inspection = inspect_pdf_bytes(pdf_path)

    if not inspection.valid_header or not inspection.valid_eof:
        raise CorruptedDocumentError(
            f"유효한 PDF 프레이밍(%PDF-/%%EOF)이 아닙니다 (header={inspection.valid_header}, eof={inspection.valid_eof}).",
            error_code="DOC_INVALID_PDF_FRAMING",
            stage="preflight",
        )

    if options.reject_dangerous_pdf and inspection.dangerous_tags:
        tags_text = ", ".join(inspection.dangerous_tags)
        raise SecurityRejectedError(
            f"보안 정책에 따라 위험 PDF 태그가 포함된 문서를 차단했습니다: {tags_text}",
            error_code="DOC_DANGEROUS_PDF_TAGS",
            stage="preflight",
        )

    sha256 = compute_sha256(pdf_path)
    return PreflightReport(
        path=pdf_path,
        file_size_bytes=size_bytes,
        sha256=sha256,
        valid_header=inspection.valid_header,
        valid_eof=inspection.valid_eof,
        dangerous_tags=inspection.dangerous_tags,
    )


# ======== 노트 ========
# 1 심볼릭 링크 입력 거부
#   설명: os.lstat으로 대상 해석 전 심볼릭 링크를 차단해 컨테이너 내부 비밀 파일 읽기(CWE-59) 경로를 원천 봉쇄한다.
#   관련: CWE-59, OWASP ASVS v5.0 V5.2
# 2 사전 검문 단일 진입점
#   설명: 파일 크기·프레이밍·위험 태그 검사가 모두 통과한 뒤에만 SHA-256 해시를 계산해 악성·초대용량 입력의 불필요한 입출력을 줄인다.
