# ---
# title: image_contracts_v1
# description: 추후 이미지 처리 도메인 v1 계약 예약 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] A안(공용 게이트웨이 + 도메인 분리)에 따라 이미지 도메인 계약 자리를 도큐먼트 계약과 격리해 예약한다.
# [동작] 현재 단계에서는 스키마를 선언하지 않고 패키지 경계만 유지한다.
# [확인] source-header lint --strict . 통과로 확인한다.
# [한계] 이미지 파이프라인 구현 단계에서 실제 스키마를 채운다.
"""이미지 도메인 버전 1 예약 패키지."""
