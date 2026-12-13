# ---
# title: code_syntax_validator
# description: Python 추상 구문 트리·심볼 테이블 정적 의미론 및 C/C++/Java/TS/SQL/JSON 다언어 구문 검증기 (R6)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 추출된 기술 문서의 코드 블록에 섞이는 광학 혼동 오타(1/l, 0/o, rn/m)와 괄호·구문 파손을
#   자동 판정하기 위해 coralstay/doctree@dd5ffdc(src/doctree/pipeline/code_syntax_validator.py)를 적응 도입한다.
# [동작] 입력: 코드 문자열·대상 언어 → 처리: REPL/들여쓰기 정제, Python AST+symtable 호모글리프 검사 또는
#   C/Java/TS/SQL 구분자 균형·JSON 파싱 검증 → 출력: (bool, 진단 메시지).
# [확인] document-core/tests 단위 테스트로 다언어 정상·오타·파손 블록을 검증한다.
# [한계] C/C++/Java/TS/SQL 검사는 외부 컴파일러 없이 괄호·문자열·주석·리터럴 균형만 판정한다.
"""다언어 코드 구문 검증(R6) 및 Python AST·symtable 정적 의미론 검증기."""
from __future__ import annotations

import ast
import builtins
import json
import re
import symtable
from collections.abc import Callable, Sequence
from types import MappingProxyType
from typing import Final

from document_core.quality.reading_order_metrics import edit_distance
from document_core.shared.text_normalization import normalize_nfc

__all__ = [
    "PYTHON_LANGS",
    "code_parses_python",
    "diagnose_python_block",
    "homoglyph_norm",
    "strip_repl_prompts",
    "validate_code_syntax",
    "verify_python_static_semantics",
]

PYTHON_LANGS: Final[frozenset[str]] = frozenset(
    {"", "python", "py", "python3", "py3", "ipython", "pycon", "default"}
)
_REPL_PREFIX_RE: Final[re.Pattern[str]] = re.compile(r"^(?:>>>|\.\.\.) ?")
_PY_BUILTINS: Final[frozenset[str]] = frozenset(dir(builtins))
_C_LIKE_LANGS: Final[frozenset[str]] = frozenset(
    {"c", "cpp", "c++", "cc", "cxx", "h", "hpp", "java", "js", "javascript", "ts", "typescript"}
)
_SQL_LANGS: Final[frozenset[str]] = frozenset({"sql", "sqlite", "mysql", "postgres", "postgresql", "oracle"})
_HEX_DIGIT_CHARS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")
_RAW_CPP_STR_RE: Final[re.Pattern[str]] = re.compile(r'R"([A-Za-z0-9_]{0,16})\(')
_OCR_CODE_TYPOS: Final[tuple[str, ...]] = (
    "np.artay",
    "np.arroy",
    "pd.DataFrarne",
    "plt.pl0t",
    "imporf ",
    "defaul1",
    "returm ",
    "retrun ",
    "prinf(",
)
_KNOWN_LIB_ATTRS: Final[MappingProxyType[str, frozenset[str]]] = MappingProxyType(
    {
        "np": frozenset({"array", "arange", "zeros", "ones", "mean", "std", "sum", "dot", "reshape", "linspace"}),
        "pd": frozenset({"DataFrame", "Series", "read_csv", "concat", "merge", "groupby", "to_numeric"}),
        "plt": frozenset({"plot", "scatter", "hist", "bar", "imshow", "show", "xlabel", "ylabel", "title"}),
    }
)


def homoglyph_norm(ident: str) -> str:
    """시각 혼동 문자(1/l, 0/o, rn/m, vv/w)를 정규화한 식별자 문자열을 반환한다."""
    return ident.replace("1", "l").replace("0", "o").replace("rn", "m").replace("vv", "w").lower()


