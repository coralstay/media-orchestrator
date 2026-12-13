# ---
# title: gateway_routes_init
# description: 공용 HTTP 게이트웨이 도메인별 라우터 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] A안(공용 게이트웨이 + 도메인 분리)에 따라 /v1/documents 라우터와 추후 /v1/images 라우터를 독립 모듈로 분리한다.
# [동작] documents 라우터를 제공한다.
# [확인] gateway-fastapi/tests 슬라이스 테스트로 엔드포인트 동작을 검증한다.
# [한계] 이미지 라우터는 추후 이미지 파이프라인 단계에서 추가한다.
"""게이트웨이 도메인별 라우터 패키지."""
