# ---
# title: lexical_diff
# description: Stage 1-B 평문 정제, Stage 2 마크다운 역변환 및 어휘·숫자 보존율(Recall/Precision) 검증기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 2단계 비전 언어 모델 구조화 시 원문 어휘·숫자 누락이나 지어낸 텍스트(환각)를 기계적으로 차단하기 위해
#   coralstay/doctree@dd5ffdc(src/doctree/pipeline/lexical_diff.py)를 적응 도입한다.
#   공개 저장소 이식 시 개인 전자책 워터마크 정규식은 제거하고 선택적 노이즈 필터 파라미터로 일반화했다.
# [동작] 입력: .vlm.txt 원문 및 .md 마크다운 후보 → 처리: 평문 정제·도해 블록 분리·멀티셋 재현율/정밀도 계산
#   → 출력: LexicalDiffReport 또는 정제된 평문 문자열.
# [확인] document-core/tests 단위 테스트로 보존 합격·누락 불합격·환각 불합격을 검증한다.
# [한계] 어휘 보존 검증은 토큰 멀티셋(Counter) 기준이며 단어 순서 검증은 verify_rules R4에 위임한다.
"""Stage 1-B 평문 정제, 마크다운 역변환 및 Stage 2 어휘·숫자 보존율 검증기."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Final

__all__ = [
    "FIG_SKIP_FIELD_RE",
    "FORBIDDEN_TRANSLATION_RE",
    "LATEX_CMD_RE",
    "TRANSLATION_FIRST_LINE_RE",
    "LexicalDiffReport",
    "markdown_to_plain_vlm_text",
    "sanitize_stage1b_plain_text",
    "strip_outer_fence",
    "verify_lexical_preservation",
]

FIG_SKIP_FIELD_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:type|summary|description|유형|설명|dot)\s*:", re.IGNORECASE
)
LATEX_CMD_RE: Final[re.Pattern[str]] = re.compile(
    r"\\(?:begin|end)\{[^}]+\}|\\(?:left|right|text|mathrm|mathbf|mathit|mathbb|operatorname|"
    r"frac|sqrt|sum|prod|int|cdot|times|qquad|quad|displaystyle|textstyle|scriptstyle)\b"
)
TRANSLATION_FIRST_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^#\s*\[?(?:Python|파이썬|R\s*->\s*Python)\s*변환", re.IGNORECASE
)
FORBIDDEN_TRANSLATION_RE: Final[re.Pattern[str]] = re.compile(
    r"#\s*\[?(?:Python|파이썬|R\s*->\s*Python)\s*변환\s*코드\]?", re.IGNORECASE
)
_FENCE_LINE_ONLY_RE: Final[re.Pattern[str]] = re.compile(r"^\s*```[A-Za-z0-9_+-]*\s*$")
_MD_TABLE_SEP_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-*:?\s*\|?\s*$")
_SUP_SUB_TAG_RE: Final[re.Pattern[str]] = re.compile(r"</?(?:sup|sub)\b[^>]*>", re.IGNORECASE)
_MD_HEADING_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(\s*)#{1,6}\s+(?=\S)")
_FIGURE_MARKER_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*\[\s*그림\s*\]\s*", re.MULTILINE)
_LEXICAL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"\d+(?:\.\d+)?|[A-Za-z_][A-Za-z0-9_]*|[가-힣]+")
_NUMERIC_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"^\d+(?:\.\d+)?$")
_HTML_LAYOUT_TAG_RE: Final[re.Pattern[str]] = re.compile(
    r"</?(?:table|tr|th|td|br|sup|sub|thead|tbody)[^>]*>", re.IGNORECASE
)
_FIGURE_FENCE_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"```(?:figure|mermaid)\s*\n(.*?)```", re.DOTALL | re.IGNORECASE
)
_FIGURE_META_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:caption|labels|data|x_axis|y_axis|legend)\s*:", re.IGNORECASE
)
_UNWRAP_KEY_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(caption|x_axis|y_axis|legend|labels|data)\s*:\s*(.*)$", re.IGNORECASE
)


@dataclass(slots=True)
class LexicalDiffReport:
    """Stage 1-B(`.vlm.txt`) 대비 Stage 2(`.md`)의 어휘·숫자 보존율 검증 결과."""

    passed: bool
    token_recall: float
    numeric_recall: float
    non_figure_precision: float
    missing_tokens: list[str] = field(default_factory=list)
    invented_tokens: list[str] = field(default_factory=list)
    has_forbidden_translation: bool = False


def _has_balanced_inner_fences(inner_markdown: str) -> bool:
    is_open = False
    for line in inner_markdown.splitlines():
        if not re.match(r"^\s*```", line):
            continue
        stripped = line.strip()
        if not is_open:
            if stripped == "```":
                return False
            is_open = True
        elif stripped == "```":
            is_open = False
    return True


def strip_outer_fence(text: str) -> str:
    """모델 응답 전체를 감싼 ```markdown ... ``` 바깥 펜스 및 말미 잉여 ``` 줄을 제거한다."""
    fence_match = re.fullmatch(r"\s*```(?:markdown|md)\s*\n(.*)\n```\s*", text, re.DOTALL | re.IGNORECASE)
    if fence_match and _has_balanced_inner_fences(fence_match.group(1)):
        text = fence_match.group(1)

    fence_lines = re.findall(r"^\s*```", text, re.MULTILINE)
    if len(fence_lines) >= 3 and (len(fence_lines) % 2) == 1:
        stripped = text.rstrip()
        if re.search(r"\n\s*```$", stripped):
            return re.sub(r"\n\s*```$", "", stripped)
    return text


