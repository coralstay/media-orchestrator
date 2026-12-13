# ---
# title: alembic_0002_production_audit_and_locks
# description: 관리자 감사 로그(admin_audit_logs)·분산 스케줄 잠금(distributed_locks)·유지보수 복합 인덱스 추가 마이그레이션
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 운영 환경에서 관리자 민감 작업(/redrive, 유지보수)의 동일 트랜잭션 감사 추적,
#   다중 인스턴스 스케줄 중복 방지(ShedLock 패턴), 좀비 작업 회수·보존기간 정리의 풀스캔 방지를 스키마 수준에서 강제한다.
# [동작] admin_audit_logs, distributed_locks 테이블 및 ix_document_jobs_state_updated 복합 인덱스를 생성·롤백한다.
# [확인] alembic upgrade head 및 tests/integration/test_postgres_minio_integration.py로 검증한다.
# [한계] 기존 행 데이터 백필은 필요하지 않으며 무중단 추가 전용 마이그레이션이다.
"""관리자 감사 로그 · 분산 잠금(ShedLock) · 유지보수 인덱스 추가.

Revision ID: 0002_production_audit_and_locks
Revises: 0001_initial_document_schema
Create Date: 2026-12-14 03:45:00+00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0002_production_audit_and_locks"
down_revision: str | None = "0001_initial_document_schema"
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    """감사 로그 · 분산 잠금 테이블과 유지보수 조회용 복합 인덱스를 생성한다."""
    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("actor_principal", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=32), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_admin_audit_logs_created", "admin_audit_logs", ["created_at", "id"])
    op.create_index("ix_admin_audit_logs_target", "admin_audit_logs", ["target_type", "target_id"])

    op.create_table(
        "distributed_locks",
        sa.Column("name", sa.String(length=64), primary_key=True),
        sa.Column("lock_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_by", sa.String(length=255), nullable=False),
    )

    op.create_index("ix_document_jobs_state_updated", "document_jobs", ["state", "updated_at"])


def downgrade() -> None:
    """추가된 유지보수 인덱스와 테이블을 역순으로 제거한다."""
    op.drop_index("ix_document_jobs_state_updated", table_name="document_jobs")
    op.drop_table("distributed_locks")
    op.drop_index("ix_admin_audit_logs_target", table_name="admin_audit_logs")
    op.drop_index("ix_admin_audit_logs_created", table_name="admin_audit_logs")
    op.drop_table("admin_audit_logs")
