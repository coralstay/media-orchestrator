# ---
# title: test_portable_markdown
# description: 포터블 마크다운(.pmd.md) 직렬화·검증 및 Hypothesis 속성 기반 이식성 불변식 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 어떤 입력 텍스트(NFD 한글·CRLF 개행·호스트 절대 경로 포함)가 들어오더라도
#   render_portable_markdown 출력이 6대 이식성 불변식을 항상 만족함을 속성 기반 테스트로 증명한다.
# [동작] Hypothesis @given으로 무작위 텍스트를 생성해 render -> validate 왕복을 검증하고 위반 탐지 케이스를 단언한다.
# [확인] make test-unit (.venv/bin/pytest -m unit) 실행으로 검증한다.
# [한계] 마크다운 렌더링 시각 외형은 검사하지 않으며 구문·인코딩·이식성 불변식에 집중한다.
"""포터블 마크다운(.pmd.md) 단위 및 Hypothesis 속성 기반 테스트."""
from __future__ import annotations

import unicodedata

import pytest
from hypothesis import given
from hypothesis import settings as hyp_settings
from hypothesis import strategies as st

from document_core.pipeline.portable_markdown import (
    render_portable_markdown,
    validate_portable_markdown,
)
from media_contracts.document.v1 import (
    CanonicalDocument,
    CanonicalPage,
    ExtractorBackend,
    PageQualitySummary,
    VlmBackend,
)


def _sample_doc(body_text: str) -> CanonicalDocument:
    page = CanonicalPage(
        page_number=1,
        width_pt=595.0,
        height_pt=842.0,
        raw_text=body_text,
        markdown=body_text,
        quality=PageQualitySummary(page_number=1, passed=True),
    )
    return CanonicalDocument(
        job_id="doc_pmd_001",
        engine_version="0.1.0",
        source_filename="report.pdf",
        source_sha256="a" * 64,
        page_count=1,
        extractor=ExtractorBackend.PYMUPDF,
        vlm_backend=VlmBackend.NONE,
        markdown=f"<!-- page:1 -->\n{body_text}\n",
        pages=(page,),
        chunks=(),
        stages=(),
    )


@pytest.mark.unit
@hyp_settings(max_examples=40, deadline=None)
@given(
    body=st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters=("`", "\r")),
        min_size=1,
        max_size=160,
    )
)
def test_hypothesis_portable_markdown_always_satisfies_invariants(body: str) -> None:
    doc = _sample_doc(body)
    rendered = render_portable_markdown(doc)
    report = validate_portable_markdown(rendered)
    assert report.valid, f"불변식 위반: {report.violations}"
    assert report.page_anchors == (1,)


@pytest.mark.unit
def test_portable_markdown_redacts_host_paths_and_detects_violations() -> None:
    leaky = _sample_doc("참고 파일: /Users/alice/secret/budget.pdf 및 C:\\Users\\bob\\doc.pdf\n```python\nprint(1)\n```")
    rendered = render_portable_markdown(leaky)
    assert "pages_passed: 1\n" in rendered
    assert "/Users/alice" not in rendered
    assert "C:\\Users\\bob" not in rendered
    assert validate_portable_markdown(rendered).valid

    nfd_broken = unicodedata.normalize("NFD", rendered)
    nfd_report = validate_portable_markdown(nfd_broken)
    assert not nfd_report.valid
    assert any("NFC" in v for v in nfd_report.violations)

    crlf_report = validate_portable_markdown(rendered.replace("\n", "\r\n"))
    assert not crlf_report.valid

    unclosed_fence = rendered + "\n```python\nprint(1)\n"
    fence_report = validate_portable_markdown(unclosed_fence)
    assert not fence_report.valid
    assert any("코드 펜스" in v for v in fence_report.violations)

    # 닫히지 않은 프론트매터·필수 키 빈 값·중복/역순 페이지 앵커·미정화 호스트 경로 탐지 검증
    unclosed_fm = validate_portable_markdown("---\npmd_version: pmd.v1\n<!-- page:1 -->\n")
    assert not unclosed_fm.valid
    assert any("닫히지 않았습니다" in v for v in unclosed_fm.violations)

    empty_key = validate_portable_markdown(rendered.replace('job_id: "doc_pmd_001"', 'job_id: ""'))
    assert not empty_key.valid
    assert any("job_id" in v for v in empty_key.violations)

    dup_anchor = validate_portable_markdown(rendered + "\n<!-- page:1 -->\n")
    assert not dup_anchor.valid
    assert any("단조 증가" in v for v in dup_anchor.violations)

    rev_anchor = validate_portable_markdown(rendered.replace("<!-- page:1 -->", "<!-- page:2 -->\n<!-- page:1 -->"))
    assert not rev_anchor.valid
    assert any("단조 증가" in v for v in rev_anchor.violations)

    raw_leaky = validate_portable_markdown(rendered + "\n경로: /Users/bob/private.pdf\n")
    assert not raw_leaky.valid
    assert any("CWE-200" in v for v in raw_leaky.violations)


