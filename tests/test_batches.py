import io
import json
import os
import zipfile

from PIL import Image

from app.jobs import handlers  # noqa: F401 — registers job handlers
from app.jobs.queue import run_pending
from app.models.certificate import CertificateBatch, Certificate
from app.models.database import db
from app.models.job import Job
from app.services import storage
from tests.conftest import make_user, login, upload, simple_layout, png_bytes


def _setup(client):
    make_user()
    login(client)
    resp = upload(client)
    assert resp.status_code == 302, resp.data
    return CertificateBatch.query.one()


def _generate(client, batch, layout=None, run=True):
    resp = client.post(f"/batch/{batch.id}/generate", data={
        "name": "Python Workshop", "layout": json.dumps(layout or simple_layout()),
    })
    if run:
        run_pending()
    return resp


# ── Upload validation ───────────────────────────────────────────────
def test_upload_creates_draft(client):
    batch = _setup(client)
    assert batch.status == "draft"
    assert batch.source_headers == ["Name", "Course", "Email"]
    assert batch.source_row_count == 4
    assert os.path.isfile(storage.abs_path(batch.template_path))
    assert client.get(f"/batch/{batch.id}/edit").status_code == 200
    assert client.get(f"/batch/{batch.id}/template").mimetype == "image/png"


def test_upload_rejects_bad_files(client):
    make_user()
    login(client)
    # Not an image, despite the extension.
    resp = upload(client, template=b"MZ\x90\x00 not a png at all")
    assert resp.status_code == 400 and b"PNG or JPEG" in resp.data
    # Too small.
    resp = upload(client, template=png_bytes(50, 50))
    assert resp.status_code == 400 and b"at least" in resp.data
    # Wrong extension.
    resp = upload(client, template_name="design.gif")
    assert resp.status_code == 400
    # Spreadsheet that is not a zip.
    resp = client.post("/upload", data={
        "template": (io.BytesIO(png_bytes()), "t.png"),
        "data": (io.BytesIO(b"definitely not xlsx"), "people.xlsx"),
    }, content_type="multipart/form-data")
    assert resp.status_code == 400
    assert CertificateBatch.query.count() == 0
    # Nothing left on disk from rejected uploads.
    assert storage.dir_size_bytes(storage.storage_root()) == 0


def test_upload_rejects_oversized_pixels(client, app):
    app.config["MAX_TEMPLATE_PIXELS"] = 500_000
    make_user()
    login(client)
    resp = upload(client, template=png_bytes(1000, 1000))
    assert resp.status_code == 400 and b"megapixels" in resp.data


def test_upload_csv_and_jpeg(client):
    make_user()
    login(client)
    resp = upload(client, data_name="people.csv", template=png_bytes(fmt="JPEG"), template_name="d.jpg")
    assert resp.status_code == 302
    batch = CertificateBatch.query.one()
    assert batch.source_headers == ["Name", "Course", "Email"]


def test_upload_row_limit(client, app):
    app.config["MAX_BATCH_SIZE"] = 2
    make_user()
    login(client)
    resp = upload(client)
    assert resp.status_code == 400 and b"more than 2 rows" in resp.data


# ── Preview & generation ────────────────────────────────────────────
def test_preview_renders_png(client):
    batch = _setup(client)
    resp = client.post(f"/batch/{batch.id}/preview", json={"layout": simple_layout(), "row": 1})
    assert resp.status_code == 200 and resp.mimetype == "image/png"
    Image.open(io.BytesIO(resp.data)).verify()
    assert json.loads(resp.headers["X-Render-Warnings"]) == []


def test_preview_rejects_invalid_layout(client):
    batch = _setup(client)
    bad = simple_layout()
    bad["fields"][0]["x"] = 99999
    resp = client.post(f"/batch/{batch.id}/preview", json={"layout": bad})
    assert resp.status_code == 400 and "between" in resp.get_json()["error"]


def test_generate_end_to_end(client):
    batch = _setup(client)
    resp = _generate(client, batch, run=False)
    assert resp.status_code == 302 and "/progress" in resp.headers["Location"]
    db.session.refresh(batch)
    assert batch.status == "queued" and batch.progress_total == 3  # empty-name row skipped

    assert client.get(f"/batch/{batch.id}/status").get_json()["status"] == "queued"
    run_pending()
    db.session.refresh(batch)
    assert batch.status == "done" and batch.progress_done == 3
    assert batch.source_path is None  # spreadsheet deleted after generation

    certs = Certificate.query.filter_by(batch_id=batch.id).all()
    assert len(certs) == 3
    for cert in certs:
        assert os.path.isfile(storage.abs_path(cert.file_path))
        assert cert.fields[1] == "Python 101"
    assert {c.recipient_email for c in certs} == {"ada@example.com", "alan@example.com", None}

    page = client.get(f"/batch/{batch.id}")
    assert page.status_code == 200 and b"Alan Turing" in page.data


