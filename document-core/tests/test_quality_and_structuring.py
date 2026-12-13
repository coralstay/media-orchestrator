# ---
# title: test_quality_and_structuring
# description: 문서 코어 품질 검증(R1~R9·코드 구문·LaTeX 수식·어휘 보존·읽기 순서) 및 Stage 3 문서 구조화 L1 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] document-core의 품질 판정(R1~R9)과 장·절·문단 구조화 로직은 백엔드·큐 없이 순수 입출력으로
#   다언어 코드 오타, 수식 파손, 표 열 불일치, 읽기 순서 역전, 누락 환각을 조기에 잡아야 한다.
# [동작] code_syntax_validator, formula_validator, lexical_diff, reading_order_metrics, verify_rules,
#   document_structurer의 정상·예외 경계 시나리오를 단위 테스트로 검증한다.
# [확인] make test-unit 및 make test-coverage 실행으로 검증한다.
# [한계] 실제 VLM HTTP 호출은 test_vlm_prompts_and_io 및 슬라이스 테스트에서 분리 검증한다.
"""document-core 품질 검증기(R1~R9) 및 Stage 3 문서 구조화기 L1 단위 테스트."""
from __future__ import annotations

import re

import pytest

from document_core.quality.code_syntax_validator import (
    code_parses_python,
    diagnose_python_block,
    homoglyph_norm,
    strip_repl_prompts,
    validate_code_syntax,
    verify_python_static_semantics,
)
from document_core.quality.formula_validator import (
    diagnose_formula_syntax,
    extract_page_figure_captions,
    figure_schema_ok,
    formula_syntax_ok,
    parse_figure_fields,
)
from document_core.quality.lexical_diff import (
    markdown_to_plain_vlm_text,
    sanitize_stage1b_plain_text,
    strip_outer_fence,
    verify_lexical_preservation,
)
from document_core.quality.reading_order_metrics import (
    compute_reading_order_metrics,
    deplot_rnss,
    edit_distance,
    extract_anchors,
    has_repetition_loop,
    select_stratified_anchors,
    similarity,
)
from document_core.quality.verify_rules import (
    PageVerifyOptions,
    RuleId,
    UnitTest,
    auto_verify_page,
    split_page_parts,
)
from document_core.structuring.document_structurer import (
    parse_pages_into_units,
    slug_from_title,
    verify_content_inclusion,
)


@pytest.mark.unit
def test_code_syntax_validator_python_semantics_and_homoglyphs() -> None:
    assert homoglyph_norm("c0unt_rn") == "count_m"
    repl = ">>> x = 1\n... y = x + 2\nIn [3]: print(y)"
    assert strip_repl_prompts(repl) == "x = 1\ny = x + 2\nprint(y)"
    assert code_parses_python("    def add(a, b):\n        return a + b\n")
    assert not code_parses_python("def broken(:\n")

    ok_py, msg_py = validate_code_syntax("def total(items):\n    return sum(items)\n", "python")
    assert ok_py and msg_py == "ast+semantics"

    bad_ocr, msg_ocr = validate_code_syntax("import numpy as np\nx = np.artay([1, 2])\n", "python")
    assert not bad_ocr and "np.artay" in msg_ocr

    bad_attr, msg_attr = verify_python_static_semantics("import pandas as pd\ndf = pd.DataFram([1])\n")
    assert not bad_attr and "pd.DataFram" in msg_attr

    bad_var, msg_var = verify_python_static_semantics("def calc(total_value):\n    return t0tal_value + 1\n")
    assert not bad_var and "t0tal_value" in msg_var

    ok_diag, _ = diagnose_python_block("x = 10\ny = x * 2")
    assert ok_diag


@pytest.mark.unit
def test_code_syntax_validator_multilang_json_c_java_sql() -> None:
    assert validate_code_syntax('{"key": [1, 2, true]}', "json")[0]
    assert not validate_code_syntax('{"key": [1, 2,}', "json")[0]

    cpp_ok = 'int main() {\n  const char* s = R"raw(a{b)raw";\n  /* ok */\n  return 0;\n}'
    assert validate_code_syntax(cpp_ok, "cpp")[0]
    assert not validate_code_syntax("int main() { return (1 + 2; }", "cpp")[0]
    assert not validate_code_syntax('const s = "unterminated;', "ts")[0]
    assert not validate_code_syntax("class A { void f() { int x = [1, 2; } }", "java")[0]

    assert validate_code_syntax("SELECT id, name FROM jobs WHERE status = 'ok'; -- tail", "sql")[0]
    assert not validate_code_syntax("SELECT id FROM jobs WHERE status = 'unclosed;", "sql")[0]
    assert not validate_code_syntax("SELECT (1 + 2 FROM jobs;", "postgresql")[0]
    assert validate_code_syntax("echo hello", "bash")[0]


