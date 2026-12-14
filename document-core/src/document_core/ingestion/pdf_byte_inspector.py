# ---
# title: pdf_byte_inspector
# description: 로컬 PDF의 정적 무결성과 ISO 32000-1 #XX 이스케이프·주석·/ObjStm 압축 스트림 내 위험 태그를 검사한다
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 고객 업로드 PDF에서 난독화(/Java#53cript)·주석 삽입·/ObjStm FlateDecode 압축 은닉으로 숨긴
#   자동 실행·스크립트 위험 태그를 파싱 전 단계에서 차단하기 위해 coralstay/doctree@dd5ffdc의 정적 바이트 검사기를 적응 도입한다.
# [동작] pdf_primitives.check_pdf_framing으로 단일 %PDF-/%%EOF 규격을 검사한 뒤, 청크 슬라이딩 윈도와
#   제한된 /ObjStm·/FlateDecode 해제 버퍼에 문자열 인식 주석 제거 -> #XX 디코딩 순으로 정규화해 위험 태그를 탐지한다.
# [확인] document-core/tests/test_document_core_pipeline.py 단위 테스트로 검증한다.
# [한계] 암호화된 PDF(/Encrypt) 내부 스트림은 복호화 키 없이는 평문 검사가 불가능하며 상한(16MiB) 초과 압축은 절단된다.
"""로컬 PDF 정적 무결성 및 위험 태그(/JavaScript, /Launch, #XX 난독화, /ObjStm 등) 바이트 검사기."""
from __future__ import annotations

import base64
import re
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from document_core.ingestion.pdf_audit_models import LocalPdfAudit, PdfByteInspection
from document_core.ingestion.pdf_primitives import (
    check_pdf_framing,
    discover_local_pdfs,
)
from document_core.shared.atomic_io import PathLike, compute_sha256

__all__ = [
    "DANGEROUS_PDF_TAGS",
    "LocalPdfAudit",
    "PdfByteInspection",
    "compute_sha256",
    "discover_local_pdfs",
    "inspect_pdf_bytes",
]

_PDF_WHITESPACE: Final[bytes] = rb"[\x00\t\n\x0c\r ]"
_PDF_NAME_TERMINATOR: Final[bytes] = rb"(?=[\x00\t\n\x0c\r ()<>\[\]{}/%]|\Z)"
_PDF_NAME_TOKEN_RE: Final[re.Pattern[bytes]] = re.compile(rb"/[^\x00\t\n\x0c\r ()<>\[\]{}/%]+")
_PDF_NAME_HEX_RE: Final[re.Pattern[bytes]] = re.compile(rb"#([0-9A-Fa-f]{2})")
_PDF_COMMENT_EVENT_RE: Final[re.Pattern[bytes]] = re.compile(rb"stream\r?\n|<<|>>|[%(<]")
_PDF_LITERAL_EVENT_RE: Final[re.Pattern[bytes]] = re.compile(rb"\\.|[()]")
_PDF_COMMENT_END_RE: Final[re.Pattern[bytes]] = re.compile(rb"[\r\n]")
_PDF_HEX_STRING_RE: Final[re.Pattern[bytes]] = re.compile(rb"<[0-9A-Fa-f\x00\t\n\x0c\r %]*>")
_PDF_FILTER_ARRAY_RE: Final[re.Pattern[bytes]] = re.compile(rb"/Filter[\x00\t\n\x0c\r ]*\[([^\]]*)\]")
_PDF_FILTER_SINGLE_RE: Final[re.Pattern[bytes]] = re.compile(
    rb"/Filter[\x00\t\n\x0c\r ]*(/[^\x00\t\n\x0c\r ()<>\[\]{}/%]+)"
)
_STREAM_PRECEDING_BYTES: Final[frozenset[int]] = frozenset(b"\x00\t\n\x0c\r >")
_MAX_STREAM_DICT_BYTES: Final[int] = 256 * 1024

DANGEROUS_PDF_TAGS: Final[tuple[tuple[re.Pattern[bytes], str], ...]] = (  # ---- 1
    (re.compile(rb"/JavaScript" + _PDF_NAME_TERMINATOR), "/JavaScript"),
    (re.compile(rb"/S" + _PDF_WHITESPACE + rb"*/JS" + _PDF_NAME_TERMINATOR), "/JS"),
    (re.compile(rb"/Launch" + _PDF_NAME_TERMINATOR), "/Launch"),
    (re.compile(rb"/EmbeddedFiles" + _PDF_NAME_TERMINATOR), "/EmbeddedFiles"),
    (re.compile(rb"/RichMedia" + _PDF_NAME_TERMINATOR), "/RichMedia"),
    (re.compile(rb"/XFA" + _PDF_NAME_TERMINATOR), "/XFA"),
)

_MIN_PDF_BYTE_SIZE: Final[int] = 8
_TAG_SCAN_CHUNK_BYTES: Final[int] = 1024 * 1024
_TAG_BOUNDARY_OVERLAP_BYTES: Final[int] = 4096
_STREAM_HEADER_LOOKBACK_BYTES: Final[int] = 512
_MAX_STREAM_DECODE_BYTES: Final[int] = 8 * 1024 * 1024
_MAX_TOTAL_DECODE_BYTES: Final[int] = 16 * 1024 * 1024
_MAX_WHOLE_FILE_STREAM_SCAN_BYTES: Final[int] = 100 * 1024 * 1024


def _decode_single_pdf_name(match: re.Match[bytes]) -> bytes:
    token = match.group(0)
    if b"#" not in token:
        return token
    return _PDF_NAME_HEX_RE.sub(lambda hex_match: bytes((int(hex_match.group(1), 16),)), token)


def _find_literal_string_end(data: bytes, open_position: int) -> int:
    depth = 1
    for match in _PDF_LITERAL_EVENT_RE.finditer(data, open_position + 1):
        token = match.group(0)
        if token == b"(":
            depth += 1
            continue
        if token != b")":
            continue
        depth -= 1
        if depth == 0:
            return match.end()
    return len(data)


def _is_stream_keyword_boundary(data: bytes, position: int) -> bool:
    return position == 0 or data[position - 1] in _STREAM_PRECEDING_BYTES


def _skip_non_comment_token(data: bytes, match: re.Match[bytes], last_endstream: int) -> int:
    token = match.group(0)
    if token == b"(":
        return _find_literal_string_end(data, match.start())
    if token == b"<":
        hex_match = _PDF_HEX_STRING_RE.match(data, match.start())
        return hex_match.end() if hex_match else match.end()
    if (
        token.startswith(b"stream")
        and _is_stream_keyword_boundary(data, match.start())
        and match.end() <= last_endstream
    ):
        return data.find(b"endstream", match.end()) + len(b"endstream")
    return match.end()


def _strip_pdf_comments(raw_bytes: bytes) -> bytes:
    if b"%" not in raw_bytes:
        return raw_bytes
    last_endstream = raw_bytes.rfind(b"endstream")
    chunks: list[bytes] = []
    copied_from = 0
    cursor = 0
    while match := _PDF_COMMENT_EVENT_RE.search(raw_bytes, cursor):
        if match.group(0) != b"%":
            cursor = _skip_non_comment_token(raw_bytes, match, last_endstream)
            continue
        chunks.append(raw_bytes[copied_from : match.start()])
        chunks.append(b" ")
        comment_end_match = _PDF_COMMENT_END_RE.search(raw_bytes, match.end())
        cursor = comment_end_match.start() if comment_end_match else len(raw_bytes)
        copied_from = cursor
    if not chunks:
        return raw_bytes
    chunks.append(raw_bytes[copied_from:])
    return b"".join(chunks)


def _normalize_pdf_scan_bytes(raw_bytes: bytes) -> bytes:  # ---- 2
    """문자열·스트림 밖 ISO 32000-1 주석을 먼저 공백으로 제거한 뒤 PDF Name #XX 16진 이스케이프를 복원한다."""
    uncommented = _strip_pdf_comments(raw_bytes)
    return _PDF_NAME_TOKEN_RE.sub(_decode_single_pdf_name, uncommented)


def _scan_normalized_buffer(raw_bytes: bytes, found_tags: set[str]) -> None:
    if len(found_tags) == len(DANGEROUS_PDF_TAGS):
        return
    normalized = _normalize_pdf_scan_bytes(raw_bytes)
    for pattern, label in DANGEROUS_PDF_TAGS:
        if label not in found_tags and pattern.search(normalized):
            found_tags.add(label)


def _try_decompress_flate_stream(stream_body: bytes, max_bytes: int) -> bytes:
    decompressor = zlib.decompressobj()
    try:
        return decompressor.decompress(stream_body, max_bytes)
    except zlib.error:
        return b""


def _try_decode_ascii_hex_stream(stream_body: bytes, max_bytes: int) -> bytes:
    end_of_data_index = stream_body.find(b">")
    bounded = stream_body if end_of_data_index == -1 else stream_body[:end_of_data_index]
    hex_chars = re.sub(rb"[\x00\t\n\x0c\r ]+", b"", bounded)[: max_bytes * 2]
    if len(hex_chars) % 2 == 1:
        hex_chars += b"0"
    try:
        return bytes.fromhex(hex_chars.decode("ascii"))[:max_bytes]
    except (ValueError, UnicodeDecodeError):
        return b""


def _try_decode_ascii85_stream(stream_body: bytes, max_bytes: int) -> bytes:
    cleaned = stream_body.strip()
    if not cleaned.endswith(b"~>"):
        cleaned = cleaned + b"~>"
    try:
        return base64.a85decode(cleaned, adobe=True, ignorechars=b" \t\n\r\x0c\x00")[:max_bytes]
    except ValueError:
        return b""


def _apply_stream_filter(stream_data: bytes, filter_name: bytes, max_bytes: int) -> bytes:
    if filter_name in (b"/FlateDecode", b"/Fl"):
        return _try_decompress_flate_stream(stream_data, max_bytes)
    if filter_name in (b"/ASCIIHexDecode", b"/AHx"):
        return _try_decode_ascii_hex_stream(stream_data, max_bytes)
    if filter_name in (b"/ASCII85Decode", b"/A85"):
        return _try_decode_ascii85_stream(stream_data, max_bytes)
    return b""


def _extract_stream_filters(header_window: bytes) -> tuple[bytes, ...]:
    if arr_match := _PDF_FILTER_ARRAY_RE.search(header_window):
        return tuple(_PDF_NAME_TOKEN_RE.findall(arr_match.group(1)))
    if single_match := _PDF_FILTER_SINGLE_RE.search(header_window):
        return (single_match.group(1),)
    return ()


def _decode_stream_with_header(header_window: bytes, stream_body: bytes, limit: int) -> bytes:
    filters = _extract_stream_filters(header_window)
    if filters:
        decoded = stream_body
        for filter_name in filters:
            decoded = _apply_stream_filter(decoded, filter_name, limit)
            if not decoded:
                return b""
        return decoded
    if b"/FlateDecode" in header_window or b"/ObjStm" in header_window:
        return _try_decompress_flate_stream(stream_body, limit)
    return b""


def _trim_stream_eol(stream_body: bytes) -> bytes:
    if stream_body.endswith(b"\r\n"):
        return stream_body[:-2]
    if stream_body.endswith(b"\n"):
        return stream_body[:-1]
    return stream_body


def _advance_non_stream_token(
    raw_bytes: bytes,
    match: re.Match[bytes],
    dict_stack: list[int],
    last_dict: tuple[int, int] | None,
) -> tuple[int, tuple[int, int] | None]:
    token = match.group(0)
    if token == b"%":
        end_m = _PDF_COMMENT_END_RE.search(raw_bytes, match.end())
        return (end_m.start() if end_m else len(raw_bytes)), last_dict
    if token == b"<<":
        dict_stack.append(match.start())
        return match.end(), last_dict
    if token == b">>":
        if dict_stack:
            dict_start_index = dict_stack.pop()
            if not dict_stack:
                return match.end(), (dict_start_index, match.end())
        return match.end(), last_dict
    return _skip_non_comment_token(raw_bytes, match, -1), last_dict


def _iter_pdf_streams(raw_bytes: bytes) -> Iterator[tuple[bytes, bytes]]:
    last_endstream = raw_bytes.rfind(b"endstream")
    if last_endstream == -1:
        return
    dict_stack: list[int] = []
    last_dict: tuple[int, int] | None = None
    prev_end = 0
    cursor = 0
    while match := _PDF_COMMENT_EVENT_RE.search(raw_bytes, cursor):
        token = match.group(0)
        if not token.startswith(b"stream"):
            cursor, last_dict = _advance_non_stream_token(raw_bytes, match, dict_stack, last_dict)
            continue
        if not _is_stream_keyword_boundary(raw_bytes, match.start()) or match.end() > last_endstream:
            cursor = match.end()
            continue
        end_index = raw_bytes.find(b"endstream", match.end())
        if last_dict is not None and last_dict[1] <= match.start() and last_dict[0] >= prev_end:
            header_start = max(last_dict[0], match.start() - _MAX_STREAM_DICT_BYTES)
        else:
            header_start = max(prev_end, match.start() - _STREAM_HEADER_LOOKBACK_BYTES)
        yield raw_bytes[header_start : match.start()], _trim_stream_eol(raw_bytes[match.end() : end_index])
        prev_end = end_index + len(b"endstream")
        cursor = prev_end
        last_dict = None
        dict_stack.clear()


def _scan_compressed_object_streams(raw_bytes: bytes, found_tags: set[str]) -> None:  # ---- 3
    """/ObjStm 및 /FlateDecode·/ASCIIHexDecode·/ASCII85Decode 스트림을 단일 패스로 해제해 위험 태그를 탐지한다."""
    remaining_budget = _MAX_TOTAL_DECODE_BYTES
    for header_bytes, stream_body in _iter_pdf_streams(raw_bytes):
        if remaining_budget <= 0 or len(found_tags) == len(DANGEROUS_PDF_TAGS):
            break
        header_window = _normalize_pdf_scan_bytes(header_bytes)
        limit = min(_MAX_STREAM_DECODE_BYTES, remaining_budget)
        decoded_stream = _decode_stream_with_header(header_window, stream_body, limit)
        if not decoded_stream:
            continue
        remaining_budget -= len(decoded_stream)
        _scan_normalized_buffer(decoded_stream, found_tags)


def inspect_pdf_bytes(path: PathLike) -> PdfByteInspection:  # ---- 4
    """로컬 PDF 바이트를 스캔해 불변 PdfByteInspection(%PDF- 헤더·%%EOF·위험 태그)을 반환한다."""
    pdf_path = Path(path)
    if not pdf_path.is_file():
        return PdfByteInspection(False, False, ())
    file_size = pdf_path.stat().st_size
    if file_size < _MIN_PDF_BYTE_SIZE:
        return PdfByteInspection(False, False, ())

    valid_header, valid_eof = check_pdf_framing(pdf_path)
    found_tags: set[str] = set()
    with pdf_path.open("rb") as pdf_stream:
        boundary_overlap = b""
        while chunk := pdf_stream.read(_TAG_SCAN_CHUNK_BYTES):
            combined = boundary_overlap + chunk
            _scan_normalized_buffer(combined, found_tags)
            boundary_overlap = combined[-_TAG_BOUNDARY_OVERLAP_BYTES:]
        if file_size <= _MAX_WHOLE_FILE_STREAM_SCAN_BYTES and len(found_tags) < len(DANGEROUS_PDF_TAGS):
            pdf_stream.seek(0)
            _scan_compressed_object_streams(pdf_stream.read(), found_tags)

    ordered_tags = tuple(label for _, label in DANGEROUS_PDF_TAGS if label in found_tags)
    return PdfByteInspection(valid_header, valid_eof, ordered_tags)


# ======== 노트 ========
# 1 위험 PDF 태그 패턴
#   설명: 자동 실행·스크립트·임베디드 악용 태그(/JavaScript, /JS, /Launch, /EmbeddedFiles, /RichMedia, /XFA)를 판별한다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 ISO 32000-1 주석 제거 선행 및 #XX 이스케이프 정규화
#   설명: 리터럴 문자열·16진 문자열·스트림 밖 % 주석을 공백으로 치환한 뒤 Name 토큰 #XX를 디코딩해 우회를 차단한다.
#   관련: ISO 32000-1 §7.2.2/§7.2.3/§7.3.5
# 3 /ObjStm 및 /FlateDecode 제한 해제 검사
#   설명: 압축 객체 스트림을 스트림당 8MiB·파일당 16MiB 상한 내에서 해제해 은닉 위험 태그를 탐지한다.
#   관련: CWE-693
# 4 청크 스캔과 확장 경계 겹침
#   설명: 1MiB 청크에 4KiB 겹침을 두어 청크 경계에 걸친 장문 공백·#XX 태그 절단을 방지한다.
