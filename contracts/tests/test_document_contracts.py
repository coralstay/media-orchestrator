# ---
# title: test_document_contracts
# description: 도큐먼트 v1 계약 상태 머신·옵션 경계·불법 입력 차단 단위 테스트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 작업 상태 머신의 불법 역행 전이와 비정상 처리 옵션(빈 출력 포맷·역전된 페이지 범위·미선언 필드)을
#   계약 계층에서 사전에 차단하는지 검증한다.
# [동작] 상태 전이 행렬과 DocumentProcessingOptions 생성 경계값을 pytest 단언으로 확인한다.
# [확인] .venv/bin/pytest contracts/tests/test_document_contracts.py 실행으로 검증한다.
# [한계] 실제 데이터베이스 행 잠금 동시성 전이는 백엔드 통합 테스트에서 검증한다.
"""도큐먼트 v1 공유 Pydantic 계약 단위 테스트."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from media_contracts.document.v1 import (
    DocumentJobState,
    DocumentProcessingOptions,
    OutputFormat,
    can_transition,
)


@pytest.mark.unit
def test_state_machine_allows_happy_path_and_blocks_terminal_regressions() -> None:
    assert can_transition(DocumentJobState.ACCEPTED, DocumentJobState.QUEUED)
    assert can_transition(DocumentJobState.QUEUED, DocumentJobState.EXTRACTING)
    assert can_transition(DocumentJobState.EXTRACTING, DocumentJobState.STRUCTURING)
    assert can_transition(DocumentJobState.STRUCTURING, DocumentJobState.SUCCEEDED)
    assert can_transition(DocumentJobState.DEAD_LETTER, DocumentJobState.QUEUED)

    assert not can_transition(DocumentJobState.SUCCEEDED, DocumentJobState.QUEUED)
    assert not can_transition(DocumentJobState.REJECTED, DocumentJobState.EXTRACTING)
    assert not can_transition(DocumentJobState.ACCEPTED, DocumentJobState.SUCCEEDED)


@pytest.mark.unit
def test_processing_options_reject_invalid_boundaries_and_deduplicate_formats() -> None:
    opts = DocumentProcessingOptions(
        output_formats=(OutputFormat.PORTABLE_MARKDOWN, OutputFormat.PORTABLE_MARKDOWN, OutputFormat.JSON),
        page_range=(1, 5),
    )
    assert opts.output_formats == (OutputFormat.PORTABLE_MARKDOWN, OutputFormat.JSON)
    assert opts.page_range == (1, 5)

    with pytest.raises(ValidationError):
        DocumentProcessingOptions(output_formats=())

    with pytest.raises(ValidationError):
        DocumentProcessingOptions(page_range=(5, 2))

    with pytest.raises(ValidationError):
        DocumentProcessingOptions(page_range=(0, 3))

    with pytest.raises(ValidationError):
        DocumentProcessingOptions.model_validate({"unknown_field": True})