@pytest.mark.unit
def test_formula_and_figure_validators_cover_braces_envs_and_schemas() -> None:
    assert formula_syntax_ok(r"\frac{a + b}{c} + \begin{pmatrix} 1 & 2 \\ 3 & 4 \end{pmatrix}")
    assert not diagnose_formula_syntax(r"\frac{a}{b")[0]
    assert not diagnose_formula_syntax(r"x + y}")[0]
    assert not diagnose_formula_syntax(r"\begin{align} x = 1 \end{cases}")[0]
    assert not diagnose_formula_syntax(r"\frac{a}")[0]
    assert not diagnose_formula_syntax(r"\begin{pmatrix} 1 & 2 \\ 3 \end{pmatrix}")[0]

    fig_valid = "type: bar_chart\ncaption: 분기 매출 비교\nlabels: Q1, Q2\ndata: 100, 140\nsummary: 40% 성장"
    fields = parse_figure_fields(fig_valid)
    assert fields["type"] == "bar_chart"
    assert figure_schema_ok(fig_valid)[0]
    assert not figure_schema_ok("just plain text without schema")[0]

    captions = extract_page_figure_captions("본문 설명\n그림 1.2 시스템 아키텍처 개요\nFigure 2 Latency Chart")
    assert len(captions) == 2


@pytest.mark.unit
def test_lexical_diff_and_reading_order_metrics() -> None:
    raw_stage1 = "```text\n## 제목\n본문 120건 처리\n```\n"
    assert "## 제목" in strip_outer_fence(raw_stage1)
    cleaned = sanitize_stage1b_plain_text("## 제목\n매출은 120억원입니다.\n")
    assert "120" in cleaned

    md_doc = (
        "# 실적 요약\n\n"
        "매출은 **120억** 성장률은 14.5%입니다.\n\n"
        "| 항목 | 값 |\n| --- | --- |\n| 매출 | 120 |\n\n"
        "```figure\ntype: chart\ncaption: 매출 추이\ndata: 120\n```\n"
    )
    plain = markdown_to_plain_vlm_text(md_doc)
    assert "120억" in plain
    ok_report = verify_lexical_preservation("실적 요약 매출은 120억 성장률은 14.5%입니다 항목 값 매출 120 매출 추이", md_doc)
    assert ok_report.passed
    assert ok_report.numeric_recall >= 0.99

    fail_report = verify_lexical_preservation("매출 9999억 영업이익 8888억 순이익 7777억", "간단한 요약만 남김")
    assert not fail_report.passed
    assert fail_report.missing_tokens

    assert edit_distance("kitten", "sitting") == 3
    assert similarity("alpha beta", "alpha beta") == 1.0
    anchors = extract_anchors("문서 엔진 버전 2026과 Latency 14.5ms 처리량 throughput_score 검증")
    assert anchors
    assert len(select_stratified_anchors([f"tok{i}" for i in range(20)], max_count=5)) == 5
    assert deplot_rnss([10.0, 20.0], [10.1, 20.0])["ra_5pct"] == 1.0
    assert deplot_rnss([], [])["rnss"] == 1.0
    assert deplot_rnss([], [1.0])["rnss"] == 0.0
    assert has_repetition_loop("반복되는 문장 패턴입니다. " * 20)
    assert not has_repetition_loop("정상적인 단문 설명입니다.")
    ro = compute_reading_order_metrics([10, 60, 120, 200])
    assert ro["kendall_tau_b"] >= 0.99
    assert compute_reading_order_metrics([200, 120, 60, 10])["kendall_tau_b"] == 0.0
    assert compute_reading_order_metrics([10])["nid"] == 1.0


