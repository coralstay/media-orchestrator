# ---
# title: document_core_errors
# description: 재시도·실패 격리 대기열 정책과 직결되는 도큐먼트 코어 표준 예외 계층
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# upstream: coralstay/doctree@dd5ffdc
# ---
# [왜] 저수준 예외 문자열을 워커가 추측해 분기하면 영구 오류를 무한 재시도하거나 일시 오류를 즉시 폐기하는 사고가 난다.
#   coralstay/doctree@dd5ffdc(src/doctree/runtime_env/boundary_errors.py)의 경계 예외 사상을 확장해
#   일시 오류(재시도)와 영구·보안 오류(즉시 실패 격리)를 타입 계층으로 강제한다.
#   참고: 『데이터 중심 어플리케이션 설계』 Ch.8, 『굳코드 배드코드』 Ch.4(명확한 오류 계약).
# [동작] 모든 코어 예외가 error_code, category(ErrorCategory), stage, page_number, retry_after_seconds 메타데이터를 보유한다.
# [확인] document-core/tests/test_document_core_pipeline.py에서 각 예외 분류와 재시도 가능 여부를 단언한다.
# [한계] 웹 HTTP 상태 코드 매핑은 게이트웨이 계층(gateway-fastapi)이 이 예외 계층을 읽어 수행한다.
"""도큐먼트 코어 표준 예외 계층(일시 오류 · 영구 오류 · 보안 차단)."""
from __future__ import annotations

from media_contracts.document.v1.schemas import ErrorCategory

__all__ = [
    "CorruptedDocumentError",
    "DocumentCoreError",
    "InferenceBoundaryError",
    "PermanentDocumentError",
    "ResourceLimitError",
    "SecurityRejectedError",
    "StorageBoundaryError",
    "TransientDocumentError",
]


class DocumentCoreError(Exception):  # ---- 1
    """모든 도큐먼트 코어 도메인 예외의 최상위 기반 클래스."""

    default_category: ErrorCategory = ErrorCategory.PERMANENT
    default_code: str = "DOC_CORE_ERROR"

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        category: ErrorCategory | None = None,
        stage: str = "unknown",
        page_number: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.error_code = error_code or self.default_code
        self.category = category or self.default_category
        self.stage = stage
        self.page_number = page_number
        self.retry_after_seconds = retry_after_seconds

    @property
    def is_retryable(self) -> bool:
        """일시적 오류로 분류되어 지수 백오프 재시도가 타당한지 반환한다."""
        return self.category == ErrorCategory.TRANSIENT


class TransientDocumentError(DocumentCoreError):  # ---- 2
    """외부 추론 서버 과부하·일시 단절·타임아웃 등 재시도로 회복 가능한 일시 오류."""

    default_category = ErrorCategory.TRANSIENT
    default_code = "DOC_TRANSIENT_ERROR"


class PermanentDocumentError(DocumentCoreError):  # ---- 3
    """재시도해도 결과가 바뀌지 않는 영구 오류(즉시 실패 격리 대기열 이동 대상)."""

    default_category = ErrorCategory.PERMANENT
    default_code = "DOC_PERMANENT_ERROR"


class SecurityRejectedError(PermanentDocumentError):
    """위험 PDF 태그(/JavaScript, /Launch 등), 심볼릭 링크 탈출, 경로 탈출 등 보안 정책 위반 차단."""

    default_category = ErrorCategory.SECURITY_BLOCKED
    default_code = "DOC_SECURITY_REJECTED"


class CorruptedDocumentError(PermanentDocumentError):
    """헤더/끝표식 누락, 손상된 PDF 구조, 암호화 문서 등 파싱 불가능 입력 오류."""

    default_code = "DOC_CORRUPTED_INPUT"


class ResourceLimitError(PermanentDocumentError):
    """파일 크기·페이지 수·픽셀 폭탄 상한을 초과한 입력 차단 오류."""

    default_code = "DOC_RESOURCE_LIMIT_EXCEEDED"


class InferenceBoundaryError(TransientDocumentError):
    """vLLM·Gemini 등 비전 언어 모델 추론 서버 경계 오류(HTTP 상태에 따라 category 재지정 가능)."""

    default_code = "DOC_INFERENCE_BOUNDARY_ERROR"


class StorageBoundaryError(TransientDocumentError):
    """로컬 파일시스템·객체 스토리지 입출력 경계 오류."""

    default_code = "DOC_STORAGE_BOUNDARY_ERROR"


# ======== 노트 ========
# 1 구조화 도메인 예외 기반
#   설명: 오류 코드·분류·실패 단계·페이지 번호를 예외 객체에 직접 실어 워커와 실패 재현 번들이 문자열 파싱 없이 결정론적으로 분기한다.
#   관련: THIRD_PARTY_NOTICES.md, 『굳코드 배드코드』 Ch.4
# 2 재시도 가능 일시 오류
#   설명: vLLM 429/503, 네트워크 타임아웃, 스토리지 일시 단절 시 지수 백오프 + 지터 재시도를 트리거한다.
# 3 비재시도 영구 오류
#   설명: 손상 PDF·암호화 PDF·용량 초과·보안 차단은 불필요한 워커 재시도를 막고 즉시 실패 격리 대기열로 보낸다.
