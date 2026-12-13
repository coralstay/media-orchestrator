# ---
# title: extractor_ports
# description: 1단계 PDF 페이지 추출·래스터화 추상 포트(PageExtractorPort) 및 불변 결과 모델
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 코어 파이프라인이 특정 PDF 라이브러리(PyMuPDF·pypdf·Docling)에 직접 결합하지 않도록
#   PEP 544 구조적 서브타이핑 포트로 경계를 고정한다.
#   참고: 『만들면서 배우는 클린아키텍처』 Ch.4(Ports & Adapters), 『클린 소프트웨어』 DIP, PEP 544.
# [동작] ExtractedPage, ExtractedDocument 불변 데이터클래스와 PageExtractorPort 프로토콜을 선언한다.
# [확인] document-core/tests/test_document_core_pipeline.py에서 어댑터 교체 가능성을 검증한다.
# [한계] 스캔 이미지 문서의 광학 문자 인식 보강은 추출기 출력 뒤의 2단 비전 언어 모델 계층이 담당한다.
"""1단계 문서 추출기 추상 포트 및 결과 모델."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from document_core.shared.errors import CorruptedDocumentError, ResourceLimitError
from media_contracts.document.v1.schemas import DocumentProcessingOptions

__all__ = [
    "ExtractedDocument",
    "ExtractedPage",
    "PageExtractorPort",
    "resolve_bounded_page_numbers",
]


@dataclass(frozen=True, slots=True)
class ExtractedPage:
    """단일 PDF 페이지에서 추출한 정규화 텍스트·기하 크기·선택적 래스터 이미지 경로."""

    page_number: int
    width_pt: float
    height_pt: float
    text: str
    has_images: bool = False
    image_path: Path | None = None


@dataclass(frozen=True, slots=True)
class ExtractedDocument:
    """단일 PDF 문서의 전체 페이지 수와 선택 범위 추출 페이지 목록."""

    total_pages: int
    pages: tuple[ExtractedPage, ...]
    extractor_name: str
    is_encrypted: bool = False


@runtime_checkable
class PageExtractorPort(Protocol):  # ---- 1
    """PDF 페이지 텍스트 추출 및 선택적 PNG 래스터화 추상 프로토콜."""

    __slots__ = ()

    @property
    def name(self) -> str:
        """추출기 식별 이름."""
        ...

    def extract(
        self,
        pdf_path: Path,
        options: DocumentProcessingOptions,
        *,
        render_dir: Path | None = None,
    ) -> ExtractedDocument:
        """PDF에서 페이지 텍스트와(필요 시) 페이지 PNG 이미지를 추출해 반환한다."""
        ...


def resolve_bounded_page_numbers(total_pages: int, options: DocumentProcessingOptions) -> range:
    """문서 전체 페이지 수와 처리 옵션(page_range · max_pages)을 검증해 추출 페이지 범위를 반환한다."""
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
    return page_numbers


# ======== 노트 ========
# 1 추출기 추상 포트
#   설명: 파이프라인 오케스트레이터는 이 프로토콜에만 의존하므로 PyMuPDF·pypdf·Docling·테스트 대역을 코드 수정 없이 교체한다.
#   관련: PEP 544, 『만들면서 배우는 클린아키텍처』 Ch.4
