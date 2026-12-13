# ---
# title: coralstay_proto_pkg
# description: Protocol Buffers v3(coralstay.*) 자동 생성 계약 루트 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] protoc이 생성하는 coralstay.document.v1 스텁을 표준 파이썬 패키지로 임포트할 수 있게 한다.
# [동작] coralstay 네임스페이스 패키지를 선언한다.
# [확인] make proto-gen 및 worker-document/tests/test_grpc_engine_slice.py로 검증한다.
# [한계] 하위 *_pb2.py 생성물은 수동 편집하지 않는다.
"""Protocol Buffers v3 생성 계약 루트 패키지(`coralstay`)."""
from __future__ import annotations
