# ---
# title: document_contracts_v1
# description: 도큐먼트 도메인 v1 계약 패키지 진입점
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 도큐먼트 작업 상태·옵션·산출물·실패 재현 번들 계약을 버전 경계(v1) 아래에 명시적으로 노출한다.
# [동작] schemas 모듈의 핵심 불변 계약 타입을 재수출한다.
# [확인] document-core/tests 단위 테스트에서 직렬화·상태 전이 검증으로 확인한다.
# [한계] 호환되지 않는 스키마 변경 시 v2 패키지를 신설해야 한다.
"""도큐먼트 도메인 버전 1 공유 계약."""
from media_contracts.document.v1.schemas import (
    VALID_STATE_TRANSITIONS,
    CanonicalDocument,
    CanonicalPage,
    DocumentChunk,
    DocumentJobState,
    DocumentProcessingOptions,
    ErrorCategory,
    ExtractorBackend,
    FailureReproManifest,
    OutputFormat,
    PageQualitySummary,
    StageTelemetry,
    VlmBackend,
    can_transition,
)

__all__ = [
    "VALID_STATE_TRANSITIONS",
    "CanonicalDocument",
    "CanonicalPage",
    "DocumentChunk",
    "DocumentJobState",
    "DocumentProcessingOptions",
    "ErrorCategory",
    "ExtractorBackend",
    "FailureReproManifest",
    "OutputFormat",
    "PageQualitySummary",
    "StageTelemetry",
    "VlmBackend",
    "can_transition",
]
