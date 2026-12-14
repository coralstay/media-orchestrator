# ---
# title: gateway_export_openapi
# description: FastAPI 앱의 OpenAPI 3.1 계약 스펙을 결정론적 JSON으로 내보내는 스크립트
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 커밋된 OpenAPI 계약 파일(contracts/openapi/document-v1.openapi.json)과 런타임 FastAPI 스펙의
#   일치를 계약 테스트(L4)로 강제해 API 변경 드리프트를 차단한다.
# [동작] 메모리 대역 컨테이너로 앱을 생성해 app.openapi() JSON을 지정 경로에 원자적으로 기록한다.
# [확인] make contract-update 및 make test-contract 통과로 검증한다.
# [한계] OpenAPI 스키마 구조만 내보내며 실행 시점 비즈니스 의미는 통합·E2E 테스트가 검증한다.
"""OpenAPI 계약 파일 생성 CLI (`python -m gateway_fastapi.export_openapi`)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from gateway_fastapi.app import create_app
from gateway_fastapi.routes.documents import GatewayContainer
from gateway_fastapi.task_dispatcher import InMemoryTaskDispatcher
from media_platform.db.repository import DocumentJobRepository, create_db_engine, create_session_factory
from media_platform.settings import PlatformSettings
from media_platform.storage import LocalFilesystemStorage

__all__ = ["build_openapi_dict", "main"]


def build_openapi_dict() -> dict[str, object]:
    """외부 인프라 연결 없이 FastAPI 앱의 OpenAPI 스키마 사전을 생성한다."""
    with tempfile.TemporaryDirectory(prefix="openapi_export_") as tmp:
        settings = PlatformSettings(database_url="sqlite:///:memory:", local_storage_dir=Path(tmp))
        repo = DocumentJobRepository(create_session_factory(create_db_engine(settings.database_url)))
        try:
            repo.ensure_schema()
            container = GatewayContainer(
                settings=settings,
                repo=repo,
                storage=LocalFilesystemStorage(Path(tmp)),
                dispatcher=InMemoryTaskDispatcher(),
            )
            app = create_app(container)
            return dict(app.openapi())
        finally:
            repo.dispose()


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print("사용법: python -m gateway_fastapi.export_openapi <출력경로>", file=sys.stderr)
        return 2
    out_path = Path(args[0])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(build_openapi_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
