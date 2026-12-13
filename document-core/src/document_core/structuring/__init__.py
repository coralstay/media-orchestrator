# ---
# title: document_core_structuring
# description: 3단계 장·절·문단 구조화 및 검색 증강 생성 청크 생성 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 페이지 단위 추출 결과를 장·절·문단·표·수식·코드 청크 단위로 무손실 구조화해 정본 산출물을 만든다.
# [동작] document_structurer 모듈의 ParagraphUnit, ContentInclusionReport, parse_pages_into_units, verify_content_inclusion을 노출한다.
# [확인] document-core/tests 단위 테스트로 구조화와 무손실 포함관계 감사를 검증한다.
# [한계] 목차 계층 감지는 표준 장/절 헤더 패턴에 기반한다.
"""3단계 문서 구조화 및 포함관계 감사 패키지."""
from document_core.structuring.document_structurer import (
    ContentInclusionReport,
    ParagraphUnit,
    parse_pages_into_units,
    slug_from_title,
    verify_content_inclusion,
)

__all__ = [
    "ContentInclusionReport",
    "ParagraphUnit",
    "parse_pages_into_units",
    "slug_from_title",
    "verify_content_inclusion",
]
