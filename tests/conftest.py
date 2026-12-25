"""
Test fixtures.

Runs on in-memory SQLite by default (no setup needed).  To test
against PostgreSQL, point TEST_DATABASE_URL at an empty database:

    TEST_DATABASE_URL=postgresql://certapp:certapp@localhost:5432/certapp_test pytest
"""

import io
import csv

import bcrypt
import openpyxl
import pytest
from PIL import Image

from app.config import TestingConfig
from app.models.database import db, utcnow

_real_gensalt = bcrypt.gensalt


@pytest.fixture(autouse=True)
def fast_bcrypt(monkeypatch):
    """bcrypt cost 4 instead of 12 keeps the suite fast."""
    monkeypatch.setattr(bcrypt, "gensalt", lambda rounds=12, prefix=b"2b": _real_gensalt(4, prefix))


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(TestingConfig, "STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setattr(TestingConfig, "UPLOAD_DIR", str(tmp_path / "uploads"))
    monkeypatch.setattr(TestingConfig, "MAIL_FILE_DIR", str(tmp_path / "mail"))
    from app.app import create_app

    application = create_app("testing")
    with application.app_context():
        db.drop_all()
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def outbox(app):
    box = app.extensions.setdefault("mail_outbox", [])
    box.clear()
    return box


# ── Factories ───────────────────────────────────────────────────────
def make_user(username="alice", email="alice@example.com", password="password123", verified=True, **kw):
    from app.models.user import User

    user = User(username=username, email=email, **kw)
    user.set_password(password)
    if verified:
        user.email_verified_at = utcnow()
    db.session.add(user)
    db.session.commit()
    return user


def login(client, ident="alice", password="password123"):
    return client.post("/login", data={"login": ident, "password": password})


def png_bytes(width=800, height=600, color=(240, 240, 255), fmt="PNG"):
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, fmt)
    return buf.getvalue()


def xlsx_bytes(rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def csv_bytes(rows):
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8")


DEFAULT_ROWS = [
    ["Name", "Course", "Email"],
    ["Ada Lovelace", "Python 101", "ada@example.com"],
    ["Alan Turing", "Python 101", "alan@example.com"],
    ["Ada Lovelace", "Python 101", ""],
    ["", "Python 101", "nobody@example.com"],
]


def upload(client, rows=None, template=None, data_name="people.xlsx", template_name="design.png", name="Workshop"):
    rows = rows or DEFAULT_ROWS
    data = xlsx_bytes(rows) if data_name.endswith(".xlsx") else csv_bytes(rows)
    return client.post(
        "/upload",
        data={
            "name": name,
            "template": (io.BytesIO(template or png_bytes()), template_name),
            "data": (io.BytesIO(data), data_name),
        },
        content_type="multipart/form-data",
    )


def simple_layout(**overrides):
    layout = {
        "fields": [
            {"column": 0, "x": 100, "y": 200, "width": 600, "height": 80, "font": "Inter",
             "size": 48, "color": "#112233", "align": "center", "fit": True},
            {"column": 1, "x": 100, "y": 320, "width": 600, "height": 50, "font": "Lora",
             "size": 28, "color": "#334455", "align": "left", "fit": True},
        ],
        "qr": {"enabled": True, "x": 650, "y": 450, "size": 120},
        "code": {"enabled": True, "x": 20, "y": 570, "size": 12, "color": "#646464"},
        "email_column": 2,
        "output_format": "png",
    }
    layout.update(overrides)
    return layout
