# ---
# title: vlm_prompts
# description: Stage 1-B / Stage 2 비전 언어 모델 프롬프트 템플릿 및 1차 전사본 vs 추출 텍스트 불일치 추출기
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 2단 비전 언어 모델 파이프라인의 프롬프트 규약과 블록 위험도 기반 광학 혼동 불일치 추출기를
#   coralstay/doctree@dd5ffdc(src/doctree/pipeline/vlm_prompts.py)에서 적응 도입한다.
#   공개 저장소 이식 시 macOS Apple Vision 및 특정 서점 워터마크 문구를 중립 표현으로 일반화했다.
# [동작] Stage 1-B/Stage 2 프롬프트 상수, detect_optical_confusion, extract_disagreements, format_disagreements를 제공한다.
# [확인] document-core/tests 단위 테스트로 불일치 추출과 프롬프트 포맷팅을 검증한다.
# [한계] 프롬프트 문자열은 한국어·영어 혼용 기술·업무 문서에 최적화되어 있다.
"""2단 비전 언어 모델 프롬프트 템플릿 및 블록 인지형 불일치 추출기."""
from __future__ import annotations

import difflib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

from document_core.quality.lexical_diff import (
    FIG_SKIP_FIELD_RE,
    LATEX_CMD_RE,
    TRANSLATION_FIRST_LINE_RE,
    strip_outer_fence,
)
from document_core.shared.text_normalization import strip_code_line_numbers

__all__ = [
    "CLASSIFY_PROMPT",
    "ELEMENT_NAMES",
    "FIG_LITERAL_FIELD_RE",
    "FIG_SKIP_FIELD_RE",
    "HINT_STYLES",
    "HINT_SUFFIX",
    "HINT_SUFFIX_NEUTRAL",
    "LATEX_CMD_RE",
    "SELF_CORRECT_PROMPT",
    "STAGE1B_ESCALATION_PROMPT",
    "STAGE1B_SELF_CORRECT_PROMPT",
    "STAGE1B_TRANSCRIBE_PROMPT",
    "STAGE2_SELF_CORRECT_PROMPT",
    "STAGE2_STRUCTURE_TEXT_PROMPT",
    "STAGE2_VISUAL_SUPPLEMENT_NOTE",
    "TRANSCRIBE_PROMPT",
    "TRANSLATION_FIRST_LINE_RE",
    "VERIFY_PROMPT",
    "Disagreement",
    "detect_optical_confusion",
    "extract_disagreements",
    "format_disagreements",
    "parse_elements",
    "strip_outer_fence",
]

ELEMENT_NAMES: Final[tuple[str, ...]] = (
    "text",
    "code",
    "formula",
    "table",
    "figure",
    "graphic",
    "chart",
    "graph",
)

TRANSCRIBE_PROMPT: Final[str] = """당신은 기술·업무·공학 문서를 디지털화하는 전사 전문가입니다.
주어진 문서 페이지 이미지를 GitHub Flavored Markdown으로 빠짐없이, 지어내지 말고 전사하세요.

규칙
1. 글: 본문·제목 계층(#, ##)·캡션·각주를 원문 그대로. 요약·의역 금지. 쪽번호/머리글은 제외.
2. 코드: 대상 언어 코드 블록(들여쓰기 보존). 줄번호 접두어(1:, 02:)와 프롬프트(In [1]:)는 제거.
3. 수식: 인라인 $...$, 블록 $$...$$ (LaTeX).
4. 표: 마크다운 표(| a | b |, |---|---|). 병합 셀은 값을 반복해 채운다.
5. 그림·차트·그래프: 읽을 수 있는 모든 텍스트와 수치를 ```figure 블록으로 기술한다.
6. 배경 워터마크·스탬프 제외. 서두·맺음말·설명 금지."""

HINT_SUFFIX: Final[str] = """

[참고: 1차 텍스트 추출 결과 — 글자 판독 힌트로만 사용하고, 레이아웃·구조·오탈자는 이미지를 기준으로 바로잡을 것]
{hint}"""

