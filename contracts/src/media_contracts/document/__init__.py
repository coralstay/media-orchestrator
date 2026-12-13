# ---
# title: media_contracts_document
# description: 도큐먼트 도메인 버전 계약 상위 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 정규 파이썬 패키지 계층을 유지해 편집 가능 설치(editable install)와 배포 휠에서 일관된 import 경로를 보장한다.
# [동작] 하위 v1 계약 패키지의 네임스페이스 루트 역할을 수행한다.
# [확인] .venv/bin/pytest 및 .venv/bin/doc-repro 실행으로 검증한다.
# [한계] 실제 스키마 정의는 하위 버전 패키지(v1)에 둔다.
"""도큐먼트 도메인 계약 패키지."""