def strip_repl_prompts(code: str) -> str:
    """Python 대화형 프롬프트(`>>>`, `...`, `In [N]:`) 접두어를 제거한 코드를 반환한다."""
    cleaned: list[str] = []
    for line in code.splitlines():
        if _REPL_PREFIX_RE.match(line):
            cleaned.append(_REPL_PREFIX_RE.sub("", line))
        elif line.strip().startswith("In [") and "]:" in line:
            cleaned.append(line.split("]:", 1)[1].lstrip(" "))
        else:
            cleaned.append(line)
    return "\n".join(cleaned)


def _dedent(lines: Sequence[str]) -> list[str]:
    non_empty = [line for line in lines if line.strip()]
    if not non_empty:
        return list(lines)
    min_indent = min(len(line) - len(line.lstrip(" ")) for line in non_empty)
    return [line[min_indent:] if len(line) >= min_indent else line for line in lines]


def _check_lib_attribute_typos(ast_tree: ast.AST) -> str:
    for node in ast.walk(ast_tree):
        if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)):
            continue
        known = _KNOWN_LIB_ATTRS.get(node.value.id)
        if not known or node.attr in known:
            continue
        for candidate in known:
            same_len = abs(len(node.attr) - len(candidate)) <= 1 and edit_distance(node.attr, candidate) == 1
            if homoglyph_norm(node.attr) == homoglyph_norm(candidate) or same_len:
                return f"라이브러리 속성 광학 오타 의심: '{node.value.id}.{node.attr}' (기대: '{node.value.id}.{candidate}')"
    return ""


def _collect_free_references(scope: symtable.SymbolTable, known_outer: frozenset[str]) -> list[str]:
    free_refs: list[str] = []
    for symbol in scope.get_symbols():
        if not symbol.is_referenced():
            continue
        if symbol.is_parameter() or symbol.is_assigned() or symbol.is_imported():
            continue
        name = symbol.get_name()
        if name not in known_outer:
            free_refs.append(name)
    return free_refs


def _is_suspect_homoglyph_typo(ref: str, dfn: str) -> bool:
    if len(dfn) < 3 or ref in (dfn, dfn + "s") or dfn == ref + "s":
        return False
    if ref[:1].isupper() and ref.lower() == dfn:
        return False
    return homoglyph_norm(ref) == homoglyph_norm(dfn) or edit_distance(ref, dfn) == 1


def _check_scope_homoglyphs(  # ---- 1
    scope: symtable.SymbolTable,
    module_defined: frozenset[str] = frozenset(),
) -> str:
    defined = {symbol.get_name() for symbol in scope.get_symbols() if symbol.is_parameter() or symbol.is_assigned()}
    free_refs = _collect_free_references(scope, _PY_BUILTINS | module_defined)
    for ref in free_refs:
        for dfn in defined:
            if _is_suspect_homoglyph_typo(ref, dfn):
                return f"함수 '{scope.get_name()}' 내부 광학 식별자 오타: '{ref}' (정의: '{dfn}')"
    return ""


def verify_python_static_semantics(code: str) -> tuple[bool, str]:
    """파이썬 코드의 `ast` 속성 오타 및 `symtable` 함수 로컬 호모글리프 오타를 검사한다."""
    cleaned = "\n".join(_dedent(strip_repl_prompts(code).splitlines()))
    if not cleaned.strip():
        return True, "빈 블록"
    try:
        tree = ast.parse(cleaned)
        root_sym = symtable.symtable(cleaned, "<block>", "exec")
    except (SyntaxError, ValueError):
        return True, "fragment"
    lib_err = _check_lib_attribute_typos(tree)
    if lib_err:
        return False, lib_err
    module_defined = frozenset(
        symbol.get_name()
        for symbol in root_sym.get_symbols()
        if symbol.is_assigned() or symbol.is_imported() or symbol.is_parameter()
    )
    for child in root_sym.get_children():
        if child.get_type() == "function":
            scope_err = _check_scope_homoglyphs(child, module_defined)
            if scope_err:
                return False, scope_err
    return True, "정상"