HINT_SUFFIX_NEUTRAL: Final[str] = """

[참고 텍스트]
{hint}"""

HINT_STYLES: Final[MappingProxyType[str, str]] = MappingProxyType(
    {"strict": HINT_SUFFIX, "neutral": HINT_SUFFIX_NEUTRAL}
)

VERIFY_PROMPT: Final[str] = """당신은 문서 전사의 2차 검수 전문가입니다.
[1차 전사본]과 [1차 전사본 vs 1차 추출 불일치 구간]을 첨부 이미지와 대조해 바로잡고 완성된 마크다운 본문만 출력하세요.

[1차 전사본]
{draft}

[불일치 구간 ({count}건)]
{disagreements}"""

CLASSIFY_PROMPT: Final[str] = """이 문서 페이지 이미지에 포함된 요소를 모두 고르세요.
요소: text, code, formula, table, figure, graphic, chart, graph.
JSON 으로만 답하세요: {"elements": ["text", ...]}"""

SELF_CORRECT_PROMPT: Final[str] = """앞서 생성한 마크다운 전사본이 자동 검증 규칙에서 불합격했습니다.
아래 진단 사유와 이미지를 대조해 국소 교정한 완전한 최종 마크다운 본문 전체만 출력하세요.

[불합격한 자동 검증 규칙 및 진단 사유]
{failed_rules}

[이전 전사본]
{draft}"""

STAGE1B_TRANSCRIBE_PROMPT: Final[str] = """당신은 문서의 1단계 순수 원문 전사 전문가입니다.
주어진 페이지 이미지를 읽고 마크다운 꾸밈 기호 없이 인쇄된 글자·숫자·기호·들여쓰기만 빠짐없이 평문으로 전사하세요.

절대 규칙
1. 마크다운 서식 금지: `#`, ``` 코드펜스, `|---|`, `**`, HTML 태그를 절대 쓰지 마세요.
2. 지어내기·번역 금지: 요약·의역·생략을 절대 하지 마세요.
3. 코드 줄: 인쇄된 들여쓰기와 연산자를 보존하고 줄번호 접두어는 제거하세요.
4. 표: 파이프(`|`) 대신 각 행을 탭(`\\t`)으로 구분해 한 줄씩 적으세요.
5. 수식: 2차원 수식은 최소 LaTeX 기호로 적으세요.
6. 그림·차트: 시각 영역마다 `[그림] <인쇄된 캡션>` 또는 `[그림]` 표지 줄로 시작하고 읽히는 글자만 나열하세요.
7. 노이즈 제외: 상·하단 쪽번호·머리글 및 배경 워터마크는 제외하고 순수 평문 본문만 출력하세요."""

STAGE1B_SELF_CORRECT_PROMPT: Final[str] = """앞서 작성한 평문 전사본(.vlm.txt)이 지각 검증 게이트(Gate 1: R1~R5)에서 불합격했습니다.
첨부 이미지를 다시 확인해 불합격 원인만 바로잡고 마크다운 기호 없는 완전한 순수 평문 전체만 출력하세요.

[불합격한 지각 검증 규칙 및 진단 사유]
{failed_rules}

[이전 평문 전사본]
{draft}"""

STAGE1B_ESCALATION_PROMPT: Final[str] = """2단계 구조화 과정에서 아래 구간의 원문 기호 또는 들여쓰기 오독이 감지되어 1차 평문 재검독이 요청되었습니다.
첨부 이미지에서 실제 인쇄 모양을 확인해 고친 뒤 마크다운 기호 없는 수정된 평문 전체만 출력하세요.

[역추적 진단 사유 및 의심 구간]
{escalation_detail}

[현재 평문 전사본 (.vlm.txt)]
{draft}"""

