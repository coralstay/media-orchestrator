# ---
# title: pdf_audit_models
# description: PDF 위협 감사 도메인의 불변 밸류 타입(LocalPdfAudit·PdfByteInspection·VtVerdict·VerdictStatus)과 ThreatIntelProvider 포트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 문서 입력 게이트에서 PDF 바이트 검사 결과와 해시 평판 판정을 불변 도메인 모델로 고정하고
#   외부 평판 공급자 경계를 프로토콜 포트로 분리하기 위해 coralstay/doctree@dd5ffdc의 감사 모델을 적응 도입한다.
# [동작] VerdictStatus, VtVerdict(is_flagged), PdfByteInspection, LocalPdfInspection, LocalPdfAudit 불변 데이터 모델과
#   ThreatIntelProvider 프로토콜을 제공한다.
# [확인] document-core/tests/test_document_core_pipeline.py 단위 테스트로 검증한다.
# [한계] 이 모듈은 순수 데이터 모델과 프로토콜만 보유하며 입출력·네트워크 구현은 상위 어댑터에 위임한다.
"""PDF 위협 감사 도메인 공유 모델 및 ThreatIntelProvider 포트."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "LocalPdfAudit",
    "LocalPdfInspection",
    "PdfByteInspection",
    "ThreatIntelProvider",
    "VerdictStatus",
    "VtVerdict",
]


class VerdictStatus(StrEnum):
    """해시 평판 조회 상태."""

    CLEAN = "clean"
    MALICIOUS = "malicious"
    SUSPICIOUS = "suspicious"
    NOT_FOUND = "not_found"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class VtVerdict:
    """해시 기반 위협 인텔리전스 조회 결과."""

    sha256: str
    status: VerdictStatus | str
    malicious: int = 0
    suspicious: int = 0
    harmless: int = 0
    undetected: int = 0
    detail: str = ""

    @property
    def is_flagged(self) -> bool:  # ---- 1
        """악성·의심 상태이거나 양성 탐지 건수가 1건 이상이면 True를 반환한다."""
        return (
            self.status in (VerdictStatus.MALICIOUS, VerdictStatus.SUSPICIOUS)
            or self.malicious > 0
            or self.suspicious > 0
        )

    @property
    def is_error(self) -> bool:
        """평판 조회 중 오류가 발생했으면 True를 반환한다."""
        return self.status == VerdictStatus.ERROR


@dataclass(frozen=True, slots=True, eq=False)
class PdfByteInspection:  # ---- 2
    """단일 로컬 PDF의 프레이밍(%PDF-/%%EOF) 및 위험 태그 검사 불변 결과."""

    valid_header: bool
    valid_eof: bool
    dangerous_tags: tuple[str, ...] = ()

    def as_tuple(self) -> tuple[bool, bool, tuple[str, ...]]:
        """검사 결과를 `(valid_header, valid_eof, dangerous_tags)` 3-튜플로 반환한다."""
        return (self.valid_header, self.valid_eof, self.dangerous_tags)

    def __iter__(self) -> Iterator[Any]:
        yield self.valid_header
        yield self.valid_eof
        yield self.dangerous_tags

    def __getitem__(self, index: int | slice) -> Any:
        return self.as_tuple()[index]

    def __len__(self) -> int:
        return 3

    def __eq__(self, other: object) -> bool:
        if isinstance(other, PdfByteInspection):
            return self.as_tuple() == other.as_tuple()
        if isinstance(other, tuple):
            return self.as_tuple() == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.as_tuple())


@dataclass(frozen=True, slots=True)
class LocalPdfInspection:
    """단일 로컬 PDF의 경로·SHA-256·정적 바이트 검사 결과를 묶는 불변 객체."""

    path: Path
    sha256: str
    inspection: PdfByteInspection


@runtime_checkable
class ThreatIntelProvider(Protocol):  # ---- 3
    """해시 기반 위협 인텔리전스 조회 프로바이더 구조적 서브타이핑 인터페이스."""

    __slots__ = ()

    def query_hash(self, sha256: str) -> VtVerdict:
        """64자리 SHA-256 해시에 대한 위협 평판 결과를 반환한다."""
        ...


@dataclass(frozen=True, slots=True)
class LocalPdfAudit:  # ---- 4
    """로컬 PDF 파일 1개의 정적 보안 및 무결성 점검 결과."""

    path: str
    sha256: str
    valid_pdf_header: bool
    valid_pdf_eof: bool
    dangerous_tags: tuple[str, ...] = ()
    vt_verdict: VtVerdict | None = None

    @property
    def is_safe(self) -> bool:
        """헤더·끝표식·위험 태그·평판 결과를 종합해 안전한 PDF인지 판정한다."""
        if not self.valid_pdf_header or not self.valid_pdf_eof:
            return False
        if self.dangerous_tags:
            return False
        if self.vt_verdict is None:
            return True
        return not self.vt_verdict.is_flagged and not self.vt_verdict.is_error


# ======== 노트 ========
# 1 단일 위협 판정 술어
#   설명: 악성·의심 상태와 탐지 건수 판정을 단일 속성에 모아 호출부 간 판정 분기를 막는다.
#   관련: THIRD_PARTY_NOTICES.md
# 2 불변 검사 결과 밸류 타입
#   설명: 이름 기반 필드 접근과 3-튜플 언패킹 호환을 동시에 제공한다.
# 3 프로바이더 포트
#   설명: query_hash 메서드만 요구하는 PEP 544 프로토콜로 외부 평판 어댑터와 테스트 대역을 교체 주입한다.
#   관련: PEP 544
# 4 불변 감사 결과 밸류 타입
#   설명: 헤더·끝표식·위험 태그·평판이 모두 정상이면 True를 반환하며 frozen+slots로 생성 후 변조를 막는다.
