# ---
# title: document_core_shared
# description: 도큐먼트 코어 공용 예외 계층·원자적 입출력·텍스트 정규화 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 모든 코어 계층이 공유하는 리프 유틸리티와 표준 예외 계층을 순환 의존 없이 한곳에 모은다.
# [동작] errors, atomic_io, text_normalization 모듈을 제공한다.
# [확인] document-core/tests 단위 테스트로 검증한다.
# [한계] 네트워크·데이터베이스·큐 구현은 포함하지 않는다.
"""도큐먼트 코어 공용 리프 유틸리티 패키지."""