def _build_fragment_candidates(cleaned: str) -> list[str]:
    non_empty = [line for line in cleaned.splitlines() if line.strip()]
    candidates = [cleaned]
    if re.sub(r"#.*$", "", non_empty[-1]).rstrip().endswith(":"):
        pad = len(non_empty[-1]) - len(non_empty[-1].lstrip(" ")) + 4
        candidates.append(cleaned + "\n" + (" " * pad) + "pass")
    indent0 = len(non_empty[0]) - len(non_empty[0].lstrip(" "))
    if indent0 > 0:
        step = 4 if indent0 % 4 == 0 else indent0
        indent_header = "".join((" " * lv) + "if True:\n" for lv in range(0, indent0, step))
        candidates.extend(indent_header + candidate for candidate in list(candidates))
    return candidates


def code_parses_python(code: str, *, allow_fragment: bool = False) -> bool:
    """파이썬 코드(부분 발췌 포함)가 `ast.parse`를 통과하는지 검사한다."""
    cleaned = "\n".join(_dedent(strip_repl_prompts(code).splitlines()))
    if not cleaned.strip():
        return True
    try:
        ast.parse(cleaned)
        return True
    except (SyntaxError, ValueError):
        if not allow_fragment:
            return False
    for cand in _build_fragment_candidates(cleaned):
        ind = "\n".join("        " + line for line in cand.splitlines())
        for wrapped in (cand, f"def _f():\n    for _ in (1,):\n{ind}\n", f"class _C:\n{ind}\n"):
            try:
                ast.parse(wrapped)
                return True
            except (SyntaxError, ValueError):
                continue
    return False


def diagnose_python_block(code: str) -> str:
    """파이썬 코드 블록 R6 실패 시 줄/열/오타 위치를 구체적으로 진단한다."""
    for typo in _OCR_CODE_TYPOS:
        if typo in code:
            return f"광학 코드 오타 검출: '{typo}'"
    sem_ok, sem_msg = verify_python_static_semantics(code)
    if not sem_ok:
        return sem_msg
    cleaned = "\n".join(_dedent(strip_repl_prompts(code).splitlines()))
    try:
        ast.parse(cleaned)
        return "정상"
    except SyntaxError as exc:
        if code_parses_python(cleaned, allow_fragment=True):
            return "정상"
        err_ln = (exc.text or "").rstrip("\n")
        return f"SyntaxError (L{exc.lineno or 1}:C{exc.offset or 1}): {exc.msg} -> `{err_ln}`"


def _skip_cpp_raw_string(code: str, offset: int) -> tuple[int, str] | None:
    if offset > 0 and (code[offset - 1].isalnum() or code[offset - 1] == "_"):
        return None
    raw_string_match = _RAW_CPP_STR_RE.match(code, offset)
    if not raw_string_match:
        return None
    end_marker = f'){raw_string_match.group(1)}"'
    end_position = code.find(end_marker, raw_string_match.end())
    if end_position < 0:
        return len(code), '닫히지 않은 문자열 리터럴 (raw")'
    return end_position + len(end_marker), ""


def _skip_quoted_literal(code: str, offset: int) -> tuple[int, str]:
    quote = code[offset]
    cursor, total = offset + 1, len(code)
    while cursor < total:
        ch = code[cursor]
        if ch == "\\":
            cursor += 2
            continue
        if ch == quote:
            return cursor + 1, ""
        cursor += 1
    return total, f"닫히지 않은 문자열 리터럴 ({quote})"


def _is_cpp_digit_separator(code: str, offset: int, line_comment: str) -> bool:
    return (
        line_comment == "//"
        and code[offset] == "'"
        and 0 < offset < len(code) - 1
        and code[offset - 1] in _HEX_DIGIT_CHARS
        and code[offset + 1] in _HEX_DIGIT_CHARS
    )


def _advance_delimiter_token(code: str, offset: int, line_comment: str) -> tuple[int, str] | None:
    if code.startswith(line_comment, offset):
        newline_index = code.find("\n", offset)
        return (newline_index if newline_index >= 0 else len(code)), ""
    if code.startswith("/*", offset):
        end = code.find("*/", offset + 2)
        return (end + 2 if end >= 0 else len(code)), ""
    if line_comment == "//" and code.startswith('R"', offset):
        raw = _skip_cpp_raw_string(code, offset)
        if raw is not None:
            return raw
    if _is_cpp_digit_separator(code, offset, line_comment):
        return offset + 1, ""
    if code[offset] in ('"', "'"):
        return _skip_quoted_literal(code, offset)
    return None


