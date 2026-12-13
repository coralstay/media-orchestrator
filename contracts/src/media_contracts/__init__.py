# ---
# title: media_contracts
# description: 도큐먼트·이미지 도메인 간 공유 버전 계약 패키지 루트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 게이트웨이·비동기 워커·순수 코어가 동일한 Pydantic v2 계약을 단일 정본으로 공유해 직렬화 불일치를 막는다.
# [동작] 도메인별 버전 하위 패키지(document.v1, image.v1)를 제공한다.
# [확인] contracts/tests 및 document-core/tests 단위 테스트로 검증한다.
# [한계] 현재 버전 1은 도큐먼트 도메인 계약만 구현하며 이미지 도메인은 예약 상태다.
"""도메인별 버전 계약 패키지 루트."""
