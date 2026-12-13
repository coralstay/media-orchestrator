# ---
# title: platform_db
# description: SQLAlchemy 2.0 관계형 데이터베이스 모델·세션·저장소 패키지
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] PostgreSQL(운영·통합)과 SQLite(빠른 단위·슬라이스 테스트) 양쪽에서 동일한 ORM 모델과 상태 머신 저장소를 제공한다.
# [동작] models와 repository 모듈의 핵심 클래스를 재수출한다.
# [확인] gateway-fastapi/tests 및 tests/integration에서 스키마·상태 전이·동시성 갱신을 검증한다.
# [한계] 운영 배포 전에는 반드시 Alembic 마이그레이션으로 PostgreSQL 스키마를 적용해야 한다.
"""관계형 데이터베이스 ORM 모델 및 작업 저장소 패키지."""
from media_platform.db.models import (
    Base,
    DocumentJobRow,
    DocumentPageRow,
    FailureReproBundleRow,
    JobAttemptRow,
)
from media_platform.db.repository import (
    DocumentJobRepository,
    create_db_engine,
    create_session_factory,
)

__all__ = [
    "Base",
    "DocumentJobRepository",
    "DocumentJobRow",
    "DocumentPageRow",
    "FailureReproBundleRow",
    "JobAttemptRow",
    "create_db_engine",
    "create_session_factory",
]
