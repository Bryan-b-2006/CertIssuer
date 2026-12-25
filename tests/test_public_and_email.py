import json

from app.jobs.queue import run_pending
from app.models.certificate import CertificateBatch, Certificate
from app.models.database import db
from tests.conftest import make_user, login, upload, simple_layout


def _issued(client):
    make_user(display_name="ACME Club")
    login(client)
    upload(client)
    batch = CertificateBatch.query.one()
    client.post(f"/batch/{batch.id}/generate", data={"name": "Python Workshop", "layout": json.dumps(simple_layout())})
    run_pending()
    return batch, Certificate.query.filter_by(participant_name="Alan Turing").one()


def test_verify_states(client):
    batch, cert = _issued(client)
    resp = client.get(f"/verify/{cert.verification_code}")
    assert resp.status_code == 200
    assert b"Valid certificate" in resp.data and b"ACME Club" in resp.data
    assert b"alan@example.com" not in resp.data  # no recipient email disclosed
    assert b"alice" not in resp.data.lower().replace(b"alice@", b"")  # username not shown

    assert client.get("/verify/not-a-uuid").status_code == 404
    assert client.get("/verify/3fa85f64-5717-4562-b3fc-2c963f66afa6").status_code == 404

    client.post(f"/certificate/{cert.id}/revoke", data={"reason": "Issued in error"})
    resp = client.get(f"/verify/{cert.verification_code}")
    assert b"revoked" in resp.data and b"Issued in error" in resp.data


def test_public_page_image_and_download(app):
    client = app.test_client()
    batch, cert = _issued(client)
    anon = app.test_client()
    page = anon.get(f"/c/{cert.verification_code}")
    assert page.status_code == 200
    assert b"linkedin.com/profile/add" in page.data
    assert b'og:image' in page.data
    assert anon.get(f"/c/{cert.verification_code}/image").mimetype == "image/png"
    assert anon.get(f"/c/{cert.verification_code}/download").status_code == 200

    client.post(f"/certificate/{cert.id}/revoke")
    assert anon.get(f"/c/{cert.verification_code}/image").status_code == 404
    assert anon.get(f"/c/{cert.verification_code}/download").status_code == 404
    assert b"revoked" in anon.get(f"/c/{cert.verification_code}").data

    client.post(f"/certificate/{cert.id}/unrevoke")
    assert anon.get(f"/c/{cert.verification_code}/image").status_code == 200


def test_email_batch_sends_with_attachments(client, outbox):
    batch, cert = _issued(client)
    outbox.clear()
    resp = client.post(f"/batch/{batch.id}/email")
    assert resp.status_code == 302
    run_pending()
    sent = sorted(m["To"] for m in outbox)
    assert sent == ["ada@example.com", "alan@example.com"]
    message = outbox[0]
    attachments = list(message.iter_attachments())
    assert attachments and attachments[0].get_content_type() == "image/png"
    assert "/c/" in message.get_body(preferencelist=("plain",)).get_content()
    statuses = {c.email_status for c in Certificate.query.filter(Certificate.recipient_email.isnot(None))}
    assert statuses == {"sent"}

    # Second click sends nothing new.
    outbox.clear()
    client.post(f"/batch/{batch.id}/email")
    run_pending()
    assert outbox == []


def test_email_failure_is_recorded(client, app):
    batch, cert = _issued(client)
    app.config["MAIL_BACKEND"] = "smtp"
    app.config["MAIL_SERVER"] = ""
    client.post(f"/batch/{batch.id}/email")
    run_pending()
    failed = Certificate.query.filter_by(email_status="failed").all()
    assert len(failed) == 2 and failed[0].email_error


def test_revoked_certificates_are_not_emailed(client, outbox):
    batch, cert = _issued(client)
    client.post(f"/certificate/{cert.id}/revoke")
    outbox.clear()
    client.post(f"/batch/{batch.id}/email")
    run_pending()
    assert [m["To"] for m in outbox] == ["ada@example.com"]


def test_file_mail_backend_writes_eml(app, tmp_path):
    from app.services import mail
    app.config["MAIL_BACKEND"] = "file"
    with app.test_request_context():
        mail.send(mail.Message(to="x@example.com", subject="Hi", text="Hello"))
    files = list((tmp_path / "mail").glob("*.eml"))
    assert len(files) == 1 and b"Subject: Hi" in files[0].read_bytes()


def test_cleanup_removes_stale_drafts(client, app):
    from datetime import timedelta
    from app.jobs.handlers import cleanup
    from app.models.database import utcnow

    make_user()
    login(client)
    upload(client)
    batch = CertificateBatch.query.one()
    batch.created_at = utcnow() - timedelta(hours=app.config["DRAFT_TTL_HOURS"] + 1)
    db.session.commit()
    result = cleanup({})
    assert result["drafts"] == 1
    assert CertificateBatch.query.count() == 0