@pytest.mark.unit
def test_portable_markdown_edge_boundaries_and_text_normalization() -> None:
    from document_core.shared.text_normalization import (
        is_running_header_or_footer,
        normalize_line_endings,
        normalize_nfc,
        strip_code_line_numbers,
    )

    # 홀수 코드 펜스 자동 닫힘 보정 및 최소 프론트매터·오류 분기 검증
    odd_fence_doc = _sample_doc("```python\nx = 1")
    balanced = render_portable_markdown(odd_fence_doc)
    assert balanced.rstrip().endswith("```")
    assert validate_portable_markdown(balanced).valid

    no_fm_start = validate_portable_markdown("본문만 있음\n<!-- page:1 -->\n")
    assert not no_fm_start.valid
    assert any("시작" in v for v in no_fm_start.violations)

    bad_yaml = validate_portable_markdown("---\n: [broken\n---\n<!-- page:1 -->\n")
    assert not bad_yaml.valid
    assert any("파싱 실패" in v for v in bad_yaml.violations)

    list_yaml = validate_portable_markdown("---\n- a\n---\n<!-- page:1 -->\n")
    assert not list_yaml.valid
    assert any("키-값 매핑" in v for v in list_yaml.violations)

    minimal_fm = validate_portable_markdown("---\na: 1\n---\n<!-- page:1 -->\n")
    assert not minimal_fm.valid
    assert minimal_fm.frontmatter_keys == ("a",)
    assert minimal_fm.page_anchors == (1,)

    # text_normalization 경계 조건 (러닝 헤더 인덱스·길이·행 번호 제거)
    assert normalize_nfc(unicodedata.normalize("NFD", "한글")) == "한글"
    assert normalize_line_endings("a\r\nb\rc") == "a\nb\nc"

    # total_lines=6일 때 허용 인덱스: 0, 1 (상단 2줄) 및 4, 5 (하단 2줄); 중앙 2, 3은 False
    assert is_running_header_or_footer("12", 0, 6) is True
    assert is_running_header_or_footer("12", 1, 6) is True
    assert is_running_header_or_footer("12", 2, 6) is False
    assert is_running_header_or_footer("12", 3, 6) is False
    assert is_running_header_or_footer("12", 4, 6) is True
    assert is_running_header_or_footer("12", 5, 6) is True
    assert is_running_header_or_footer("   ", 0, 6) is False
    exact_65 = "PART 1 " + ("A" * 58)
    assert len(exact_65) == 65
    assert is_running_header_or_footer(exact_65, 0, 6) is True
    assert is_running_header_or_footer(exact_65 + "A", 0, 6) is False
    assert is_running_header_or_footer("일반 본문 문장", 0, 6) is False

    # 코드 행 번호 제거: 빈 문자열 · 파이프 형식 · 공백 번호 형식 · 임계치 미만 보존
    assert strip_code_line_numbers("   \n\t") == "   \n\t"
    assert strip_code_line_numbers("1 | x = 1 ❶\n2 | y = 2") == "x = 1\ny = 2"
    assert strip_code_line_numbers("01 x = 1 ❷\n02 y = 2\n03 z = 3") == "x = 1\ny = 2\nz = 3"
    # 첫 줄이 01/1로 시작하지 않으면 공백 번호로 오인하지 않음
    assert strip_code_line_numbers("10 x = 1\n20 y = 2") == "10 x = 1\n20 y = 2"
    # 단일 줄은 번호 블록으로 제거하지 않음
    assert strip_code_line_numbers("1 x = 1") == "1 x = 1"
    # 70% 미만일 때 일반 숫자 코드 보존
    mixed = "01 a = 1\nprint('x')\nprint('y')\nprint('z')"
    assert strip_code_line_numbers(mixed) == mixed