STAGE2_STRUCTURE_TEXT_PROMPT: Final[str] = """당신은 검증 완료된 원문 평문 정본(`.vlm.txt`)에 GitHub Flavored Markdown 구조만 입히는 2단계 문서 구조화 파서입니다.

불변 계약
1. 원문 글자 100% 보존: 아래 정본의 본문·코드·수식·표 토큰을 단 한 글자도 바꾸거나 생략·추가하지 마세요.
2. 제목 계층(`#`, `##`, `###`) 및 코드 블록(```<lang> / ```text)을 분리하세요.
3. 탭(`\\t`) 구분 표 행을 직사각형 마크다운 표로 변환하세요.
4. 수식은 `$...$` / `$$...$$`, `[그림]` 구간만 ```figure 블록으로 감싸고 서두·맺음말 없이 마크다운 본문만 출력하세요.

[전처리 정본 (.vlm.txt)]
{vlm_txt}"""

STAGE2_VISUAL_SUPPLEMENT_NOTE: Final[str] = """

[선택적 페이지 이미지 보조 참조 지시]
아래 구간에서 시각 구조 모호성({trigger_summary})이 감지되어 페이지 이미지를 함께 첨부했습니다.
이미지는 제목 계층·표 병합 경계·도해 연결 방향·다줄 수식 묶음 확인 용도로만 참조하고 원문 토큰은 변조하지 마세요."""

STAGE2_SELF_CORRECT_PROMPT: Final[str] = """앞서 생성한 2단계 `.md` 문서가 구조 검증 게이트(Gate 2)에서 불합격했습니다.
아래 진단 사유와 원문 평문 정본(`.vlm.txt`)을 기준으로 구조만 국소 교정한 최종 마크다운 본문 전체만 출력하세요.

[Gate 2 진단 사유]
{failed_rules}

[기준 원문 평문 정본 (.vlm.txt)]
{vlm_txt}

[이전 마크다운 초안 (.md)]
{draft}"""

_FENCE_LINE: Final[re.Pattern[str]] = re.compile(r"^\s*```[^\n`]*$")
_TABLE_SEP: Final[re.Pattern[str]] = re.compile(r"^\s*\|[\s:|-]+\|\s*$")
FIG_LITERAL_FIELD_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:caption|labels|x_axis|y_axis|legend|data)\s*:\s*(.*)$", re.IGNORECASE
)
_MD_LINE_PREFIX: Final[re.Pattern[str]] = re.compile(r"^\s*(?:#{1,6}\s+|[-*+]\s+)")
_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"\d+(?:\.\d+)*|[A-Za-z_][A-Za-z0-9_]*|[가-힣]+|[=()\[\]{}:;,.<>+\-*/%&|^~!=?'\"\\]+"
)
_MEANINGFUL_SYMBOL_RE: Final[re.Pattern[str]] = re.compile(r"[=+\-*/<>!&|^%~:;()\[\]{},.]")
_OP_CONFUSION_CHARS: Final[frozenset[str]] = frozenset({"]", ")", "[", "(", ":", ";", "=", "-"})
_PLACEHOLDER_VALUES: Final[frozenset[str]] = frozenset({"생략", "없음", "none", "-", "n/a"})
_BLOCK_RISK_WEIGHTS: Final[MappingProxyType[str, float]] = MappingProxyType(
    {"code": 3.5, "formula": 3.0, "table": 2.5, "figure": 2.0, "prose": 1.0}
)


@dataclass(slots=True)
class Disagreement:
    """1차 전사본과 추출 텍스트 사이의 단일 토큰 구간 불일치 정보."""

    kind: str
    vlm_span: str
    ocr_span: str
    vlm_context: str
    ocr_context: str
    block_type: str = "prose"
    priority_score: float = 0.0
    confusion_hint: str = ""


@dataclass(slots=True)
class _MdStripState:
    typed_lines: list[tuple[str, str]] = field(default_factory=list)
    in_code_fence: bool = False
    in_figure_block: bool = False
    in_python_translation: bool = False
    is_first_fence_line: bool = False
    keep_figure_multiline: bool = False
    in_math_block: bool = False


