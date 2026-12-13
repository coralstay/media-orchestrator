# ---
# title: formula_validator
# description: LaTeX 수식 중괄호·환경·행렬·이항 연산자 및 ```figure 스키마 검증기 (R8 · R9)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 문서 엔진이 출력한 LaTeX 수식의 괄호·환경 불일치와 도해 블록 스키마 누락을 자동 탐지하기 위해
#   coralstay/doctree@dd5ffdc(src/doctree/pipeline/formula_validator.py)를 적응 도입한다.
# [동작] 입력: LaTeX 수식 문자열 또는 ```figure 블록·본문 텍스트 → 처리: 중괄호/LIFO 환경/이항 연산자/필드 진단
#   → 출력: (bool, 진단 메시지), 필드 사전, 또는 캡션 목록.
# [확인] document-core/tests 단위 테스트로 정상·파손 수식 및 도해 스키마를 검증한다.
# [한계] LaTeX 전체 매크로 확장은 수행하지 않으며 중괄호·환경·행렬 열 수·주요 이항 연산자 정합성을 검사한다.
"""LaTeX 수식 구문 진단(R8) 및 그림·차트 스키마 검증기(R9)."""
from __future__ import annotations

import re
from typing import Final

__all__ = [
    "diagnose_formula_syntax",
    "extract_page_figure_captions",
    "figure_schema_ok",
    "formula_syntax_ok",
    "parse_figure_fields",
]

_MATRIX_ENVS: Final[frozenset[str]] = frozenset(
    {"matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix", "smallmatrix", "array", "aligned", "align"}
)
_BINARY_LATEX_OPS: Final[tuple[str, ...]] = (
    "\\frac",
    "\\dfrac",
    "\\tfrac",
    "\\cfrac",
    "\\binom",
    "\\overset",
    "\\underset",
)
_KNOWN_FIG_KEYS: Final[frozenset[str]] = frozenset(
    {
        "type",
        "caption",
        "labels",
        "data",
        "x_axis",
        "y_axis",
        "legend",
        "description",
        "summary",
        "유형",
        "캡션",
        "라벨",
        "요소",
        "설명",
        "핵심 내용",
        "핵심내용",
    }
)
_CAPTION_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:<\s*)?(?:그림|도표|차트|Figure|Fig\.|Chart)\s*\d+(?:[.\-]\d+)?(?:\s*>|\s*[:.])?\s*\S[^\n]*",
    re.IGNORECASE | re.MULTILINE,
)


def _is_escaped(text: str, offset: int) -> bool:
    backslashes = 0
    cursor = offset - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return (backslashes % 2) == 1


def _check_formula_braces(formula_str: str) -> str:
    depth = 0
    for char_index, ch in enumerate(formula_str):
        if _is_escaped(formula_str, char_index):
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return f"닫는 중괄호 '}}' 초과 (pos={char_index})"
    return f"중괄호 '{{' {depth}개 미닫힘" if depth != 0 else ""


def _check_formula_left_right(formula_str: str) -> str:
    depth = 0
    for match in re.finditer(r"\\(left|right)(?![A-Za-z])", formula_str):
        depth += 1 if match.group(1) == "left" else -1
        if depth < 0:
            return f"\\right가 \\left보다 먼저 출현 (pos={match.start()})"
    return f"\\left ~ \\right 짝 불일치 (잔여={depth})" if depth != 0 else ""


def _check_matrix_columns(env_name: str, env_body: str) -> str:
    cleaned = re.sub(r"^\s*\{[^{}]*\}", "", env_body, count=1) if env_name == "array" else env_body
    rows = [row.strip() for row in re.split(r"\\\\", cleaned) if row.strip()]
    if len(rows) >= 2 and env_name not in {"aligned", "align"}:
        counts = [len(re.findall(r"(?<!\\)&", row)) for row in rows]
        if len(set(counts)) > 1:
            return f"행렬 환경({env_name}) 행별 열 구분자('&') 개수 불일치: {counts}"
    return ""


def _check_formula_envs(formula_str: str) -> str:
    stack: list[tuple[str, int]] = []
    for match in re.finditer(r"\\(begin|end)\{([^}]+)\}", formula_str):
        kind, name = match.group(1), match.group(2).strip()
        if kind == "begin":
            stack.append((name, match.end()))
            continue
        if not stack or stack[-1][0] != name:
            return f"LaTeX 환경 불일치: \\end{{{name}}}"
        _, start = stack.pop()
        if name in _MATRIX_ENVS and not stack:
            err = _check_matrix_columns(name, formula_str[start : match.start()])
            if err:
                return err
    return f"LaTeX 환경 미닫힘: \\begin{{{stack[-1][0]}}}" if stack else ""


def _advance_braced_arg(formula_str: str, cursor: int) -> int:
    depth = 0
    limit = len(formula_str) - 1
    while cursor < limit:
        if formula_str[cursor] in "{}" and not _is_escaped(formula_str, cursor):
            depth += 1 if formula_str[cursor] == "{" else -1
            if depth == 0:
                return cursor + 1
        cursor += 1
    return len(formula_str)


def _advance_latex_arg(formula_str: str, cursor: int) -> tuple[bool, int]:
    while cursor < len(formula_str) and formula_str[cursor].isspace():
        cursor += 1
    if cursor >= len(formula_str):
        return False, cursor
    if formula_str[cursor] == "{":
        return True, _advance_braced_arg(formula_str, cursor)
    latex_command = re.match(r"^\\[A-Za-z]+", formula_str[cursor:])
    return True, cursor + (len(latex_command.group(0)) if latex_command else 1)


