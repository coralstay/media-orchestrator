# ---
# title: pymupdf_extractor
# description: PyMuPDF 기반 리눅스·구글 클라우드 호환 PDF 텍스트 추출 및 픽셀 상한 보호 PNG 래스터화 어댑터
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] macOS 전용 Apple Vision 대신 리눅스 컨테이너·온프레미스·구글 클라우드 플랫폼에서 고속 동작하는
#   PyMuPDF 기반 추출기를 제공하되, 암호화 PDF·초대형 페이지 픽셀 폭탄·페이지 수 초과를 방어적으로 차단한다.
#   참고: 『굳코드 배드코드』 Ch.4, CWE-400 · CWE-409(압축·픽셀 폭탄), references/oss-src/pymupdf.
# [동작] 입력: PDF 경로·DocumentProcessingOptions·선택적 render_dir → 처리: 암호화·페이지 상한 검사,
#   선택 범위 페이지별 정렬 텍스트 추출, VLM 사용 시 픽셀 상한 검사 후 PNG 원자적 렌더링 → 출력: ExtractedDocument.
# [확인] document-core/tests/test_document_core_pipeline.py에서 정상·다페이지·범위·상한 초과·암호화 PDF를 검증한다.
# [한계] 비밀번호가 필요한 암호화 PDF는 reject_encrypted_pdf=True 기본 정책에서 즉시 영구 오류로 거부한다.
"""PyMuPDF 기반 PDF 텍스트 추출 및 안전 PNG 래스터화 어댑터."""
from __future__ import annotations

from pathlib import Path

import pymupdf

from document_core.extractors.ports import ExtractedDocument, ExtractedPage
from document_core.shared.atomic_io import atomic_write_bytes
from document_core.shared.errors import CorruptedDocumentError, ResourceLimitError
from document_core.shared.text_normalization import normalize_line_endings, normalize_nfc
from media_contracts.document.v1.schemas import DocumentProcessingOptions, VlmBackend

__all__ = ["PyMuPdfExtractor"]


def _resolve_page_indices(total_pages: int, page_range: tuple[int, int] | None) -> range:
    if page_range is None:
        return range(1, total_pages + 1)
    start, end = page_range
    if start > total_pages:
        raise CorruptedDocumentError(
            f"요청한 시작 페이지({start})가 문서 전체 페이지 수({total_pages})를 초과합니다.",
            error_code="DOC_PAGE_RANGE_OUT_OF_BOUNDS",
            stage="extract",
        )
    return range(start, min(end, total_pages) + 1)


def _render_page_png_bounded(
    page: pymupdf.Page,
    *,
    page_number: int,
    dpi: int,
    max_pixels: int,
    render_dir: Path,
) -> Path:  # ---- 1
    scale = dpi / 72.0
    est_width = max(1, int(page.rect.width * scale))
    est_height = max(1, int(page.rect.height * scale))
    est_pixels = est_width * est_height
    if est_pixels > max_pixels:
        raise ResourceLimitError(
            f"{page_number}페이지 래스터 크기({est_width}x{est_height}={est_pixels}px)가 상한({max_pixels}px)을 초과했습니다.",
            error_code="DOC_PIXEL_BOMB_LIMIT",
            stage="extract",
            page_number=page_number,
        )
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
    target = render_dir / f"page_{page_number:04d}.png"
    atomic_write_bytes(target, pixmap.tobytes("png"))
    return target


class PyMuPdfExtractor:  # ---- 2
    """PyMuPDF(`pymupdf`)를 사용하는 PageExtractorPort 구현체."""

    @property
    def name(self) -> str:
        """추출기 식별 이름."""
        return "pymupdf"

    def extract(
        self,
        pdf_path: Path,
        options: DocumentProcessingOptions,
        *,
        render_dir: Path | None = None,
    ) -> ExtractedDocument:
        """PDF를 열어 텍스트를 추출하고 필요 시 페이지 PNG를 렌더링해 ExtractedDocument를 반환한다."""
        try:
            doc = pymupdf.open(pdf_path)
        except Exception as exc:
            raise CorruptedDocumentError(
                f"PyMuPDF가 PDF를 열지 못했습니다: {exc}",
                error_code="DOC_PYMUPDF_OPEN_FAILED",
                stage="extract",
            ) from exc

        with doc:
            is_encrypted = bool(doc.is_encrypted)
            if is_encrypted and (options.reject_encrypted_pdf or doc.needs_pass):
                raise CorruptedDocumentError(
                    "암호화된 PDF는 처리할 수 없습니다.",
                    error_code="DOC_ENCRYPTED_PDF",
                    stage="extract",
                )

            total_pages = doc.page_count
            if total_pages <= 0:
                raise CorruptedDocumentError(
                    "페이지가 0개인 PDF는 처리할 수 없습니다.",
                    error_code="DOC_ZERO_PAGES",
                    stage="extract",
                )

            page_numbers = _resolve_page_indices(total_pages, options.page_range)
            if len(page_numbers) > options.max_pages:
                raise ResourceLimitError(
                    f"처리 대상 페이지 수({len(page_numbers)})가 상한({options.max_pages})을 초과했습니다.",
                    error_code="DOC_MAX_PAGES_EXCEEDED",
                    stage="extract",
                )

            should_render = render_dir is not None and options.vlm_backend != VlmBackend.NONE
            extracted_pages: list[ExtractedPage] = []
            for page_number in page_numbers:
                page = doc.load_page(page_number - 1)
                raw_text = normalize_nfc(normalize_line_endings(page.get_text("text", sort=True)))
                image_path: Path | None = None
                if should_render and render_dir is not None:
                    image_path = _render_page_png_bounded(
                        page,
                        page_number=page_number,
                        dpi=options.render_dpi,
                        max_pixels=options.max_rendered_pixels_per_page,
                        render_dir=render_dir,
                    )
                extracted_pages.append(
                    ExtractedPage(
                        page_number=page_number,
                        width_pt=float(page.rect.width),
                        height_pt=float(page.rect.height),
                        text=raw_text.strip(),
                        has_images=bool(page.get_images(full=False)),
                        image_path=image_path,
                    )
                )

        return ExtractedDocument(
            total_pages=total_pages,
            pages=tuple(extracted_pages),
            extractor_name=self.name,
            is_encrypted=is_encrypted,
        )


# ======== 노트 ========
# 1 픽셀 폭탄 방어 래스터화
#   설명: 초거대 페이지 크기를 가진 악의적 PDF가 DPI 배율로 수 기가바이트 비트맵을 할당하기 전에 예상 픽셀 수로 차단한다.
#   관련: CWE-409, CWE-400
# 2 컨텍스트 매니저 기반 자원 해제
#   설명: with doc 블록으로 MuPDF 네이티브 핸들을 즉시 해제해 장시간 워커 프로세스의 메모리 누수를 방지한다.
#   관련: 『Code Complete 2』 리소스 해제
