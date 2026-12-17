# ---
# title: verify_rules
# description: 다언어(Python/C++/Java/TS/SQL/JSON) 9대 무인 자동 품질 판정 규칙(R1~R9) 오케스트레이터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-17'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 문서 처리 결과의 원본 앵커 보존·읽기 순서·반복 환각·코드·표·수식·도해 무결성을 자동 계측하기 위해
#   coralstay/doctree@dd5ffdc(src/doctree/pipeline/verify_rules.py)의 R1~R9 판정기를 적응 도입한다.
#   공개 저장소 이식 시 개인 워터마크 정규식과 doctree 트랙 매니페스트 결합을 제거했다.
# [동작] 입력: 후보 마크다운/평문·1차 추출 텍스트·PageVerifyOptions → 처리: 요소 분해 및 R1~R9 하위 검증기 실행
#   → 출력: 불변 계산이 보장된 AutoPageVerdict.
# [확인] document-core/tests 단위 테스트로 R1~R9 정상 및 실패 시나리오를 검증한다.
# [한계] C/C++/Java/TS/SQL 구문 검사는 외부 컴파일러를 실행하지 않고 괄호·문자열·주석 균형 규칙으로 판정한다.
"""다언어 9대 무인 자동 판정 규칙(R1~R9) 오케스트레이터."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from document_core.quality.code_syntax_validator import (
    PYTHON_LANGS,
    homoglyph_norm,
    strip_repl_prompts,
    validate_code_syntax,
)
from document_core.quality.formula_validator import (
    diagnose_formula_syntax,
    figure_schema_ok,
)
from document_core.quality.reading_order_metrics import (
    compute_reading_order_metrics,
    edit_distance,
    extract_anchors,
    has_repetition_loop,
    normalize_compact,
    select_stratified_anchors,
    similarity,
)
from document_core.shared.text_normalization import strip_code_line_numbers

__all__ = [
    "RULE_KO",
    "RULE_NAMES",
    "AutoPageVerdict",
    "PageVerifyOptions",
    "ParsedPageParts",
    "RuleId",
    "UnitTest",
    "auto_verify_page",
    "split_page_parts",
]


class RuleId(StrEnum):  # ---- 1
    """9대 무인 자동 판정 규칙 식별자 열거형."""

    R1_GOLD_TEXT = "R1_gold_text"
    R2_GOLD_CODE = "R2_gold_code"
    R3_ANCHOR_RETENTION = "R3_anchor_retention"
    R4_READING_ORDER = "R4_reading_order"
    R5_NO_WATERMARK_OR_LOOP = "R5_no_watermark_or_loop"
    R6_CODE_SYNTAX = "R6_code_syntax"
    R7_TABLE_INTEGRITY = "R7_table_integrity"
    R8_FORMULA_INTEGRITY = "R8_formula_integrity"
    R9_FIGURE_SCHEMA = "R9_figure_schema"


RULE_NAMES: tuple[str, ...] = tuple(rule.value for rule in RuleId)

RULE_KO: MappingProxyType[str, str] = MappingProxyType(
    {
        RuleId.R1_GOLD_TEXT: "1. 디지털 원본 텍스트 대조",
        RuleId.R2_GOLD_CODE: "2. 원본 소스코드 유사도 대조",
        RuleId.R3_ANCHOR_RETENTION: "3. 고신뢰 앵커(숫자·식별자·용어) 보존",
        RuleId.R4_READING_ORDER: "4. 위→아래 읽기 순서 단조성",
        RuleId.R5_NO_WATERMARK_OR_LOOP: "5. 노이즈 부재 및 무한 반복 환각 부재",
        RuleId.R6_CODE_SYNTAX: "6. 코드 구문·정적 의미론 무결성",
        RuleId.R7_TABLE_INTEGRITY: "7. 표 2D 그리드 정렬 무결성 및 셀 수치 보존",
        RuleId.R8_FORMULA_INTEGRITY: "8. 수식 LaTeX 괄호·환경·연산자 항수 무결성",
        RuleId.R9_FIGURE_SCHEMA: "9. 그림·차트 스키마 및 시각 앵커 보존",
    }
)

_FENCE_RE = re.compile(r"```([\w+-]*)[^\n]*\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_MATH_BLOCK_RE = re.compile(r"\$\$(.+?)\$\$", re.DOTALL)
_MATH_INLINE_RE = re.compile(r"(?<![\\$\w])\$(?!\$|\s)([^$\n]+?)(?<!\\|\s)\$(?!\$|\d)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?(\s*:?-{2,}:?\s*\|)+\s*:?-*:?\s*\|?\s*$")
_FIGURE_LANGS = frozenset({"figure", "mermaid", "chart", "graph", "graphic"})
_EXPLICIT_PY_OCR_LINE_RE = re.compile(
    r"^\s*(?:def\s+[A-Za-z_]\w*\s*\(|class\s+[A-Za-z_]\w*|return\s+\S|"
    r"from\s+[A-Za-z_][\w.]*\s+import\s+|import\s+[A-Za-z_]\w*|>>>\s+\S)"
)


@dataclass(frozen=True, slots=True)
class UnitTest:
    """개별 규칙 내 원자적 검증 단위 판정 결과."""

    rule: str
    name: str
    passed: bool
    detail: str = ""


@dataclass(slots=True)
class ParsedPageParts:
    """마크다운 또는 추출 페이지에서 분해된 요소별 컨테이너."""

    text: str = ""
    code: list[str] = field(default_factory=list)
    other_code: list[tuple[str, str]] = field(default_factory=list)
    tables: list[list[list[str]]] = field(default_factory=list)
    formulas: list[str] = field(default_factory=list)
    figures: list[str] = field(default_factory=list)
    raw: str = ""


@dataclass(frozen=True, slots=True)
class PageVerifyOptions:
    """`auto_verify_page` 실행 옵션 묶음."""

    engine: str = "vlm"
    target_lang: str = "python"
    gold_text: str = ""
    gold_codes: tuple[str, ...] = ()
    consensus_text: str = ""
    pass_threshold: float = 0.98
    perception_only: bool = False
    noise_pattern: re.Pattern[str] | None = None


@dataclass(slots=True)
class AutoPageVerdict:  # ---- 2
    """단일 페이지에 대한 9대 규칙 종합 판정 결과."""

    engine: str
    page_passed: bool
    unit_passed: int
    unit_total: int
    unit_pass_rate: float
    rules: dict[str, bool]
    metrics: dict[str, float]
    elements: list[str]
    tests: list[UnitTest] = field(default_factory=list)

    @property
    def details(self) -> dict[str, str]:
        """규칙별 통과 여부 및 실패 시 상세 사유 문자열 매핑을 반환한다."""
        rule_details: dict[str, str] = {}
        for rule_name, rule_passed in self.rules.items():
            failure_msgs = [
                test.detail for test in self.tests if test.rule == rule_name and not test.passed and test.detail
            ]
            if failure_msgs:
                rule_details[rule_name] = "; ".join(failure_msgs)
            else:
                rule_details[rule_name] = "통과" if rule_passed else "불합격"
        return rule_details

    def with_test(self, test: UnitTest, *, rule_ok: bool | None = None) -> AutoPageVerdict:
        """단위 테스트 1건을 추가하고 규칙 상태·통과율·page_passed 불변식을 재계산한 새 판정을 반환한다."""
        updated_tests = [*self.tests, test]
        updated_rules = dict(self.rules)
        effective_rule_ok = test.passed if rule_ok is None else rule_ok
        updated_rules[test.rule] = updated_rules.get(test.rule, True) and effective_rule_ok
        unit_total = len(updated_tests)
        unit_passed = sum(entry.passed for entry in updated_tests)
        return AutoPageVerdict(
            engine=self.engine,
            page_passed=bool(updated_rules) and all(updated_rules.values()),
            unit_passed=unit_passed,
            unit_total=unit_total,
            unit_pass_rate=round(unit_passed / unit_total if unit_total else 0.0, 4),
            rules=updated_rules,
            metrics=dict(self.metrics),
            elements=list(self.elements),
            tests=updated_tests,
        )


@dataclass(slots=True)
class _PageContext:
    candidate: str
    ocr_text: str
    parts: ParsedPageParts
    cand_compact: str
    ocr_compact: str
    cons_compact: str
    opts: PageVerifyOptions
    elements: list[str] = field(default_factory=list)
    rules: dict[str, bool] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    tests: list[UnitTest] = field(default_factory=list)


def _looks_like_python(text: str) -> bool:
    return bool(re.search(r"^\s*(?:def |class |import |from |if |for |while |return )", text, re.MULTILINE))


def _split_table_row(line: str) -> list[str]:
    stripped = re.sub(r"^\||\|$", "", line.strip())
    cells: list[str] = []
    cell_chars: list[str] = []
    in_code = False
    cursor = 0
    while cursor < len(stripped):
        ch = stripped[cursor]
        if ch == "`":
            in_code = not in_code
            cell_chars.append(ch)
        elif ch == "|" and not in_code and not (cursor > 0 and stripped[cursor - 1] == "\\"):
            cells.append("".join(cell_chars).strip())
            cell_chars.clear()
        else:
            cell_chars.append(ch)
        cursor += 1
    cells.append("".join(cell_chars).strip())
    return cells


def _extract_markdown_tables(body: str, tables: list[list[list[str]]]) -> str:
    out_lines: list[str] = []
    lines = body.splitlines()
    line_index = 0
    while line_index < len(lines):
        if line_index + 1 < len(lines) and "|" in lines[line_index] and _TABLE_SEP_RE.match(lines[line_index + 1]):
            table_rows = [_split_table_row(lines[line_index])]
            line_index += 2
            while line_index < len(lines) and "|" in lines[line_index] and lines[line_index].strip():
                table_rows.append(_split_table_row(lines[line_index]))
                line_index += 1
            tables.append(table_rows)
        else:
            out_lines.append(lines[line_index])
            line_index += 1
    return "\n".join(out_lines)


def _consume_fence(match: re.Match[str], parts: ParsedPageParts, default_lang: str) -> str:
    lang = match.group(1).lower().strip()
    content = match.group(2).rstrip("\n")
    if lang in _FIGURE_LANGS:
        parts.figures.append(content)
    elif lang in PYTHON_LANGS and (lang or _looks_like_python(content)):
        parts.code.append(content)
    else:
        resolved = lang or default_lang or "text"
        if resolved in PYTHON_LANGS:
            parts.code.append(content)
        else:
            parts.other_code.append((resolved, content))
    return "\n"


def split_page_parts(md: str, *, default_lang: str = "python") -> ParsedPageParts:
    """마크다운 문서를 산문·코드·표·수식·그림 요소별로 분해한다."""
    parts = ParsedPageParts(raw=md)
    body = _FENCE_RE.sub(lambda m: _consume_fence(m, parts, default_lang), md)
    body = _extract_markdown_tables(body, parts.tables)
    inlines: list[str] = []

    def _mask_inline(match: re.Match[str]) -> str:
        inlines.append(match.group(0))
        return f"@@INLINECODE{len(inlines) - 1}@@"

    def _extract_math_block(match: re.Match[str]) -> str:
        parts.formulas.append(match.group(1).strip())
        return "\n"

    def _extract_math_inline(match: re.Match[str]) -> str:
        parts.formulas.append(match.group(1).strip())
        return " "

    body = _INLINE_CODE_RE.sub(_mask_inline, body)
    body = _MATH_BLOCK_RE.sub(_extract_math_block, body)
    body = _MATH_INLINE_RE.sub(_extract_math_inline, body)
    for inline_index, inline_token in enumerate(inlines):
        body = body.replace(f"@@INLINECODE{inline_index}@@", inline_token)
    parts.text = re.sub(r"\n{3,}", "\n\n", body).strip()
    return parts


def _check_r1_gold_text(page_context: _PageContext) -> None:
    if not page_context.opts.gold_text.strip():
        return
    anchors = select_stratified_anchors(
        extract_anchors(page_context.opts.gold_text, noise_pattern=page_context.opts.noise_pattern),
        max_count=30,
    )
    if not anchors:
        return
    hits = [normalize_compact(anchor) in page_context.cand_compact for anchor in anchors]
    page_context.metrics["gold_anchor_recall"] = round(sum(hits) / len(hits), 4)
    allowed = max(1, int(len(anchors) * (1.0 - page_context.opts.pass_threshold))) if len(anchors) >= 5 else 0
    page_context.rules[RuleId.R1_GOLD_TEXT] = sum(hits) >= len(anchors) - allowed
    page_context.tests.extend(
        UnitTest(RuleId.R1_GOLD_TEXT, f"gold_{idx}", hit, anchor)
        for idx, (anchor, hit) in enumerate(zip(anchors, hits, strict=True))
    )


def _best_gold_code_similarity(block: str, gold_codes: Sequence[str]) -> float:
    compact_block = normalize_compact(strip_repl_prompts(block))
    best = 0.0
    for gold in gold_codes:
        compact_gold = normalize_compact(gold)
        score = 1.0 if compact_block in compact_gold else similarity(compact_block, compact_gold)
        best = max(best, score)
    return best


def _check_r2_gold_code(page_context: _PageContext) -> None:
    if not page_context.opts.gold_codes or not page_context.parts.code:
        return
    sims: list[float] = []
    for block_index, block in enumerate(page_context.parts.code):
        best = _best_gold_code_similarity(block, page_context.opts.gold_codes)
        if best >= 0.50:
            sims.append(best)
            page_context.tests.append(
                UnitTest(
                    RuleId.R2_GOLD_CODE,
                    f"gold_code_{block_index}",
                    best >= page_context.opts.pass_threshold,
                    f"sim={best:.3f}",
                )
            )
    if sims:
        page_context.metrics["gold_code_sim"] = round(sum(sims) / len(sims), 4)
        page_context.rules[RuleId.R2_GOLD_CODE] = all(score >= page_context.opts.pass_threshold for score in sims)


def _anchor_matches_fuzzy_word(anchor_compact: str, cand_words: Sequence[str]) -> bool:
    for word in cand_words:
        clean_word = word.replace("_", "")
        if abs(len(anchor_compact) - len(clean_word)) > 2:
            continue
        if edit_distance(anchor_compact, clean_word) <= 1:
            return True
        if len(anchor_compact) >= 5 and similarity(anchor_compact, clean_word) >= 0.75:
            return True
    return False


def _anchor_matches(anchor: str, cand_compact: str, cand_words: Sequence[str]) -> bool:
    comp = normalize_compact(anchor)
    if comp in cand_compact:
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?", anchor.strip()):
        return False
    a_homo = homoglyph_norm(comp.replace("_", "")).replace("i", "l")
    if len(a_homo) >= 4 and a_homo in homoglyph_norm(cand_compact.replace("_", "")).replace("i", "l"):
        return True
    return len(comp) >= 3 and _anchor_matches_fuzzy_word(comp.replace("_", ""), cand_words)


def _select_effective_anchors(page_context: _PageContext) -> list[str]:
    anchors = extract_anchors(page_context.ocr_text, noise_pattern=page_context.opts.noise_pattern)
    if not page_context.cons_compact:
        return anchors
    consensus = [anchor for anchor in anchors if normalize_compact(anchor) in page_context.cons_compact]
    return consensus if len(consensus) >= 5 else anchors


def _check_r3_anchors(page_context: _PageContext, anchors: list[str]) -> None:
    if not anchors:
        return
    sampled = select_stratified_anchors(anchors, max_count=45)
    words = [
        normalize_compact(tok) for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}|[가-힣]{3,}", page_context.candidate)
    ]
    hits = [_anchor_matches(anchor, page_context.cand_compact, words) for anchor in sampled]
    page_context.metrics["anchor_retention"] = round(sum(hits) / len(hits), 4)
    allowed = max(1, int(len(sampled) * (0.05 if page_context.cons_compact else 0.18))) if len(sampled) >= 5 else 0
    page_context.rules[RuleId.R3_ANCHOR_RETENTION] = sum(hits) >= len(sampled) - allowed
    page_context.tests.extend(
        UnitTest(RuleId.R3_ANCHOR_RETENTION, f"anchor_{idx}", hit, anchor)
        for idx, (anchor, hit) in enumerate(zip(sampled, hits, strict=True))
    )


def _check_r4_reading_order(page_context: _PageContext, anchors: list[str]) -> None:
    positions: list[int] = []
    for anchor in select_stratified_anchors(anchors, 35):
        compact = normalize_compact(anchor)
        if len(compact) >= 4 and page_context.cand_compact.count(compact) == 1:
            positions.append(page_context.cand_compact.find(compact))
    if len(positions) < 4:
        return
    reading_order_metrics = compute_reading_order_metrics(positions)
    page_context.metrics.update({f"reading_order_{k}": v for k, v in reading_order_metrics.items()})
    page_context.metrics["reading_order"] = reading_order_metrics["nid"]
    threshold = 0.70 if len(re.findall(r"[①-⑳❶-❿]", page_context.candidate)) >= 3 else 0.85
    passed = reading_order_metrics["nid"] >= threshold
    page_context.rules[RuleId.R4_READING_ORDER] = passed
    page_context.tests.append(
        UnitTest(RuleId.R4_READING_ORDER, "reading_order_monotonic", passed, f"nid={reading_order_metrics['nid']:.3f}")
    )


def _check_r5_noise_and_loop(page_context: _PageContext) -> None:
    noise_pattern = page_context.opts.noise_pattern
    has_no_noise = noise_pattern is None or not bool(noise_pattern.search(page_context.candidate))
    no_loop = not has_repetition_loop(page_context.candidate) and len(page_context.cand_compact) >= 10
    page_context.rules[RuleId.R5_NO_WATERMARK_OR_LOOP] = has_no_noise and no_loop
    page_context.tests.append(UnitTest(RuleId.R5_NO_WATERMARK_OR_LOOP, "noise_removed", has_no_noise))
    page_context.tests.append(UnitTest(RuleId.R5_NO_WATERMARK_OR_LOOP, "no_repetition_loop", no_loop))


def _check_r3_r4_r5_perception(page_context: _PageContext) -> None:
    anchors = _select_effective_anchors(page_context)
    _check_r3_anchors(page_context, anchors)
    _check_r4_reading_order(page_context, anchors)
    _check_r5_noise_and_loop(page_context)


def _has_unclosed_fence(candidate: str) -> bool:
    fences = re.findall(r"^[ \t>]*```", candidate, re.MULTILINE)
    if len(fences) >= 3 and (len(fences) % 2) == 1 and re.search(r"\n[ \t>]*```$", candidate.rstrip()):
        fences = fences[:-1]
    return (len(fences) % 2) != 0


def _check_r6_code(page_context: _PageContext, unclosed_fence: bool) -> None:
    all_blocks = [*((("python", code)) for code in page_context.parts.code), *page_context.parts.other_code]
    if all_blocks:
        all_ok = not unclosed_fence
        for block_index, (lang, block) in enumerate(all_blocks):
            ok, msg = validate_code_syntax(block, lang, allow_fragment=True)
            passed = ok and not unclosed_fence
            all_ok = all_ok and passed
            page_context.tests.append(UnitTest(RuleId.R6_CODE_SYNTAX, f"code_block_{block_index}", passed, msg))
        page_context.rules[RuleId.R6_CODE_SYNTAX] = all_ok
        return

    explicit_py = sum(
        1 for line in strip_code_line_numbers(page_context.ocr_text).splitlines() if _EXPLICIT_PY_OCR_LINE_RE.match(line)
    )
    if unclosed_fence or (page_context.opts.target_lang in PYTHON_LANGS and explicit_py >= 2):
        page_context.rules[RuleId.R6_CODE_SYNTAX] = False
        page_context.tests.append(
            UnitTest(RuleId.R6_CODE_SYNTAX, "missing_or_unclosed_code_fence", False, "코드 펜스 미닫힘 또는 코드 마크업 누락")
        )


def _collect_table_cell_tokens(rows: list[list[str]]) -> tuple[int, list[str]]:
    non_blank_cells = 0
    tokens: list[str] = []
    for row in rows:
        for cell in row:
            if cell.strip():
                non_blank_cells += 1
            compact = normalize_compact(cell)
            if len(compact) >= 2:
                tokens.append(compact)
    return non_blank_cells, tokens


def _check_single_table(table_index: int, rows: list[list[str]], page_context: _PageContext) -> bool:
    cols = len(rows[0])
    is_rect = cols >= 2 and all(len(row) == cols for row in rows)
    non_blank_cells, cell_tokens = _collect_table_cell_tokens(rows)
    if page_context.ocr_compact and cell_tokens:
        grounded = sum(1 for tok in cell_tokens if tok in page_context.ocr_compact) / len(cell_tokens)
        page_context.metrics["table_ocr_grounding"] = round(grounded, 4)
    passed = is_rect and non_blank_cells >= len(rows)
    page_context.tests.append(
        UnitTest(RuleId.R7_TABLE_INTEGRITY, f"table_{table_index}", passed, f"rows={len(rows)},cols={cols}")
    )
    return passed


def _check_r7_tables(page_context: _PageContext) -> None:
    if not page_context.parts.tables:
        return
    all_tbl = True
    for table_index, rows in enumerate(page_context.parts.tables):
        all_tbl = all_tbl and _check_single_table(table_index, rows, page_context)
    page_context.rules[RuleId.R7_TABLE_INTEGRITY] = all_tbl


def _check_r8_formulas(page_context: _PageContext) -> None:
    prose = _INLINE_CODE_RE.sub("", _FENCE_RE.sub("", page_context.candidate))
    unclosed_math = (prose.count("$$") % 2) != 0
    if not page_context.parts.formulas and not unclosed_math:
        return
    all_math = not unclosed_math
    if unclosed_math:
        page_context.tests.append(UnitTest(RuleId.R8_FORMULA_INTEGRITY, "unclosed_math_block", False, "$$ 수식 블록 미닫힘"))
    for formula_index, formula in enumerate(page_context.parts.formulas):
        ok, diag = diagnose_formula_syntax(formula)
        passed = ok and not unclosed_math
        all_math = all_math and passed
        page_context.tests.append(UnitTest(RuleId.R8_FORMULA_INTEGRITY, f"formula_{formula_index}", passed, diag))
    page_context.rules[RuleId.R8_FORMULA_INTEGRITY] = all_math


def _check_r9_figures(page_context: _PageContext, unclosed_fence: bool) -> None:
    if not page_context.parts.figures:
        return
    all_fig = not unclosed_fence
    for figure_index, fig in enumerate(page_context.parts.figures):
        ok, fig_type = figure_schema_ok(fig)
        passed = ok and not unclosed_fence
        all_fig = all_fig and passed
        if fig_type not in page_context.elements:
            page_context.elements.append(fig_type)
        page_context.tests.append(UnitTest(RuleId.R9_FIGURE_SCHEMA, f"figure_{figure_index}", passed, fig_type))
    page_context.rules[RuleId.R9_FIGURE_SCHEMA] = all_fig


def _detect_elements(parts: ParsedPageParts) -> list[str]:
    elements = ["text"] if parts.text else []
    if parts.code or parts.other_code:
        elements.append("code")
    if parts.tables:
        elements.append("table")
    if parts.formulas:
        elements.append("formula")
    return elements


def auto_verify_page(
    candidate: str,
    ocr_text: str,
    *,
    options: PageVerifyOptions | None = None,
) -> AutoPageVerdict:
    """9대 규칙(또는 `perception_only=True` 시 R1~R5 지각 규칙만)으로 페이지 품질을 판정한다."""
    opts = options or PageVerifyOptions()
    parts = split_page_parts(candidate, default_lang=opts.target_lang)
    page_context = _PageContext(
        candidate=candidate,
        ocr_text=ocr_text,
        parts=parts,
        cand_compact=normalize_compact(candidate),
        ocr_compact=normalize_compact(ocr_text),
        cons_compact=normalize_compact(opts.consensus_text) if opts.consensus_text.strip() else "",
        opts=opts,
        elements=_detect_elements(parts),
    )
    _check_r1_gold_text(page_context)
    _check_r2_gold_code(page_context)
    _check_r3_r4_r5_perception(page_context)
    if not opts.perception_only:
        unclosed = _has_unclosed_fence(candidate)
        _check_r6_code(page_context, unclosed)
        _check_r7_tables(page_context)
        _check_r8_formulas(page_context)
        _check_r9_figures(page_context, unclosed)

    unit_total = len(page_context.tests)
    unit_passed = sum(test.passed for test in page_context.tests)
    return AutoPageVerdict(
        engine=opts.engine,
        page_passed=bool(page_context.rules) and all(page_context.rules.values()),
        unit_passed=unit_passed,
        unit_total=unit_total,
        unit_pass_rate=round(unit_passed / unit_total if unit_total else 0.0, 4),
        rules=page_context.rules,
        metrics=page_context.metrics,
        elements=page_context.elements,
        tests=page_context.tests,
    )


# ======== 노트 ========
# 1 9대 무인 검증 규칙 식별자
#   설명: R1~R5는 원문 지각·읽기 순서·반복 환각을, R6~R9는 코드·표·수식·도해 구조 무결성을 판정한다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 불변 재계산 지원 판정 객체
#   설명: with_test() 호출 시 규칙 상태와 통과율·최종 합격 여부를 원자적으로 다시 계산해 외부 변조 버그를 막는다.
