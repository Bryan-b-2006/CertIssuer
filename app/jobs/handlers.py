"""
jobs/handlers.py — Background job implementations
==================================================
generate_batch      render every certificate of a batch (resumable)
send_batch_emails   email queued certificates to their recipients
cleanup             delete abandoned drafts, stray uploads, old jobs
"""

import os
import time
import uuid
import logging
from datetime import timedelta

from flask import current_app
from PIL import Image

from app.jobs.queue import register
from app.models.database import db, utcnow
from app.models.certificate import CertificateBatch, Certificate
from app.models.job import Job
from app.services import storage, mail
from app.services.layout import build_records
from app.utils.excel_helpers import read_table
from app.utils.image_helpers import render_certificate, save_certificate

logger = logging.getLogger(__name__)

COMMIT_EVERY = 10


def public_url(code) -> str:
    """Absolute URL of a certificate's public page (works without a request)."""
    return f"{current_app.config['APP_BASE_URL']}/c/{code}"


# ── generate_batch ──────────────────────────────────────────────────
def _generation_failed(payload: dict, exc: Exception) -> None:
    batch = db.session.get(CertificateBatch, uuid.UUID(payload["batch_id"]))
    if batch:
        batch.status = "failed"
        batch.error = "Generation failed. Please retry; contact support if it keeps failing."


@register("generate_batch", on_failure=_generation_failed)
def generate_batch(payload: dict) -> None:
    batch = db.session.get(CertificateBatch, uuid.UUID(payload["batch_id"]))
    if batch is None or batch.is_deleted or batch.status not in ("queued", "processing"):
        return
    if not batch.source_path:
        # Spreadsheet is removed only after a successful run: nothing left to do.
        has_certs = batch.certificates.count() > 0
        batch.status = "done" if has_certs else "failed"
        batch.error = None if has_certs else "The source spreadsheet is missing; upload the batch again."
        db.session.commit()
        return
    batch.status = "processing"
    batch.error = None
    db.session.commit()

    cfg = current_app.config
    layout = batch.layout
    table = read_table(storage.abs_path(batch.source_path), cfg["MAX_BATCH_SIZE"], cfg["MAX_COLUMNS"])
    records, _warnings = build_records(table.rows, layout, cfg["MAX_NAME_LENGTH"])

    done_rows = {
        r for (r,) in db.session.query(Certificate.row_index).filter(Certificate.batch_id == batch.id)
    }
    out_dir = storage.batch_dir(batch.user_id, batch.id, create=True)
    want_pdf = batch.output_format == "pdf"
    batch.progress_total = len(records)
    batch.progress_done = len(done_rows)
    db.session.commit()

    with Image.open(storage.abs_path(batch.template_path)) as template_file:
        template = template_file.convert("RGB")
    try:
        pending = 0
        for record in records:
            if record["row_index"] in done_rows:
                continue
            cert_id, code = uuid.uuid4(), uuid.uuid4()
            img, _ = render_certificate(template, layout, record["values"], public_url(code), str(code))
            try:
                png_path = os.path.join(out_dir, f"{cert_id}.png")
                pdf_path = os.path.join(out_dir, f"{cert_id}.pdf") if want_pdf else None
                save_certificate(img, png_path, pdf_path, cfg["PDF_RESOLUTION"])
            finally:
                img.close()
            db.session.add(Certificate(
                id=cert_id,
                batch_id=batch.id,
                user_id=batch.user_id,
                row_index=record["row_index"],
                participant_name=record["name"],
                fields=record["values"],
                file_path=storage.rel_path(batch.user_id, batch.id, f"{cert_id}.png"),
                verification_code=code,
                recipient_email=record["email"],
            ))
            batch.progress_done += 1
            pending += 1
            if pending >= COMMIT_EVERY:
                db.session.commit()
                pending = 0
        db.session.commit()
    finally:
        template.close()

    # Finished: drop the participant spreadsheet (data minimisation).
    storage.remove_file(batch.source_path)
    batch.source_path = None
    batch.status = "done"
    db.session.commit()
    logger.info("Batch %s generated %d certificates", batch.id, batch.progress_done)


# ── send_batch_emails ───────────────────────────────────────────────
def _cert_attachment(cert: Certificate, fmt: str) -> mail.Attachment | None:
    rel = cert.pdf_path if fmt == "pdf" else cert.file_path
    try:
        with open(storage.abs_path(rel), "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    mimetype = "application/pdf" if fmt == "pdf" else "image/png"
    return mail.Attachment(f"certificate.{fmt}", data, mimetype)


@register("send_batch_emails")
def send_batch_emails(payload: dict) -> None:
    batch = db.session.get(CertificateBatch, uuid.UUID(payload["batch_id"]))
    if batch is None:
        return
    rate = current_app.config["MAIL_RATE_PER_MIN"]
    delay = 60.0 / rate if rate > 0 else 0
    certs = (
        Certificate.query
        .filter_by(batch_id=batch.id, email_status="queued")
        .order_by(Certificate.participant_name)
        .all()
    )
    for i, cert in enumerate(certs):
        if cert.is_revoked or not cert.recipient_email or batch.is_deleted:
            cert.email_status = "none"
            db.session.commit()
            continue
        attachment = _cert_attachment(cert, batch.output_format)
        try:
            mail.send_template(
                cert.recipient_email,
                f"Your certificate from {batch.owner.issuer_name}",
                "certificate",
                attachments=[attachment] if attachment else [],
                cert=cert,
                batch=batch,
                issuer=batch.owner.issuer_name,
                public_url=public_url(cert.verification_code),
            )
            cert.email_status = "sent"
            cert.emailed_at = utcnow()
            cert.email_error = None
        except mail.MailError as exc:
            cert.email_status = "failed"
            cert.email_error = str(exc)[:300]
            logger.warning("Email for certificate %s failed: %s", cert.id, exc)
        db.session.commit()
        if delay and i < len(certs) - 1:
            time.sleep(delay)


# ── cleanup ─────────────────────────────────────────────────────────
@register("cleanup")
def cleanup(payload: dict | None = None) -> dict:
    cfg = current_app.config
    now = utcnow()

    cutoff = now - timedelta(hours=cfg["DRAFT_TTL_HOURS"])
    drafts = CertificateBatch.query.filter(
        CertificateBatch.status == "draft", CertificateBatch.created_at < cutoff
    ).all()
    for batch in drafts:
        storage.remove_tree(storage.batch_dir(batch.user_id, batch.id))
        db.session.delete(batch)
    db.session.commit()

    removed_uploads = 0
    upload_dir = storage.upload_root()
    for name in os.listdir(upload_dir):
        path = os.path.join(upload_dir, name)
        try:
            if os.path.isfile(path) and os.path.getmtime(path) < time.time() - 24 * 3600:
                os.remove(path)
                removed_uploads += 1
        except OSError:
            pass

    old_jobs = Job.query.filter(
        Job.status.in_(("done", "failed")), Job.created_at < now - timedelta(days=7)
    ).delete(synchronize_session=False)
    db.session.commit()

    result = {"drafts": len(drafts), "uploads": removed_uploads, "jobs": old_jobs}
    logger.info("Cleanup: %s", result)
    return result
