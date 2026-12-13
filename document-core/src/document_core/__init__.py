# ---
# title: document_core
# description: 웹·큐·데이터베이스 의존성 없이 독립 실행되는 순수 도큐먼트 처리 코어 엔진 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 코어 문서 처리 엔진과 백엔드 오케스트레이션(FastAPI·Celery·PostgreSQL)을 엄격히 분리해
#   운영 실패 번들을 코어 팀이 오프라인에서 100% 재현하고 단위·속성 테스트를 빠르게 돌릴 수 있게 한다.
# [동작] ENGINE_VERSION 상수와 하위 도메인 패키지(shared, ingestion, extractors, vlm, quality, structuring, pipeline, repro)를 제공한다.
# [확인] document-core/tests 전체 테스트 통과로 검증한다.
# [한계] 비동기 큐·관계형 데이터베이스·HTTP 서버 계층은 gateway-fastapi와 worker-document에 둔다.
"""순수 도큐먼트 처리 코어 엔진 패키지."""
from __future__ import annotations

ENGINE_VERSION: str = "0.1.0"

__all__ = ["ENGINE_VERSION"]