def _check_single_binary_op(formula_str: str, op: str, offset: int) -> str:
    while offset < len(formula_str) and formula_str[offset].isspace():
        offset += 1
    if offset < len(formula_str) and re.match(r"^\d{2}", formula_str[offset:]):
        return ""
    ok1, offset = _advance_latex_arg(formula_str, offset)
    ok2, next_offset = _advance_latex_arg(formula_str, offset)
    if not ok1 or not ok2:
        return f"{op} 연산자 인자 누락"
    arg2_slice = formula_str[offset:next_offset].lstrip()
    if arg2_slice and not arg2_slice.startswith(("{", "\\")):
        return f"{op} 두 번째 중괄호 '{{' 누락"
    return ""


def _check_formula_binary_ops(formula_str: str) -> str:
    for op in _BINARY_LATEX_OPS:
        for match in re.finditer(re.escape(op) + r"(?![A-Za-z])", formula_str):
            err = _check_single_binary_op(formula_str, op, match.end())
            if err:
                return err
    if re.search(r"\\(?:frac|dfrac|tfrac|binom|sqrt|sum_|int_)\s*$", formula_str):
        return "수식 말미 미완성 LaTeX 명령어"
    if re.search(r"(?<!\\)\^[A-Za-z0-9]\s*\^|(?<!\\)_[A-Za-z0-9]\s*_", formula_str):
        return "중괄호 없는 이중 위첨자/아래첨자 구문 오류"
    return ""


def diagnose_formula_syntax(formula: str) -> tuple[bool, str]:  # ---- 1
    """LaTeX 수식의 중괄호·LIFO `\\left~\\right`·`\\begin~\\end`·이항 연산자를 진단한다."""
    formula_str = formula.strip()
    if not formula_str:
        return False, "빈 수식"
    for checker in (
        _check_formula_braces,
        _check_formula_left_right,
        _check_formula_envs,
        _check_formula_binary_ops,
    ):
        err = checker(formula_str)
        if err:
            return False, err
    return True, "정상"


def formula_syntax_ok(formula: str) -> bool:
    """LaTeX 수식의 구문 정합성 여부를 불리언으로 반환한다."""
    valid, _ = diagnose_formula_syntax(formula)
    return valid


def parse_figure_fields(block: str) -> dict[str, str]:
    """```figure 블록 내 키-값 필드를 다중 행까지 파싱한다."""
    parsed: dict[str, str] = {}
    last_key = ""
    for raw_line in block.splitlines():
        line = re.sub(r"^\s*>+\s?", "", raw_line)
        if ":" in line and not line.lstrip().startswith("-"):
            raw_key, _, raw_value = line.partition(":")
            clean_key = re.sub(r"^[-*\s#`]+|[*_`]+$", "", raw_key.strip()).lower()
            if len(line) - len(line.lstrip(" ")) <= 2 or clean_key in _KNOWN_FIG_KEYS:
                parsed[clean_key] = raw_value.strip()
                last_key = clean_key
                continue
        if last_key and line.strip():
            item = re.sub(r"^\s*[-*]\s*", "", line).strip()
            if item:
                parsed[last_key] = (parsed[last_key] + " " + item).strip()
    return parsed


def _is_non_placeholder(value: str) -> bool:
    stripped = value.strip()
    return bool(stripped and not (stripped.startswith("<") and stripped.endswith(">")))


def figure_schema_ok(block: str) -> tuple[bool, str]:  # ---- 2
    """```figure (또는 mermaid) 블록이 필수 시각 앵커와 설명 필드를 갖췄는지 검사한다."""
    if re.search(r"\b(?:flowchart|graph\s+(?:TD|LR|TB|BT)|sequenceDiagram|classDiagram|stateDiagram)\b", block):
        return True, "figure"
    fields = parse_figure_fields(block)
    fig_type = fields.get("type", fields.get("유형", "")).split("|")[0].split("(")[0].strip().lower()
    if fig_type not in {"figure", "graphic", "chart", "graph"}:
        fig_type = "figure"
    has_type = _is_non_placeholder(fields.get("type", "")) or _is_non_placeholder(fields.get("유형", ""))
    has_desc = any(
        _is_non_placeholder(fields.get(k, "")) for k in ("description", "summary", "설명", "핵심 내용", "핵심내용")
    )
    has_anchor = any(
        _is_non_placeholder(fields.get(k, ""))
        for k in ("caption", "labels", "data", "x_axis", "y_axis", "legend", "캡션", "라벨", "요소")
    )
    return bool(has_type and has_desc and (has_anchor or fig_type == "graphic")), fig_type


def extract_page_figure_captions(text: str) -> list[str]:
    """본문에서 독립된 그림·차트 캡션 줄을 추출한다."""
    return [match.group(0).strip() for match in _CAPTION_LINE_RE.finditer(text)]


# ======== 노트 ========
# 1 LaTeX 수식 4단계 진단
#   설명: 중괄호 균형 -> \left/\right LIFO -> \begin/\end 및 행렬 열 수 -> 이항 연산자 항수 순으로 진단한다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 그림·차트 스키마 검증
#   설명: mermaid 구문은 즉시 통과시키고, 일반 figure 블록은 type·description·시각 앵커(또는 graphic 유형)를 검사한다.
