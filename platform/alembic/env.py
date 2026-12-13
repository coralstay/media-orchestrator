# ---
# title: alembic_env
# description: PostgreSQL 스키마 버전 관리를 위한 Alembic 마이그레이션 실행 환경
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 운영 PostgreSQL 스키마 변경을 수동 SQL이 아니라 버전화된 Alembic 마이그레이션으로 추적·재현한다.
# [동작] MEDIA_ORCH_DATABASE_URL 환경 변수와 Base.metadata를 연결해 온라인/오프라인 마이그레이션을 실행한다.
# [확인] docker-compose PostgreSQL 통합 테스트에서 alembic upgrade head를 실행해 검증한다.
# [한계] 다중 리전 무중단 확장/축소(Expand-Contract) DDL 전략은 운영 절차 문서를 따른다.
"""Alembic 마이그레이션 환경 설정 스크립트."""
from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from media_platform.db.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

db_url = os.environ.get("MEDIA_ORCH_DATABASE_URL")
if db_url:
    config.set_main_option("sqlalchemy.url", db_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """오프라인 SQL 생성 모드로 마이그레이션을 실행한다."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """실제 데이터베이스 연결을 열어 온라인 마이그레이션을 실행한다."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