def sanitize_stage1b_plain_text(raw_text: str) -> str:  # ---- 1
    """Stage 1-B 모델 응답에서 우발적 마크다운 펜스·구분선·HTML 태그만 걷어내고 원문을 보존한다."""
    raw_lines = strip_outer_fence(raw_text).splitlines()
    has_md_sep = any(_MD_TABLE_SEP_LINE_RE.match(ln) for ln in raw_lines)
    cleaned: list[str] = []
    for line in raw_lines:
        if _FENCE_LINE_ONLY_RE.match(line) or _MD_TABLE_SEP_LINE_RE.match(line):
            continue
        processed = _SUP_SUB_TAG_RE.sub(" ", line)
        if not processed.startswith("    "):
            processed = re.sub(r"  +(?=[가-힣])", " ", processed)
        processed = _MD_HEADING_PREFIX_RE.sub(r"\1", processed)
        stripped_p = processed.strip()
        if has_md_sep and stripped_p.startswith("|") and stripped_p.endswith("|") and "|" in stripped_p[1:-1]:
            processed = "\t".join(cell.strip() for cell in stripped_p[1:-1].split("|"))
        cleaned.append(processed.rstrip(" "))
    return "\n".join(cleaned).strip()


def _extract_lexical_tokens(text: str) -> list[str]:
    cleaned = _FIGURE_MARKER_LINE_RE.sub("", text)
    cleaned = _HTML_LAYOUT_TAG_RE.sub(" ", cleaned)
    cleaned = LATEX_CMD_RE.sub(" ", cleaned)
    cleaned = re.sub(r"^\s*```[A-Za-z0-9_+-]*\s*$", " ", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-*:?\s*\|?\s*$", " ", cleaned, flags=re.MULTILINE)
    return [tok.lower() for tok in _LEXICAL_TOKEN_RE.findall(cleaned)]


def _merge_wrapped_hangul(text: str, reference: str) -> str:
    ref_words = set(re.findall(r"[가-힣]{2,}", reference))
    return re.sub(
        r"([가-힣]+)\n([가-힣]+)",
        lambda m: (m.group(1) + m.group(2)) if (m.group(1) + m.group(2)) in ref_words else m.group(0),
        text,
    )


def _keep_figure_literals(match: re.Match[str]) -> str:
    kept = [
        _FIGURE_META_KEY_RE.sub("", line)
        for line in match.group(1).splitlines()
        if not FIG_SKIP_FIELD_RE.match(line)
    ]
    return "\n".join(kept)


def _multiset_recall(target_counts: Counter[str], cand_counts: Counter[str], total: int) -> float:
    if total <= 0:
        return 1.0
    return sum(min(count, cand_counts[token]) for token, count in target_counts.items()) / total


def _compute_prose_precision(src_vocab: set[str], md_prose_tokens: list[str]) -> tuple[float, list[str]]:
    if not md_prose_tokens:
        return 1.0, []
    valid = sum(1 for token in md_prose_tokens if token in src_vocab)
    invented = list(dict.fromkeys(token for token in md_prose_tokens if token not in src_vocab))[:12]
    return valid / len(md_prose_tokens), invented


def verify_lexical_preservation(vlm_txt: str, candidate_md: str) -> LexicalDiffReport:  # ---- 2
    """`.vlm.txt` 대비 `.md`의 어휘 재현율(Recall)과 비도해 영역 정밀도(Precision)를 검증한다."""
    forbidden = bool(FORBIDDEN_TRANSLATION_RE.search(candidate_md))
    md_recall = _FIGURE_FENCE_BLOCK_RE.sub(_keep_figure_literals, candidate_md)
    md_prose = _FIGURE_FENCE_BLOCK_RE.sub(" ", candidate_md)
    src_tokens = _extract_lexical_tokens(_merge_wrapped_hangul(vlm_txt, md_recall))
    md_tokens = _extract_lexical_tokens(_merge_wrapped_hangul(md_recall, vlm_txt))
    md_prose_tokens = _extract_lexical_tokens(_merge_wrapped_hangul(md_prose, vlm_txt))
    if not src_tokens:
        return LexicalDiffReport(not forbidden, 1.0, 1.0, 1.0, has_forbidden_translation=forbidden)

    src_counts, md_counts = Counter(src_tokens), Counter(md_tokens)
    token_recall = _multiset_recall(src_counts, md_counts, len(src_tokens))
    num_tokens = [token for token in src_tokens if _NUMERIC_TOKEN_RE.match(token)]
    numeric_recall = _multiset_recall(Counter(num_tokens), md_counts, len(num_tokens))
    missing = [token for token, count in src_counts.items() if md_counts[token] < count][:12]
    precision, invented = _compute_prose_precision(set(src_counts), md_prose_tokens)
    passed = not forbidden and token_recall >= 0.975 and numeric_recall >= 0.985 and precision >= 0.965
    return LexicalDiffReport(
        passed,
        round(token_recall, 4),
        round(numeric_recall, 4),
        round(precision, 4),
        missing,
        invented,
        forbidden,
    )


def _unwrap_figure_line(raw_line: str, out_lines: list[str]) -> None:
    if FIG_SKIP_FIELD_RE.match(raw_line):
        return
    key_match = _UNWRAP_KEY_RE.match(raw_line)
    if not key_match:
        if raw_line.strip():
            out_lines.append(raw_line.rstrip())
        return
    field_value = key_match.group(2).strip()
    if not field_value or field_value in {"-", "없음", "생략", "N/A"}:
        return
    if key_match.group(1).lower() == "caption":
        out_lines[0] = f"[그림] {field_value.strip('[]').strip()}"
    else:
        out_lines.append(field_value)


def _unwrap_figure_block(match: re.Match[str]) -> str:
    out_lines = ["[그림]"]
    for raw_line in match.group(1).splitlines():
        _unwrap_figure_line(raw_line, out_lines)
    return "\n" + "\n".join(out_lines) + "\n"


def _md_prose_or_table_to_plain(line: str, noise_pattern: re.Pattern[str] | None) -> str | None:
    if line.strip() in {"$$", "---", "***", "___"} or _MD_TABLE_SEP_LINE_RE.match(line):
        return None
    row = re.sub(r"<br\s*/?>", " ", _SUP_SUB_TAG_RE.sub(" ", line), flags=re.IGNORECASE)
    row = re.sub(r"\*\*(.+?)\*\*", r"\1", row)
    row = re.sub(r"`([^`\n]+)`", r"\1", row)
    if row.strip().startswith("|") and row.strip().endswith("|") and "|" in row.strip()[1:-1]:
        row = "\t".join(cell.strip() for cell in row.strip()[1:-1].split("|"))
    else:
        row = _MD_HEADING_PREFIX_RE.sub(r"\1", re.sub(r"^\s*(?:>\s*)+", "", row))
        if row.strip().startswith("$$"):
            row = re.sub(r"^\$\$(.+)\$\$$", r"\1", row.strip())
    if noise_pattern is not None and noise_pattern.search(row):
        return None
    return row.rstrip(" ")


def _strip_translation_python_blocks(md_text: str) -> str:
    def _drop_if_translation(match: re.Match[str]) -> str:
        first_line = match.group(1).lstrip()
        return "" if TRANSLATION_FIRST_LINE_RE.match(first_line) else match.group(0)

    return re.sub(
        r"```python[^\n]*\n([^\n]*)\n.*?```\n?",
        _drop_if_translation,
        md_text,
        flags=re.DOTALL | re.IGNORECASE,
    )


def markdown_to_plain_vlm_text(
    md_text: str,
    *,
    noise_pattern: re.Pattern[str] | None = None,
) -> str:
    """마크다운 문서에서 서식만 역제거해 평문 정본(`.vlm.txt`) 형태로 복원한다."""
    cleaned = _strip_translation_python_blocks(md_text)
    cleaned = _FIGURE_FENCE_BLOCK_RE.sub(_unwrap_figure_block, cleaned)
    out_lines: list[str] = []
    in_fence = False
    for line in cleaned.splitlines():
        if _FENCE_LINE_ONLY_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            if noise_pattern is None or not noise_pattern.search(line):
                out_lines.append(line.rstrip(" "))
            continue
        plain_row = _md_prose_or_table_to_plain(line, noise_pattern)
        if plain_row is not None:
            out_lines.append(plain_row)
    return "\n".join(out_lines).strip()


# ======== 노트 ========
# 1 Stage 1-B 평문 정제
#   설명: 우발적 마크다운 펜스·구분선·HTML 태그만 제거하고 원문 토큰과 탭 표 구조는 손실 없이 보존한다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 어휘·숫자 보존율 검증
#   설명: 토큰 재현율(>=0.975)·숫자 재현율(>=0.985)·비도해 정밀도(>=0.965)를 멀티셋 기준으로 판정한다.