def test_generate_is_idempotent_on_retry(client):
    batch = _setup(client)
    _generate(client, batch, run=False)
    # Simulate a crash after one certificate: run, then pretend the job is retried.
    run_pending()
    first = {c.id for c in Certificate.query.all()}
    db.session.refresh(batch)
    batch.status = "queued"
    db.session.commit()
    handlers.generate_batch({"batch_id": str(batch.id)})
    # Source file is gone after success, so a retry must not create duplicates.
    assert {c.id for c in Certificate.query.all()} == first


def test_resume_skips_existing_rows(client):
    batch = _setup(client)
    _generate(client, batch, run=False)
    db.session.refresh(batch)
    # Pre-create a certificate for row 0, as if the worker died after it.
    db.session.add(Certificate(batch_id=batch.id, user_id=batch.user_id, row_index=0,
                               participant_name="Ada Lovelace", file_path="x/y/z.png"))
    db.session.commit()
    run_pending()
    assert Certificate.query.filter_by(batch_id=batch.id).count() == 3


def test_pdf_output(client):
    batch = _setup(client)
    _generate(client, batch, layout=simple_layout(output_format="pdf"))
    cert = Certificate.query.first()
    with open(storage.abs_path(cert.pdf_path), "rb") as fh:
        assert fh.read(4) == b"%PDF"
    resp = client.get(f"/certificate/{cert.id}/download")
    assert resp.mimetype == "application/pdf"


def test_zip_download_dedupes_names(client):
    batch = _setup(client)
    _generate(client, batch)
    resp = client.get(f"/batch/{batch.id}/download-zip")
    assert resp.status_code == 200 and resp.mimetype == "application/zip"
    names = sorted(zipfile.ZipFile(io.BytesIO(resp.data)).namelist())
    assert names == ["Ada Lovelace (2).png", "Ada Lovelace.png", "Alan Turing.png"]
    resp.close()


def test_csv_export_escapes_formulas(client):
    make_user()
    login(client)
    # CSV keeps the raw text; a formula typed into .xlsx would be read as its cached value.
    upload(client, rows=[["Name", "Course"], ["=HYPERLINK(\"http://evil\")", "@SUM(1)"]], data_name="people.csv")
    batch = CertificateBatch.query.one()
    layout = simple_layout(email_column=None)
    _generate(client, batch, layout=layout)
    body = client.get(f"/batch/{batch.id}/export.csv").data.decode("utf-8-sig")
    assert "'=HYPERLINK" in body and "'@SUM(1)" in body


def test_monthly_quota_enforced(client, app):
    app.config["MONTHLY_CERT_QUOTA"] = 2
    batch = _setup(client)
    resp = _generate(client, batch, run=False)
    assert "/edit" in resp.headers["Location"]
    db.session.refresh(batch)
    assert batch.status == "draft"
    assert Job.query.count() == 0


def test_failed_job_marks_batch_failed_and_retry_works(client, monkeypatch):
    batch = _setup(client)
    _generate(client, batch, run=False)

    import app.jobs.handlers as h
    original = h.render_certificate
    monkeypatch.setattr(h, "render_certificate", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    job = Job.query.one()
    job.max_attempts = 1
    db.session.commit()
    run_pending()
    db.session.refresh(batch)
    assert batch.status == "failed" and "retry" in batch.error.lower()
    assert "boom" not in batch.error  # internal errors are not shown to users

    monkeypatch.setattr(h, "render_certificate", original)
    resp = client.post(f"/batch/{batch.id}/retry")
    assert "/progress" in resp.headers["Location"]
    run_pending()
    db.session.refresh(batch)
    assert batch.status == "done"


def test_other_users_cannot_access_batches(client, app):
    batch = _setup(client)
    _generate(client, batch)
    cert = Certificate.query.first()
    client.post("/logout")

    make_user(username="mallory", email="m@example.com")
    login(client, "mallory")
    for url in (f"/batch/{batch.id}", f"/batch/{batch.id}/download-zip", f"/batch/{batch.id}/export.csv",
                f"/batch/{batch.id}/status", f"/certificate/{cert.id}/download", f"/batch/{batch.id}/template"):
        assert client.get(url).status_code == 404, url
    for url in (f"/batch/{batch.id}/delete", f"/certificate/{cert.id}/revoke", f"/batch/{batch.id}/email"):
        assert client.post(url).status_code == 404, url


def test_delete_batch_keeps_verification(client):
    batch = _setup(client)
    _generate(client, batch)
    cert = Certificate.query.first()
    client.post(f"/batch/{batch.id}/delete")
    db.session.refresh(batch)
    assert batch.is_deleted
    assert not os.path.isdir(storage.batch_dir(batch.user_id, batch.id))
    assert client.get(f"/verify/{cert.verification_code}").status_code == 200


def test_delete_draft_removes_row(client):
    batch = _setup(client)
    client.post(f"/batch/{batch.id}/delete")
    assert CertificateBatch.query.count() == 0


def test_dashboard_lists_and_searches(client):
    batch = _setup(client)
    _generate(client, batch)
    resp = client.get("/dashboard")
    assert b"Python Workshop" in resp.data
    assert b"Python Workshop" not in client.get("/dashboard?q=zzz").data
