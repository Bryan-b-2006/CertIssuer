"""Migrations apply cleanly to a fresh database and to a pre-migration (legacy) one."""

import uuid

import pytest
import sqlalchemy as sa
from flask_migrate import upgrade

from app.config import TestingConfig


@pytest.fixture
def file_app(tmp_path, monkeypatch):
    if not TestingConfig.SQLALCHEMY_DATABASE_URI.startswith("sqlite"):
        pytest.skip("migration tests use their own SQLite file")
    monkeypatch.setattr(TestingConfig, "SQLALCHEMY_DATABASE_URI", f"sqlite:///{tmp_path / 'mig.db'}")
    monkeypatch.setattr(TestingConfig, "STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setattr(TestingConfig, "UPLOAD_DIR", str(tmp_path / "uploads"))
    from app.app import create_app
    return create_app("testing")


def test_fresh_upgrade(file_app):
    with file_app.app_context():
        upgrade()
        from app.models.database import db
        tables = set(sa.inspect(db.engine).get_table_names())
        assert {"users", "certificate_batches", "certificates", "jobs", "worker_heartbeats"} <= tables


def test_upgrade_existing_legacy_database(file_app):
    """A database created by the old db.create_all() (no alembic_version table)."""
    from app.models.database import db

    with file_app.app_context():
        with db.engine.begin() as conn:
            conn.execute(sa.text(
                "CREATE TABLE users (id CHAR(32) PRIMARY KEY, username VARCHAR(80) NOT NULL UNIQUE, "
                "password_hash VARCHAR(128) NOT NULL, created_at DATETIME NOT NULL)"))
            conn.execute(sa.text(
                "CREATE TABLE certificate_batches (id CHAR(32) PRIMARY KEY, user_id CHAR(32) NOT NULL "
                "REFERENCES users(id), template_filename VARCHAR(255) NOT NULL, created_at DATETIME NOT NULL)"))
            conn.execute(sa.text(
                "CREATE TABLE certificates (id CHAR(32) PRIMARY KEY, batch_id CHAR(32) NOT NULL, "
                "user_id CHAR(32) NOT NULL, participant_name VARCHAR(200) NOT NULL, file_path VARCHAR(500) NOT NULL, "
                "verification_code CHAR(32) NOT NULL UNIQUE, created_at DATETIME NOT NULL)"))
            uid, bid = uuid.uuid4().hex, uuid.uuid4().hex
            conn.execute(sa.text("INSERT INTO users VALUES (:i, 'olduser', 'x', '2026-01-01 00:00:00')"), {"i": uid})
            conn.execute(sa.text("INSERT INTO certificate_batches VALUES (:b, :u, 't.png', '2026-01-01 00:00:00')"),
                         {"b": bid, "u": uid})

        upgrade()

        from app.models.certificate import CertificateBatch
        from app.models.user import User
        user = User.query.one()
        assert user.username == "olduser" and user.session_version == 1 and user.email is None
        batch = CertificateBatch.query.one()
        assert batch.status == "done" and batch.is_deleted is False
