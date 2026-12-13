# ---
# title: document_core_pipeline
# description: Stage 0 -> Stage 1 -> Stage 1-B/2 -> Quality -> Stage 3 통합 문서 파이프라인 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 개별 단계 모듈을 단일 진입점(DocumentPipeline)으로 조합하고 정본 4종 산출물 저장을 캡슐화한다.
# [동작] DocumentPipeline과 write_canonical_artifacts 함수를 노출한다.
# [확인] document-core/tests/test_document_core_pipeline.py 종단간 코어 테스트로 검증한다.
# [한계] 비동기 작업 큐 발행과 관계형 데이터베이스 영속화는 worker-document가 담당한다.
"""도큐먼트 코어 통합 파이프라인 패키지."""
from document_core.pipeline.orchestrator import (
    ArtifactPaths,
    DocumentPipeline,
    PipelineOutput,
    write_canonical_artifacts,
)

__all__ = [
    "ArtifactPaths",
    "DocumentPipeline",
    "PipelineOutput",
    "write_canonical_artifacts",
]
