# ---
# title: coralstay_document_proto_pkg
# description: Protocol Buffers v3(coralstay.document.*) 도메인 계약 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 도큐먼트 도메인 Protobuf/gRPC 계약을 이미지 도메인(coralstay.image.*)과 네임스페이스 차원에서 분리한다.
# [동작] coralstay.document 하위 패키지를 선언한다.
# [확인] make proto-gen 및 gRPC 슬라이스 테스트로 검증한다.
# [한계] 생성물 스텁은 make proto-gen으로만 갱신한다.
"""도큐먼트 도메인 Protocol Buffers v3 패키지(`coralstay.document`)."""
from __future__ import annotations
