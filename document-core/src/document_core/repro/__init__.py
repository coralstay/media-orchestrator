# ---
# title: document_core_repro
# description: 운영 실패 케이스를 코어 팀에 전달해 오프라인 재현하는 실패 번들·CLI 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 운영 환경에서 발생한 문서 파싱·보안·추론 실패를 코어 엔지니어가 로컬에서 한 번의 명령으로
#   동일 입력·옵션·엔진 버전으로 재현할 수 있게 한다.
# [동작] create_repro_bundle, inspect_repro_bundle, replay_repro_bundle 및 doc-repro CLI를 제공한다.
# [확인] document-core/tests/test_repro_bundle.py에서 번들 생성·검증·TarSlip 차단·오프라인 재현을 확인한다.
# [한계] 입력 원본이 매우 큰 경우(기본 25MiB 초과) 원본 바이트 첨부 대신 SHA-256 포인터만 기록할 수 있다.
"""운영 실패 재현 번들 패키징 및 오프라인 재현 패키지."""
from document_core.repro.failure_bundle import (
    ReplayOutcome,
    create_repro_bundle,
    inspect_repro_bundle,
    replay_repro_bundle,
)

__all__ = [
    "ReplayOutcome",
    "create_repro_bundle",
    "inspect_repro_bundle",
    "replay_repro_bundle",
]