def _is_alpha_homoglyph(vlm_token: str, ocr_token: str) -> str:
    if not (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", vlm_token) and re.fullmatch(r"[A-Za-z0-9_]+", ocr_token)):
        return ""
    vlm_homoglyph = vlm_token.lower().replace("m", "rn")
    ocr_homoglyph = ocr_token.lower().replace("m", "rn")
    if vlm_homoglyph == ocr_homoglyph or vlm_token.replace("l", "1") == ocr_token.replace("l", "1"):
        return "영문 호모글리프 혼동 주의 (m↔rn, l↔1, o↔0)"
    return "영문 식별자 철자 혼동" if abs(len(vlm_token) - len(ocr_token)) <= 1 else ""


def _is_hangul_single_syllable_diff(vlm_token: str, ocr_token: str) -> str:
    if not (
        re.fullmatch(r"[가-힣]+", vlm_token)
        and re.fullmatch(r"[가-힣]+", ocr_token)
        and len(vlm_token) == len(ocr_token)
    ):
        return ""
    diffs = sum(1 for vc, oc in zip(vlm_token, ocr_token, strict=True) if vc != oc)
    return "한글 단일 음절 광학 혼동 주의" if diffs == 1 else ""


def detect_optical_confusion(v_span: str, o_span: str) -> str:
    """전사 스팬과 추출 스팬 간의 전형적인 광학 문자 혼동 패턴을 식별한다."""
    vlm_token, ocr_token = v_span.strip(), o_span.strip()
    if not vlm_token or not ocr_token or vlm_token == ocr_token:
        return ""
    if re.fullmatch(r"\d+(?:\.\d+)?", vlm_token) and re.fullmatch(r"\d+(?:\.\d+)?", ocr_token):
        return "숫자 광학 혼동 주의 (0↔8, 1↔7, 5↔6)"
    if (
        (vlm_token in _OP_CONFUSION_CHARS or ocr_token in _OP_CONFUSION_CHARS)
        and len(vlm_token) <= 2
        and len(ocr_token) <= 2
    ):
        return "코드 기호/연산자 혼동 주의 (]↔1, :↔;, =↔-)"
    return _is_alpha_homoglyph(vlm_token, ocr_token) or _is_hangul_single_syllable_diff(vlm_token, ocr_token)


def _handle_figure_line(raw_line: str, state: _MdStripState) -> None:
    if FIG_SKIP_FIELD_RE.match(raw_line):
        state.keep_figure_multiline = False
        return
    lit = FIG_LITERAL_FIELD_RE.match(raw_line)
    if lit:
        field_value = lit.group(1).strip()
        state.keep_figure_multiline = True
        if field_value and field_value.lower() not in _PLACEHOLDER_VALUES and not field_value.startswith("<"):
            state.typed_lines.append(("figure", field_value))
        return
    if state.keep_figure_multiline and raw_line.startswith(("  ", "\t", "- ")):
        item = re.sub(r"^\s*[-*]\s*", "", raw_line).strip()
        if item and item.lower() not in _PLACEHOLDER_VALUES:
            state.typed_lines.append(("figure", item))


def _handle_code_line(raw_line: str, state: _MdStripState) -> None:
    if state.is_first_fence_line and raw_line.strip():
        state.is_first_fence_line = False
        if TRANSLATION_FIRST_LINE_RE.match(raw_line.strip()):
            state.in_python_translation = True
    if not state.in_python_translation:
        state.typed_lines.append(("code", strip_code_line_numbers(raw_line)))


def _strip_prose_line(raw_line: str) -> str:
    cleaned = _MD_LINE_PREFIX.sub("", raw_line)
    cleaned = LATEX_CMD_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("$$", " ").replace("$", " ").replace("`", "")
    cleaned = re.sub(r"(?<!\w)(\*\*|__)(?!\w)", "", cleaned)
    return cleaned.replace("|", " ")


def _handle_prose_or_table_line(raw_line: str, state: _MdStripState) -> None:
    if _TABLE_SEP.match(raw_line):
        return
    stripped = raw_line.strip()
    if "$$" in raw_line:
        state.in_math_block = not state.in_math_block
    if stripped.startswith("|") and stripped.endswith("|"):
        block_type = "table"
    elif state.in_math_block or "$" in raw_line:
        block_type = "formula"
    else:
        block_type = "prose"
    state.typed_lines.append((block_type, _strip_prose_line(raw_line)))


def _process_strip_line(raw_line: str, state: _MdStripState) -> None:
    if _FENCE_LINE.match(raw_line):
        tag = raw_line.strip()[3:].strip().lower()
        state.in_code_fence = not state.in_code_fence
        state.in_figure_block = state.in_code_fence and tag in {"figure", "mermaid"}
        state.in_python_translation = False
        state.is_first_fence_line = state.in_code_fence
        state.keep_figure_multiline = False
        return
    if state.in_figure_block:
        _handle_figure_line(raw_line, state)
    elif state.in_code_fence:
        _handle_code_line(raw_line, state)
    else:
        _handle_prose_or_table_line(raw_line, state)


def _tokenize_md_with_block_types(md: str) -> tuple[list[str], list[str]]:
    state = _MdStripState()
    for raw_line in md.splitlines():
        _process_strip_line(raw_line, state)
    tokens: list[str] = []
    block_types: list[str] = []
    for block_type, line_text in state.typed_lines:
        for token in _TOKEN_RE.findall(line_text):
            tokens.append(token)
            block_types.append(block_type)
    return tokens, block_types


def _score_disagreement(disagreement: Disagreement) -> float:
    weight = _BLOCK_RISK_WEIGHTS.get(disagreement.block_type, 1.0)
    combined = f"{disagreement.vlm_span} {disagreement.ocr_span}"
    if re.search(r"\d", combined):
        weight += 1.2
    if _MEANINGFUL_SYMBOL_RE.search(combined):
        weight += 1.0
    if disagreement.confusion_hint:
        weight += 1.5
    return round(weight, 3)


def _build_disagreement_for_opcode(
    opcode: str,
    spans: tuple[str, str, str, str],
    block_type: str,
) -> tuple[str, Disagreement] | None:
    v_span, o_span, vlm_context, ocr_context = spans
    if opcode == "replace":
        if v_span.replace(" ", "") == o_span.replace(" ", "") and (
            re.findall(r"[A-Za-z0-9_가-힣]+", v_span) == re.findall(r"[A-Za-z0-9_가-힣]+", o_span)
        ):
            return None
        disagreement = Disagreement(
            "replace",
            v_span[:120],
            o_span[:120],
            vlm_context[:180],
            ocr_context[:180],
            block_type,
            0.0,
            detect_optical_confusion(v_span, o_span),
        )
    elif opcode == "insert":
        disagreement = Disagreement("ocr_only", "", o_span[:120], vlm_context[:180], ocr_context[:180], block_type)
    else:
        disagreement = Disagreement("vlm_only", v_span[:120], "", vlm_context[:180], ocr_context[:180], block_type)
    disagreement.priority_score = _score_disagreement(disagreement)
    return disagreement.kind, disagreement


def _select_top_disagreements(
    by_kind: dict[str, list[tuple[int, Disagreement]]],
    max_items: int,
) -> list[Disagreement]:
    for items in by_kind.values():
        items.sort(key=lambda pair: (-pair[1].priority_score, pair[0]))
    replace_quota = max(1, int(max_items * 0.6))
    ocr_only_quota = max(1, int(max_items * 0.2))
    vlm_only_quota = max(1, max_items - replace_quota - ocr_only_quota)
    selected = [
        *by_kind["replace"][:replace_quota],
        *by_kind["ocr_only"][:ocr_only_quota],
        *by_kind["vlm_only"][:vlm_only_quota],
    ]
    if len(selected) < max_items:
        used = {order for order, _ in selected}
        leftovers = sorted(
            (pair for kind in ("replace", "ocr_only", "vlm_only") for pair in by_kind[kind] if pair[0] not in used),
            key=lambda pair: (-pair[1].priority_score, pair[0]),
        )
        selected.extend(leftovers[: max_items - len(selected)])
    selected.sort(key=lambda pair: pair[0])
    return [disagreement for _, disagreement in selected[:max_items]]


def extract_disagreements(vlm_md: str, ocr_txt: str, max_items: int = 30) -> list[Disagreement]:  # ---- 1
    """1차 마크다운과 추출 텍스트를 토큰 단위로 정렬해 우선순위가 높은 불일치 구간을 추출한다."""
    d_tokens, d_blocks = _tokenize_md_with_block_types(vlm_md)
    o_tokens = _TOKEN_RE.findall(ocr_txt)
    if not d_tokens and not o_tokens:
        return []
    matcher = difflib.SequenceMatcher(None, d_tokens, o_tokens, autojunk=False)
    by_kind: dict[str, list[tuple[int, Disagreement]]] = {"replace": [], "ocr_only": [], "vlm_only": []}
    for order, (op, a0, a1, b0, b1) in enumerate(matcher.get_opcodes()):
        if op == "equal":
            continue
        v_span, o_span = " ".join(d_tokens[a0:a1]), " ".join(o_tokens[b0:b1])
        combined = v_span + o_span
        if not (
            re.search(r"[0-9A-Za-z가-힣]", combined) or (op == "replace" and _MEANINGFUL_SYMBOL_RE.search(combined))
        ):
            continue
        vlm_context = " ".join(d_tokens[max(0, a0 - 3) : min(len(d_tokens), a1 + 3)])
        ocr_context = " ".join(o_tokens[max(0, b0 - 3) : min(len(o_tokens), b1 + 3)])
        block_type = d_blocks[min(a0, len(d_blocks) - 1)] if d_blocks else "prose"
        built = _build_disagreement_for_opcode(op, (v_span, o_span, vlm_context, ocr_context), block_type)
        if built is not None:
            by_kind[built[0]].append((order, built[1]))
    return _select_top_disagreements(by_kind, max_items)


def _format_single_disagreement(item_number: int, disagreement: Disagreement) -> str:
    block_tag = f"[{disagreement.block_type}]" if disagreement.block_type and disagreement.block_type != "prose" else ""
    hint = f" ※{disagreement.confusion_hint}" if disagreement.confusion_hint else ""
    if disagreement.kind == "replace":
        return (
            f'{item_number}. [교체]{block_tag} 1차 전사: "{disagreement.vlm_span}" '
            f'(문맥: ...{disagreement.vlm_context}...)  <->  1차 추출: "{disagreement.ocr_span}" '
            f"(문맥: ...{disagreement.ocr_context}...){hint}"
        )
    if disagreement.kind == "ocr_only":
        return (
            f'{item_number}. [1차 추출에만 있음]{block_tag} 추출: "{disagreement.ocr_span}" '
            f"(문맥: ...{disagreement.ocr_context}...)  <->  (전사 주변: ...{disagreement.vlm_context}...)"
        )
    return (
        f'{item_number}. [1차 전사에만 있음]{block_tag} 전사: "{disagreement.vlm_span}" '
        f"(문맥: ...{disagreement.vlm_context}...)  <->  (추출 주변: ...{disagreement.ocr_context}...)"
    )


def format_disagreements(diffs: Sequence[Disagreement]) -> str:
    """불일치 구간 목록을 2차 검수 프롬프트용 번호 매김 텍스트로 포맷한다."""
    return "\n".join(_format_single_disagreement(idx, item) for idx, item in enumerate(diffs, 1))


def parse_elements(text: str) -> list[str]:
    """요소 분류 JSON 응답에서 유효한 8대 요소 목록을 파싱한다."""
    json_match = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        parsed = json.loads(json_match.group(0) if json_match else text)
        raw_elements = parsed.get("elements", []) if isinstance(parsed, dict) else parsed
    except (json.JSONDecodeError, AttributeError):
        raw_elements = re.findall(r"[a-z]+", text.lower())
    return sorted({str(el).strip().lower() for el in raw_elements} & set(ELEMENT_NAMES))


# ======== 노트 ========
# 1 블록 위험도 가중 불일치 추출
#   설명: 코드(3.5)·수식(3.0)·표(2.5)·도해(2.0)·산문(1.0) 위험도에 숫자·기호·호모글리프 가중치를 더해 검수 신호 대비 잡음비를 높인다.
#   관련: THIRD_PARTY_NOTICES.md
