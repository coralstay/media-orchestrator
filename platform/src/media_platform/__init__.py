# ---
# title: media_platform
# description: 게이트웨이와 워커가 단방향으로 공유하는 데이터베이스·스토리지·관찰가능성·환경설정 인프라 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] gateway-fastapi와 worker-document가 서로를 참조하지 않도록 공통 인프라 어댑터를 하위 계층으로 분리해
#   엄격한 단방향 비순환 의존성 그래프(DAG)를 유지한다.
# [동작] settings, storage, observability, db 하위 모듈을 제공한다.
# [확인] tests/architecture/test_architecture_fitness.py에서 계층 방향과 비순환성을 검증한다.
# [한계] 문서 처리 도메인 로직(document_core)이나 HTTP 라우팅(gateway_fastapi)은 이 패키지에 두지 않는다.
"""게이트웨이·워커 공용 플랫폼 인프라 패키지."""