@pytest.mark.unit
def test_verify_rules_r1_through_r9_pass_and_failure_branches() -> None:
    good_md = (
        "# Chapter 1. 성능 지표\n\n"
        "처리량은 250건이고 지연 시간은 12.5ms입니다.\n\n"
        "```python\n"
        "def compute_score(value):\n"
        "    return value * 2\n"
        "```\n\n"
        "| 지표 | 수치 |\n"
        "| --- | --- |\n"
        "| 지연 | 12.5 |\n\n"
        "수식: $$\\frac{a}{b} = 12.5$$\n\n"
        "```figure\n"
        "type: flowchart\n"
        "caption: 파이프라인 흐름\n"
        "labels: Gateway, Worker\n"
        "summary: 비동기 처리 흐름\n"
        "```\n"
    )
    ocr_ref = (
        "Chapter 1. 성능 지표 처리량은 250건이고 지연 시간은 12.5ms입니다. "
        "def compute_score(value): return value * 2 지표 수치 지연 12.5 파이프라인 흐름 Gateway Worker"
    )
    parts = split_page_parts(good_md)
    assert len(parts.code) == 1
    assert len(parts.tables) == 1
    assert len(parts.formulas) == 1
    assert len(parts.figures) == 1

    verdict = auto_verify_page(
        good_md,
        ocr_ref,
        options=PageVerifyOptions(
            gold_text=ocr_ref,
            gold_codes=("def compute_score(value):\n    return value * 2",),
            noise_pattern=re.compile(r"FORBIDDEN_NOISE"),
        ),
    )
    assert verdict.rules[RuleId.R5_NO_WATERMARK_OR_LOOP]
    assert verdict.rules[RuleId.R6_CODE_SYNTAX]
    assert verdict.rules[RuleId.R7_TABLE_INTEGRITY]
    assert verdict.rules[RuleId.R8_FORMULA_INTEGRITY]
    assert verdict.rules[RuleId.R9_FIGURE_SCHEMA]
    assert verdict.details[RuleId.R6_CODE_SYNTAX] == "통과"

    extended = verdict.with_test(UnitTest(rule=RuleId.R6_CODE_SYNTAX, name="extra_check", passed=False, detail="forced"))
    assert not extended.rules[RuleId.R6_CODE_SYNTAX]
    assert "forced" in extended.details[RuleId.R6_CODE_SYNTAX]

    # R5(반복 환각·노이즈) + R6(코드 구문 오류) + R7(표 열 불일치) + R8(수식 파손) + R9(도해 스키마 누락) 동시 위반 확인
    broken_md = (
        "FORBIDDEN_NOISE " + ("무한 반복 문장입니다. " * 18) + "\n\n"
        "```python\ndef broken(:\n```\n\n"
        "| 열1 | 열2 |\n| --- | --- |\n| 값1 | 값2 | 초과열3 |\n\n"
        "$$\\frac{1}$$\n\n"
        "```figure\nno_key_text\n```\n"
    )
    bad_verdict = auto_verify_page(
        broken_md,
        "원본 다른 내용 98765",
        options=PageVerifyOptions(noise_pattern=re.compile(r"FORBIDDEN_NOISE")),
    )
    assert not bad_verdict.page_passed
    assert not bad_verdict.rules[RuleId.R5_NO_WATERMARK_OR_LOOP]
    assert not bad_verdict.rules[RuleId.R6_CODE_SYNTAX]
    assert not bad_verdict.rules[RuleId.R8_FORMULA_INTEGRITY]
    assert not bad_verdict.rules[RuleId.R9_FIGURE_SCHEMA]


@pytest.mark.unit
def test_document_structurer_parses_chapters_tables_code_and_inclusion() -> None:
    pages = [
        (
            1,
            "# Chapter 1. 분산 큐 설계\n\n"
            "## 1.1 RabbitMQ 라우팅\n\n"
            "대량 문서 처리를 위해 명시적 실패 격리 대기열을 구성하고\n"
            "메시지 유실을 방지한다.\n\n"
            "```sql\nSELECT job_id, state FROM document_jobs;\n```\n\n"
            "| 큐 | 역할 |\n| --- | --- |\n| document.ingest | 문서 수집 |\n",
        ),
        (
            2,
            "이어지는 두 번째 페이지 문단은 이전 문단과 자연스럽게 연결된다.\n\n"
            "## 1.2 지연 시간 수식\n\n"
            "지연 시간 상한은 $T_{p95} < 30s$ 로 관리한다.\n\n"
            "```figure\ntype: diagram\ncaption: 큐 흐름도\nlabels: ingest, dlq\n```\n",
        ),
    ]
    assert slug_from_title("1.1 RabbitMQ 라우팅 & DLQ") == "1_1_RabbitMQ_라우팅_DLQ"
    units = parse_pages_into_units(pages)
    assert len(units) >= 2
    assert any(u.code_blocks for u in units)
    assert any(u.tables for u in units)
    assert any(u.formulas for u in units)
    assert any(u.figures for u in units)

    inclusion = verify_content_inclusion(pages, units)
    assert inclusion.passed
    assert inclusion.token_recall >= 0.95
    assert inclusion.code_block_recall == 1.0
    assert inclusion.table_recall == 1.0
