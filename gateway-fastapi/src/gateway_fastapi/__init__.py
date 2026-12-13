# ---
# title: gateway_fastapi
# description: 공용 외부 HTTP 게이트웨이 패키지 루트(2단계 구현 예정)
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] A안 공용 게이트웨이(/v1/documents/*, 추후 /v1/images/*) 패키지를 워크스페이스에 정식 등록한다.
# [동작] 2단계에서 FastAPI 앱·라우터·멱등성·스토리지·관계형 데이터베이스 세션을 구성한다.
# [확인] editable install 및 source-header lint --strict . 통과로 확인한다.
# [한계] 현재 1단계에서는 패키지 경계만 선언되어 있다.
"""공용 외부 HTTP 게이트웨이 패키지."""
