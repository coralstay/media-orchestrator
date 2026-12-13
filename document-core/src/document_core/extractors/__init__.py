# ---
# title: document_core_extractors
# description: 1단계 리눅스 문서 페이지 추출·래스터화 포트 및 어댑터 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] macOS 전용 Apple Vision 종속성을 제거하고 리눅스 컨테이너·구글 클라우드 플랫폼에서 동작하는 추출기 어댑터를 포트 뒤로 숨긴다.
# [동작] PageExtractorPort 프로토콜과 PyMuPDF·pypdf 어댑터 및 팩토리 함수를 제공한다.
# [확인] document-core/tests/test_document_core_pipeline.py에서 실제 PDF 생성 후 두 추출기를 모두 검증한다.
# [한계] Docling 등 중량 레이아웃 모델 어댑터는 동일 PageExtractorPort를 구현해 추가 장착할 수 있다.
"""1단계 PDF 추출·래스터화 포트 및 어댑터 패키지."""
from __future__ import annotations

from document_core.extractors.ports import ExtractedDocument, ExtractedPage, PageExtractorPort
from document_core.extractors.pymupdf_extractor import PyMuPdfExtractor
from document_core.extractors.pypdf_extractor import PyPdfExtractor
from media_contracts.document.v1.schemas import ExtractorBackend

__all__ = [
    "ExtractedDocument",
    "ExtractedPage",
    "PageExtractorPort",
    "PyMuPdfExtractor",
    "PyPdfExtractor",
    "build_extractor",
]


def build_extractor(backend: ExtractorBackend) -> PageExtractorPort:
    """옵션에 지정된 추출기 백엔드 구현체를 반환한다."""
    if backend == ExtractorBackend.PYMUPDF:
        return PyMuPdfExtractor()
    return PyPdfExtractor()
