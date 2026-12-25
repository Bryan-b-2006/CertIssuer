"""Baseline: the schema created by the original db.create_all()

Idempotent: on databases that already have these tables (created
before migrations existed) it only adds what is missing, so
`flask db upgrade` works on both fresh and existing installs.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-25
"""
import sqlalchemy as sa
from alembic import op

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def _tables():
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade():
    tables = _tables()

    if "users" not in tables:
        op.create_table(
            "users",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("username", sa.String(80), nullable=False),
            sa.Column("password_hash", sa.String(128), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_users_username", "users", ["username"], unique=True)

    if "certificate_batches" not in tables:
        op.create_table(
            "certificate_batches",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("template_filename", sa.String(255), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_index("ix_certificate_batches_user_id", "certificate_batches", ["user_id"])
    else:
        columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("certificate_batches")}
        if "is_deleted" not in columns:
            op.add_column(
                "certificate_batches",
                sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
            )

    if "certificates" not in tables:
        op.create_table(
            "certificates",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("batch_id", sa.Uuid(), sa.ForeignKey("certificate_batches.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("participant_name", sa.String(200), nullable=False),
            sa.Column("file_path", sa.String(500), nullable=False),
            sa.Column("verification_code", sa.Uuid(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_certificates_batch_id", "certificates", ["batch_id"])
        op.create_index("ix_certificates_user_id", "certificates", ["user_id"])
        op.create_index("ix_certificates_verification_code", "certificates", ["verification_code"], unique=True)


def downgrade():
    op.drop_table("certificates")
    op.drop_table("certificate_batches")
    op.drop_table("users")