def _validate_balanced_delimiters(
    code: str,
    *,
    line_comment: str,
    pairs: str = "()[]{}",
) -> tuple[bool, str]:
    open_to_close = {pairs[i]: pairs[i + 1] for i in range(0, len(pairs), 2)}
    close_to_open = {v: k for k, v in open_to_close.items()}
    stack: list[str] = []
    cursor, total = 0, len(code)
    while cursor < total:
        skipped = _advance_delimiter_token(code, cursor, line_comment)
        if skipped is not None:
            cursor, err = skipped
            if err:
                return False, err
            continue
        ch = code[cursor]
        if ch in open_to_close:
            stack.append(ch)
        elif ch in close_to_open and (not stack or stack.pop() != close_to_open[ch]):
            return False, f"짝이 맞지 않는 구분자 '{ch}'"
        cursor += 1
    return (False, f"닫히지 않은 구분자 '{stack[-1]}'") if stack else (True, "구분자 균형 정상")


def _validate_python_block(code: str, *, allow_fragment: bool) -> tuple[bool, str]:
    if not code.strip():
        return False, "빈 파이썬 코드 블록"
    if any(typo in code for typo in _OCR_CODE_TYPOS):
        return False, diagnose_python_block(code)
    sem_ok, sem_msg = verify_python_static_semantics(code)
    if not sem_ok:
        return False, sem_msg
    if code_parses_python(code, allow_fragment=allow_fragment):
        return True, "ast+semantics"
    return False, diagnose_python_block(code)


def _validate_sql_block(code: str, *, allow_fragment: bool) -> tuple[bool, str]:
    del allow_fragment
    if not code.strip():
        return False, "빈 SQL 코드 블록"
    return _validate_balanced_delimiters(code, line_comment="--", pairs="()")


def _validate_c_like_block(code: str, *, allow_fragment: bool) -> tuple[bool, str]:
    del allow_fragment
    if not code.strip():
        return False, "빈 코드 블록"
    return _validate_balanced_delimiters(code, line_comment="//", pairs="()[]{}")


def _validate_json_block(code: str, *, allow_fragment: bool) -> tuple[bool, str]:
    del allow_fragment
    try:
        json.loads(code)
        return True, "json"
    except json.JSONDecodeError as exc:
        return False, f"JSON 파싱 오류: {exc}"


_LANG_VALIDATORS: Final[MappingProxyType[str, Callable[..., tuple[bool, str]]]] = MappingProxyType(
    {
        **dict.fromkeys(PYTHON_LANGS, _validate_python_block),
        **dict.fromkeys(_SQL_LANGS, _validate_sql_block),
        **dict.fromkeys(_C_LIKE_LANGS, _validate_c_like_block),
        "json": _validate_json_block,
    }
)


def validate_code_syntax(  # ---- 2
    code: str,
    lang: str = "python",
    *,
    allow_fragment: bool = True,
) -> tuple[bool, str]:
    """대상 언어(`python`/`cpp`/`c`/`java`/`ts`/`sql`/`json`)에 맞는 구문 검증기를 디스패치한다."""
    norm_lang = normalize_nfc(lang).strip().lower()
    validator = _LANG_VALIDATORS.get(norm_lang)
    if validator is None:
        return (True, f"skip:{norm_lang or 'text'}") if code.strip() else (False, "빈 코드 블록")
    return validator(code, allow_fragment=allow_fragment)


# ======== 노트 ========
# 1 함수 스코프 호모글리프 오타 검출
#   설명: 미정의 자유 참조 식별자가 동일 함수의 정의 변수와 호모글리프 정규화 또는 편집거리 1로 일치하면 광학 오타로 보고한다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 언어별 검증기 테이블 디스패치
#   설명: _LANG_VALIDATORS 매핑으로 Python AST/symtable, C/Java/TS, SQL, JSON 검증기를 분기 없이 확장한다.
