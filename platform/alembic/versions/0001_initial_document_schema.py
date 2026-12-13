# ---
# title: alembic_0001_initial_document_schema
# description: 제3정규형(3NF) 9개 정규화 테이블 초기 PostgreSQL 마이그레이션
# authors: [coralstay]
# license: AGPL-3.0-only
# status: draft
# created_date: '2026-12-14'
# updated_date: '2026-12-14'
# ---
# [왜] 1NF 위반(JSON·반복 컬럼)과 3NF 이행 종속성(source_sha256, error_code)을 제거한 3NF 스키마를
#   PostgreSQL에 재현 가능하게 생성·롤백하기 위해 Alembic 초기 리비전을 정의한다.
# [동작] source_documents, error_catalog, document_jobs, document_job_requested_formats, document_artifacts,
#   document_pages, document_page_rule_failures, job_attempts, failure_repro_bundles 테이블과 인덱스를 생성한다.
# [확인] tests/integration/test_postgres_minio_integration.py 및 docker-compose migrate 컨테이너 실행으로 검증한다.
# [한계] 초기 스키마 배포 전용이며 이후 변경은 신규 리비전 파일로 추가한다.
"""제3정규형(3NF) 도큐먼트 처리 백엔드 초기 스키마.

Revision ID: 0001_initial_document_schema
Revises:
Create Date: 2026-12-14 00:00:00+00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial_document_schema"
down_revision: str | None = None
branch_labels: tuple[str, ...] | None = None
depends_on: tuple[str, ...] | None = None


def upgrade() -> None:
    """제3정규형(3NF) 테이블 9종과 외래키·복합 인덱스를 생성한다."""
    op.create_table(
        "source_documents",
        sa.Column("sha256", sa.String(length=64), primary_key=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "error_catalog",
        sa.Column("error_code", sa.String(length=64), primary_key=True),
        sa.Column("error_category", sa.String(length=32), nullable=False),
        sa.Column("retryable", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("default_http_status", sa.Integer(), nullable=False, server_default="500"),
    )

    op.create_table(
        "document_jobs",
        sa.Column("job_id", sa.String(length=64), primary_key=True),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("idempotency_request_hash", sa.String(length=64), nullable=True),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("etag_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_sha256", sa.String(length=64), sa.ForeignKey("source_documents.sha256", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_filename", sa.String(length=512), nullable=False),
        sa.Column("extractor", sa.String(length=32), nullable=False),
        sa.Column("vlm_backend", sa.String(length=32), nullable=False),
        sa.Column("vlm_model", sa.String(length=200), nullable=False),
        sa.Column("max_file_bytes", sa.Integer(), nullable=False),
        sa.Column("max_pages", sa.Integer(), nullable=False),
        sa.Column("render_dpi", sa.Integer(), nullable=False),
        sa.Column("max_rendered_pixels_per_page", sa.Integer(), nullable=False),
        sa.Column("reject_dangerous_pdf", sa.Boolean(), nullable=False),
        sa.Column("reject_encrypted_pdf", sa.Boolean(), nullable=False),
        sa.Column("enable_quality_gate", sa.Boolean(), nullable=False),
        sa.Column("vlm_timeout_seconds", sa.Float(), nullable=False),
        sa.Column("engine_version", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), sa.ForeignKey("error_catalog.error_code", ondelete="RESTRICT"), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("queue_wait_ms", sa.Float(), nullable=True),
        sa.Column("total_duration_ms", sa.Float(), nullable=True),
        sa.Column("peak_rss_mb", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_document_jobs_trace_id", "document_jobs", ["trace_id"])
    op.create_index("ix_document_jobs_state_created", "document_jobs", ["state", "created_at"])
    op.create_index("ix_document_jobs_source_sha256", "document_jobs", ["source_sha256"])

    op.create_table(
        "document_job_requested_formats",
        sa.Column("job_id", sa.String(length=64), sa.ForeignKey("document_jobs.job_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("output_format", sa.String(length=32), primary_key=True),
    )

    op.create_table(
        "document_artifacts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(length=64), sa.ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False),
        sa.Column("output_format", sa.String(length=32), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("media_type", sa.String(length=128), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("job_id", "output_format", name="uq_document_artifacts_job_format"),
    )
    op.create_index("ix_document_artifacts_job_id", "document_artifacts", ["job_id"])

    op.create_table(
        "document_pages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(length=64), sa.ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("repetition_loop", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reading_order_nid", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("escalated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("vlm_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0.0"),
        sa.UniqueConstraint("job_id", "page_number", name="uq_document_pages_job_page"),
    )
    op.create_index("ix_document_pages_job_id", "document_pages", ["job_id"])

    op.create_table(
        "document_page_rule_failures",
        sa.Column("page_id", sa.Integer(), sa.ForeignKey("document_pages.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("rule_code", sa.String(length=64), primary_key=True),
    )

    op.create_table(
        "job_attempts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("job_id", sa.String(length=64), sa.ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("worker_hostname", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_code", sa.String(length=64), sa.ForeignKey("error_catalog.error_code", ondelete="RESTRICT"), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("peak_rss_mb", sa.Float(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("job_id", "attempt_number", name="uq_job_attempts_job_num"),
    )
    op.create_index("ix_job_attempts_job_id", "job_attempts", ["job_id"])

    op.create_table(
        "failure_repro_bundles",
        sa.Column("bundle_id", sa.String(length=64), primary_key=True),
        sa.Column("job_id", sa.String(length=64), sa.ForeignKey("document_jobs.job_id", ondelete="CASCADE"), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("failed_stage", sa.String(length=64), nullable=False),
        sa.Column("error_code", sa.String(length=64), sa.ForeignKey("error_catalog.error_code", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_failure_repro_bundles_job_id", "failure_repro_bundles", ["job_id"])
    op.create_index("ix_failure_repro_bundles_error_code", "failure_repro_bundles", ["error_code"])


def downgrade() -> None:
    """역순으로 3NF 테이블 9종을 삭제한다."""
    op.drop_table("failure_repro_bundles")
    op.drop_table("job_attempts")
    op.drop_table("document_page_rule_failures")
    op.drop_table("document_pages")
    op.drop_table("document_artifacts")
    op.drop_table("document_job_requested_formats")
    op.drop_table("document_jobs")
    op.drop_table("error_catalog")
    op.drop_table("source_documents")
