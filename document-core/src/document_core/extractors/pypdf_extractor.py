# ---
# title: pypdf_extractor
# description: 순수 파이썬 pypdf 기반 PDF 텍스트 추출 보조 어댑터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 네이티브 C 확장(PyMuPDF) 문제 발생 시 차분 검증 또는 순수 파이썬 폴백 추출기로 활용할 수 있게
#   동일 PageExtractorPort 규격의 pypdf 어댑터를 제공한다.
# [동작] 입력: PDF 경로·DocumentProcessingOptions → 처리: 암호화·페이지 수 검사 및 페이지별 텍스트 추출 → 출력: ExtractedDocument.
# [확인] document-core/tests/test_document_core_pipeline.py에서 PyMuPDF 추출기와 동일 계약 동작을 확인한다.
# [한계] pypdf는 페이지 PNG 래스터화를 지원하지 않으므로 image_path는 항상 None이다.
"""순수 파이썬 pypdf 기반 PDF 텍스트 추출 어댑터."""
from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader

from document_core.extractors.ports import ExtractedDocument, ExtractedPage
from document_core.shared.errors import CorruptedDocumentError, ResourceLimitError
from document_core.shared.text_normalization import normalize_line_endings, normalize_nfc
from media_contracts.document.v1.schemas import DocumentProcessingOptions

__all__ = ["PyPdfExtractor"]


class PyPdfExtractor:
    """`pypdf.PdfReader`를 사용하는 순수 파이썬 PageExtractorPort 구현체."""

    @property
    def name(self) -> str:
        """추출기 식별 이름."""
        return "pypdf"

    def extract(
        self,
        pdf_path: Path,
        options: DocumentProcessingOptions,
        *,
        render_dir: Path | None = None,
    ) -> ExtractedDocument:
        """pypdf로 페이지별 텍스트를 추출해 ExtractedDocument를 반환한다."""
        _ = render_dir
        try:
            reader = PdfReader(str(pdf_path))
        except Exception as exc:
            raise CorruptedDocumentError(
                f"pypdf가 PDF를 열지 못했습니다: {exc}",
                error_code="DOC_PYPDF_OPEN_FAILED",
                stage="extract",
            ) from exc

        is_encrypted = bool(reader.is_encrypted)
        if is_encrypted and options.reject_encrypted_pdf:
            raise CorruptedDocumentError(
                "암호화된 PDF는 처리할 수 없습니다.",
                error_code="DOC_ENCRYPTED_PDF",
                stage="extract",
            )

        total_pages = len(reader.pages)
        if total_pages <= 0:
            raise CorruptedDocumentError(
                "페이지가 0개인 PDF는 처리할 수 없습니다.",
                error_code="DOC_ZERO_PAGES",
                stage="extract",
            )

        if options.page_range is None:
            page_numbers = range(1, total_pages + 1)
        else:
            start, end = options.page_range
            if start > total_pages:
                raise CorruptedDocumentError(
                    f"요청한 시작 페이지({start})가 문서 전체 페이지 수({total_pages})를 초과합니다.",
                    error_code="DOC_PAGE_RANGE_OUT_OF_BOUNDS",
                    stage="extract",
                )
            page_numbers = range(start, min(end, total_pages) + 1)

        if len(page_numbers) > options.max_pages:
            raise ResourceLimitError(
                f"처리 대상 페이지 수({len(page_numbers)})가 상한({options.max_pages})을 초과했습니다.",
                error_code="DOC_MAX_PAGES_EXCEEDED",
                stage="extract",
            )

        extracted: list[ExtractedPage] = []
        for page_number in page_numbers:
            page = reader.pages[page_number - 1]
            box = page.mediabox
            text = normalize_nfc(normalize_line_endings(page.extract_text() or ""))
            extracted.append(
                ExtractedPage(
                    page_number=page_number,
                    width_pt=float(box.width),
                    height_pt=float(box.height),
                    text=text.strip(),
                    has_images=bool(getattr(page, "images", ())),
                    image_path=None,
                )
            )

        return ExtractedDocument(
            total_pages=total_pages,
            pages=tuple(extracted),
            extractor_name=self.name,
            is_encrypted=is_encrypted,
        )
