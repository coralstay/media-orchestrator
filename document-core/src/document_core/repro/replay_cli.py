# ---
# title: repro_cli
# description: 코어 엔지니어가 운영 실패 번들을 조회·오프라인 재현하는 doc-repro 명령줄 인터페이스
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 백엔드 운영 중 수집된 repro_bundle.tar.gz를 코어 엔지니어가 백엔드 인프라(PostgreSQL·RabbitMQ) 없이
#   단일 명령(doc-repro inspect / doc-repro replay)으로 즉시 재현·진단할 수 있어야 한다.
# [동작] 입력: 서브커맨드(inspect | replay) 및 번들 경로 → 처리: 매니페스트 JSON 출력 또는 파이프라인 재실행 →
#   출력: 표준출력 JSON 리포트 및 종료 코드(0=정상/재현 일치, 1=미재현/오류, 2=사용법 오류).
# [확인] document-core/tests/test_repro_bundle.py에서 inspect·replay CLI 종료 코드와 출력을 단언한다.
# [한계] 실제 외부 vLLM 서버 재현이 필요한 경우 --vllm-url 옵션 추가 확장을 전제로 현재는 로컬 재현에 집중한다.
"""코어 엔지니어용 오프라인 실패 재현 CLI (`doc-repro`)."""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from document_core.repro.failure_bundle import inspect_repro_bundle, replay_repro_bundle

__all__ = ["main"]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="doc-repro",
        description="운영 실패 재현 번들(repro_bundle.tar.gz)을 조회하거나 오프라인에서 재현한다.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    inspect_cmd = sub.add_parser("inspect", help="번들 내부 manifest.json을 안전 검증 후 출력한다.")
    inspect_cmd.add_argument("bundle", type=Path, help="repro_bundle.tar.gz 파일 경로")

    replay_cmd = sub.add_parser("replay", help="동일 입력과 옵션으로 코어 파이프라인을 오프라인 재실행한다.")
    replay_cmd.add_argument("bundle", type=Path, help="repro_bundle.tar.gz 파일 경로")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """`doc-repro` CLI 진입점. 재현 일치 또는 조회 성공 시 0, 불일치·오류 시 1을 반환한다."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    bundle_path: Path = args.bundle
    if not bundle_path.is_file():
        print(json.dumps({"error": f"번들 파일을 찾을 수 없습니다: {bundle_path}"}, ensure_ascii=False), file=sys.stderr)
        return 1

    if args.command == "inspect":
        manifest = inspect_repro_bundle(bundle_path)
        print(manifest.model_dump_json(indent=2))
        return 0

    outcome = replay_repro_bundle(bundle_path)
    payload = {
        "job_id": outcome.manifest.job_id,
        "expected_error_code": outcome.manifest.error_code,
        "replayed_error_code": outcome.replayed_error_code,
        "replayed_succeeded": outcome.replayed_succeeded,
        "reproduced": outcome.reproduced,
        "replayed_error_message": outcome.replayed_error_message,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if outcome.reproduced else 1


if __name__ == "__main__":
    raise SystemExit(main())
