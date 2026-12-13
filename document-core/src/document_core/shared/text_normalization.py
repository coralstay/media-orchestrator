# ---
# title: text_normalization
# description: 유니코드 NFC 정규화·개행 통일·일반 러닝 헤더 판별·코드 행번호 제거 순수 텍스트 유틸리티
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] macOS(NFD)·Windows(CRLF)·리눅스(LF)에서 유입되는 문서 텍스트 차이를 코어 입구에서 정규화하고,
#   doctree의 코드 행번호·콜아웃 제거 로직을 개인 전자책 워터마크 없이 일반화해 공개 저장소에 안전하게 이식한다.
# [동작] normalize_nfc, normalize_line_endings, is_running_header_or_footer, strip_code_line_numbers 순수 함수를 제공한다.
# [확인] document-core/tests/test_document_core_pipeline.py 단위 테스트로 검증한다.
# [한계] 도메인 특화 워터마크 제거는 호출부가 정규식을 주입해야 하며 기본 함수에는 포함하지 않는다.
"""유니코드 NFC 정규화, 개행 통일, 일반 러닝 헤더 판별 및 코드 행번호 제거 유틸리티."""
from __future__ import annotations

import re
import unicodedata
from typing import Final

__all__ = [
    "is_running_header_or_footer",
    "normalize_line_endings",
    "normalize_nfc",
    "strip_code_line_numbers",
]

_GENERIC_RUNNING_HEADER_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:\d{1,4}|\d{1,4}\s+(?:PART\b|CHAPTER\b|\d+\s*[장부편절])|(?:PART|CHAPTER)\s+\d+\b.*)$",
    re.IGNORECASE,
)
_CODE_SPACE_LINE_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^\s*0?\d{1,3}[ \t]+(?=\S)")
_CODE_PIPE_LINE_NUM_RE: Final[re.Pattern[str]] = re.compile(r"^\s*\d{1,3}\s*[|│]\s?")
_CIRCLED_CALLOUT_RE: Final[re.Pattern[str]] = re.compile(r"[ \t]*[❶❷❸❹❺❻❼❽❾❿①②③④⑤⑥⑦⑧⑨⑩]+[ \t]*$")


def normalize_nfc(text: str) -> str:
    """NFD 자모 분리 문자열을 표준 NFC 완성형 유니코드로 정규화한다."""
    return unicodedata.normalize("NFC", text)


def normalize_line_endings(text: str) -> str:
    """CRLF/CR 개행을 단일 LF로 통일한다."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def is_running_header_or_footer(line: str, line_index: int, total_lines: int) -> bool:
    """페이지 첫 2줄 또는 마지막 2줄의 단순 쪽번호·장 제목 러닝 헤더/푸터 여부를 판별한다."""
    if 1 < line_index < total_lines - 2:
        return False
    stripped = line.strip()
    if not stripped or len(stripped) > 65:
        return False
    return bool(_GENERIC_RUNNING_HEADER_RE.match(stripped))


def _has_space_numbered_block(non_empty: list[str]) -> bool:
    if len(non_empty) < 2 or not re.match(r"^\s*0?1[ \t]+\S", non_empty[0]):
        return False
    matches = sum(1 for line in non_empty if _CODE_SPACE_LINE_NUM_RE.match(line))
    return matches >= max(2, int(len(non_empty) * 0.7))


def strip_code_line_numbers(code: str) -> str:  # ---- 1
    """코드 블록 앞쪽의 인쇄 행 번호 접두어와 줄 끝 원문자 콜아웃(❶~❿)을 제거한다."""
    raw_lines = normalize_line_endings(code).splitlines()
    non_empty = [line for line in raw_lines if line.strip()]
    if not non_empty:
        return code

    pipe_matches = sum(1 for line in non_empty if _CODE_PIPE_LINE_NUM_RE.match(line))
    use_pipe = pipe_matches >= max(2, int(len(non_empty) * 0.7))
    use_space = not use_pipe and _has_space_numbered_block(non_empty)

    cleaned: list[str] = []
    for line in raw_lines:
        processed = line
        if use_pipe:
            processed = _CODE_PIPE_LINE_NUM_RE.sub("", processed, count=1)
        elif use_space:
            processed = _CODE_SPACE_LINE_NUM_RE.sub("", processed, count=1)
        processed = _CIRCLED_CALLOUT_RE.sub("", processed)
        cleaned.append(processed.rstrip())
    return "\n".join(cleaned)


# ======== 노트 ========
# 1 인쇄 코드 행 번호 안전 제거
#   설명: 전체 비공백 줄의 70% 이상이 행 번호 패턴과 일치할 때만 접두어를 벗겨 일반 숫자 상수 오삭제를 막는다.
#   관련: THIRD_PARTY_NOTICES.md
