"""Consumer release: accounts, batch workflow, multi-field layouts, email, revocation, jobs

Revision ID: 0002_consumer_release
Revises: 0001_baseline
Create Date: 2026-11-25
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_consumer_release"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None

JSONType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade():
    bind = op.get_bind()

    # ── users ───────────────────────────────────────────────────────
    op.add_column("users", sa.Column("email", sa.String(254), nullable=True))
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("display_name", sa.String(120), nullable=True))
    op.add_column("users", sa.Column("session_version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("users", sa.Column("failed_logins", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    duplicates = bind.execute(sa.text(
        "SELECT lower(username) FROM users GROUP BY lower(username) HAVING count(*) > 1"
    )).fetchall()
    if duplicates:
        names = ", ".join(row[0] for row in duplicates[:10])
        raise RuntimeError(
            "Cannot enforce case-insensitive usernames: these usernames exist with different "
            f"capitalisation: {names}. Rename the duplicates, then rerun `flask db upgrade`."
        )
    op.create_index("uq_users_username_lower", "users", [sa.text("lower(username)")], unique=True)

    # ── certificate_batches ─────────────────────────────────────────
    op.add_column("certificate_batches", sa.Column("name", sa.String(120), nullable=True))
    op.add_column("certificate_batches", sa.Column("status", sa.String(20), nullable=False, server_default="done"))
    op.add_column("certificate_batches", sa.Column("layout", JSONType, nullable=True))
    op.add_column("certificate_batches", sa.Column("output_format", sa.String(8), nullable=False, server_default="png"))
    op.add_column("certificate_batches", sa.Column("template_path", sa.String(500), nullable=True))
    op.add_column("certificate_batches", sa.Column("source_path", sa.String(500), nullable=True))
    op.add_column("certificate_batches", sa.Column("source_headers", JSONType, nullable=True))
    op.add_column("certificate_batches", sa.Column("source_row_count", sa.Integer(), nullable=True))
    op.add_column("certificate_batches", sa.Column("progress_done", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("certificate_batches", sa.Column("progress_total", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("certificate_batches", sa.Column("error", sa.Text(), nullable=True))
    op.add_column("certificate_batches", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_certificate_batches_status", "certificate_batches", ["status"])

    # ── certificates ────────────────────────────────────────────────
    op.add_column("certificates", sa.Column("row_index", sa.Integer(), nullable=True))
    op.add_column("certificates", sa.Column("fields", JSONType, nullable=True))
    op.add_column("certificates", sa.Column("recipient_email", sa.String(254), nullable=True))
    op.add_column("certificates", sa.Column("email_status", sa.String(16), nullable=False, server_default="none"))
    op.add_column("certificates", sa.Column("email_error", sa.String(300), nullable=True))
    op.add_column("certificates", sa.Column("emailed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("certificates", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("certificates", sa.Column("revoked_reason", sa.String(300), nullable=True))
    op.create_index("uq_certificates_batch_row", "certificates", ["batch_id", "row_index"], unique=True)

    # ── jobs ────────────────────────────────────────────────────────
    op.create_table(
        "jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(100), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_jobs_status_run_after", "jobs", ["status", "run_after"])

    op.create_table(
        "worker_heartbeats",
        sa.Column("worker_id", sa.String(100), primary_key=True),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    op.drop_table("worker_heartbeats")
    op.drop_index("ix_jobs_status_run_after", table_name="jobs")
    op.drop_table("jobs")

    op.drop_index("uq_certificates_batch_row", table_name="certificates")
    for col in ("revoked_reason", "revoked_at", "emailed_at", "email_error", "email_status",
                "recipient_email", "fields", "row_index"):
        op.drop_column("certificates", col)

    op.drop_index("ix_certificate_batches_status", table_name="certificate_batches")
    for col in ("updated_at", "error", "progress_total", "progress_done", "source_row_count",
                "source_headers", "source_path", "template_path", "output_format", "layout",
                "status", "name"):
        op.drop_column("certificate_batches", col)

    op.drop_index("uq_users_username_lower", table_name="users")
    op.drop_index("ix_users_email", table_name="users")
    for col in ("locked_until", "failed_logins", "session_version", "display_name",
                "email_verified_at", "email"):
        op.drop_column("users", col)
