"""
routes/certificates.py — Batches: upload, design, generate, manage
====================================================================
FLOW
1. /upload          template (PNG/JPEG) + data (.xlsx/.csv) → draft batch
2. /batch/<id>/edit visual editor; /preview renders a real row server-side
3. /generate        validate layout + quotas → queue a background job
4. /progress        polls /status while the worker renders certificates
5. /batch/<id>      list, download (PNG/PDF/ZIP/CSV), email, revoke, delete

SECURITY
- Every route requires login; batches are looked up through
  `_owned_batch`, which 404s for other users' resources.
- Uploads are validated by content, size, pixel count and zip size.
- Paths on disk come only from server-generated UUIDs (storage.safe_join).
"""

import csv
import io
import json
import os
import re
import uuid
import zipfile
import tempfile
import logging
import unicodedata

from flask import (
    Blueprint, render_template, redirect, url_for, flash, request, send_file,
    current_app, abort, jsonify, g, Response,
)
from PIL import Image
from sqlalchemy import func

from app.extensions import limiter
from app.jobs.handlers import public_url
from app.jobs.queue import enqueue
from app.models.database import db, utcnow
from app.models.certificate import CertificateBatch, Certificate
from app.services import storage, quotas
from app.services.layout import validate_layout, build_records, LayoutError
from app.utils.excel_helpers import read_table
from app.utils.file_helpers import (
    UploadError, IMAGE_EXTENSIONS, DATA_EXTENSIONS, extension, display_filename,
    load_template_image, validate_xlsx, write_bytes,
)
from app.utils.fonts import editor_fonts
from app.utils.image_helpers import render_certificate, default_layout
from app.utils.security import login_required, verified_required, validate_uuid, require_ownership

logger = logging.getLogger(__name__)

cert_bp = Blueprint("certificates", __name__)

PAGE_SIZE = 25
CERT_PAGE_SIZE = 50
PREVIEW_CODE = "00000000-0000-4000-8000-000000000000"


# ── Helpers ─────────────────────────────────────────────────────────
def _owned_batch(batch_id: str, allow_deleted: bool = False) -> CertificateBatch:
    parsed = validate_uuid(batch_id)
    if not parsed:
        abort(404)
    batch = db.get_or_404(CertificateBatch, parsed)
    require_ownership(batch.user_id)
    if batch.is_deleted and not allow_deleted:
        abort(404)
    return batch


def _owned_cert(cert_id: str) -> Certificate:
    parsed = validate_uuid(cert_id)
    if not parsed:
        abort(404)
    cert = db.get_or_404(Certificate, parsed)
    require_ownership(cert.user_id)
    return cert


def safe_download_name(name: str, ext: str) -> str:
    # Keep letters, digits and combining marks (Devanagari vowel signs etc.).
    cleaned = "".join(
        ch for ch in name
        if unicodedata.category(ch)[0] in ("L", "N", "M") or ch in " ._-"
    )
    cleaned = re.sub(r"\s+", " ", cleaned)[:80].strip(" .")
    return f"{cleaned or 'certificate'}.{ext}"


def _template_size(batch: CertificateBatch) -> tuple[int, int]:
    with Image.open(storage.abs_path(batch.template_path)) as img:
        return img.size


def _read_source(batch: CertificateBatch):
    cfg = current_app.config
    return read_table(storage.abs_path(batch.source_path), cfg["MAX_BATCH_SIZE"], cfg["MAX_COLUMNS"])


def _csv_safe(value) -> str:
    """Prevent spreadsheet formula injection in exported CSVs."""
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


# ====================================================================
# DASHBOARD
# ====================================================================
@cert_bp.route("/dashboard")
@login_required
def dashboard():
    q = request.args.get("q", "").strip()[:100]
    page = request.args.get("page", 1, type=int)

    cert_counts = (
        db.session.query(Certificate.batch_id, func.count(Certificate.id).label("n"))
        .group_by(Certificate.batch_id)
        .subquery()
    )
    query = (
        db.session.query(CertificateBatch, func.coalesce(cert_counts.c.n, 0))
        .outerjoin(cert_counts, cert_counts.c.batch_id == CertificateBatch.id)
        .filter(CertificateBatch.user_id == g.user.id, CertificateBatch.is_deleted.is_(False))
    )
    if q:
        query = query.filter(CertificateBatch.name.ilike(f"%{q}%"))
    pagination = query.order_by(CertificateBatch.created_at.desc()).paginate(
        page=page, per_page=PAGE_SIZE, error_out=False
    )
    return render_template(
        "dashboard.html",
        rows=pagination.items,
        pagination=pagination,
        q=q,
        usage=quotas.usage_summary(g.user.id),
    )


# ====================================================================
# STEP 1 — Upload
# ====================================================================
@cert_bp.route("/upload", methods=["GET", "POST"])
@verified_required
@limiter.limit("30/hour", methods=["POST"])
def upload():
    cfg = current_app.config
    if request.method == "GET":
        return render_template("upload.html")

    template_file = request.files.get("template")
    data_file = request.files.get("data") or request.files.get("excel")
    name = request.form.get("name", "").strip()[:120]

    def fail(message: str):
        flash(message, "danger")
        return render_template("upload.html", name=name), 400

    if not template_file or not template_file.filename:
        return fail("Please choose a certificate template image.")
    if not data_file or not data_file.filename:
        return fail("Please choose a spreadsheet (.xlsx or .csv) with participant names.")
    if extension(template_file.filename) not in IMAGE_EXTENSIONS:
        return fail("The template must be a PNG or JPEG image.")
    data_ext = extension(data_file.filename)
    if data_ext not in DATA_EXTENSIONS:
        return fail("The spreadsheet must be an .xlsx or .csv file.")

    try:
        quotas.check_storage(g.user.id)
    except quotas.QuotaError as exc:
        return fail(str(exc))

    template_bytes = template_file.read(cfg["MAX_TEMPLATE_SIZE"] + 1)
    if len(template_bytes) > cfg["MAX_TEMPLATE_SIZE"]:
        return fail(f"The template exceeds {cfg['MAX_TEMPLATE_SIZE'] // (1024 * 1024)} MB.")
    data_bytes = data_file.read(cfg["MAX_EXCEL_SIZE"] + 1)
    if len(data_bytes) > cfg["MAX_EXCEL_SIZE"]:
        return fail(f"The spreadsheet exceeds {cfg['MAX_EXCEL_SIZE'] // (1024 * 1024)} MB.")

    batch_id = uuid.uuid4()
    out_dir = storage.batch_dir(g.user.id, batch_id, create=True)
    try:
        template = load_template_image(template_bytes, cfg["MAX_TEMPLATE_PIXELS"], cfg["MIN_TEMPLATE_SIDE"])
        template_path = os.path.join(out_dir, "_template.png")
        template.save(template_path, "PNG")
        template.close()

        source_name = f"_source.{data_ext}"
        source_path = os.path.join(out_dir, source_name)
        write_bytes(source_path, data_bytes)
        if data_ext == "xlsx":
            validate_xlsx(source_path, cfg["MAX_XLSX_UNCOMPRESSED"])
        try:
            table = read_table(source_path, cfg["MAX_BATCH_SIZE"], cfg["MAX_COLUMNS"])
        except Exception:
            logger.info("Unreadable spreadsheet upload", exc_info=True)
            raise UploadError("We could not read that spreadsheet. Save it as .xlsx or UTF-8 .csv and retry.") from None
        if not table.headers:
            raise UploadError("The spreadsheet has no header row.")
        if not table.rows:
            raise UploadError("The spreadsheet has no data rows below the header.")
        if table.truncated:
            raise UploadError(f"The spreadsheet has more than {cfg['MAX_BATCH_SIZE']} rows; split it into smaller batches.")
    except UploadError as exc:
        storage.remove_tree(out_dir)
        return fail(str(exc))
    except Exception:
        storage.remove_tree(out_dir)
        logger.exception("Upload processing failed")
        return fail("Something went wrong while processing your files. Please try again.")

    batch = CertificateBatch(
        id=batch_id,
        user_id=g.user.id,
        name=name or os.path.splitext(display_filename(template_file.filename))[0][:120],
        template_filename=display_filename(template_file.filename),
        status="draft",
        template_path=storage.rel_path(g.user.id, batch_id, "_template.png"),
        source_path=storage.rel_path(g.user.id, batch_id, source_name),
        source_headers=table.headers,
        source_row_count=len(table.rows),
    )
    db.session.add(batch)
    db.session.commit()
    return redirect(url_for("certificates.edit_batch", batch_id=batch.id))


# ====================================================================
# STEP 2 — Visual editor & server-side preview
# ====================================================================
@cert_bp.route("/batch/<batch_id>/edit")
@login_required
def edit_batch(batch_id):
    batch = _owned_batch(batch_id)
    if batch.status not in ("draft", "failed") or not batch.source_path:
        return redirect(url_for("certificates.view_batch", batch_id=batch.id))
    if batch.status == "failed" and batch.certificates.count() > 0:
        # Partially generated: resume with Retry so all certificates share one layout.
        return redirect(url_for("certificates.progress_page", batch_id=batch.id))
    width, height = _template_size(batch)
    table = _read_source(batch)
    editor_data = {
        "headers": batch.source_headers or table.headers,
        "sampleRows": table.rows[:5],
        "rowCount": len(table.rows),
        "image": {"width": width, "height": height},
        "layout": batch.layout or default_layout(width, height),
        "hasSavedLayout": batch.layout is not None,
        "fonts": [dict(f, preview=url_for("pages.font_preview", name=f["name"])) for f in editor_fonts()],
        "maxFields": current_app.config["MAX_FIELDS"],
        "templateUrl": url_for("certificates.template_image", batch_id=batch.id),
        "previewUrl": url_for("certificates.preview", batch_id=batch.id),
    }
    return render_template("editor.html", batch=batch, editor_data=editor_data)


@cert_bp.route("/batch/<batch_id>/template")
@login_required
def template_image(batch_id):
    batch = _owned_batch(batch_id)
    if not batch.template_path:
        abort(404)
    path = storage.abs_path(batch.template_path)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype="image/png", max_age=0)


@cert_bp.route("/batch/<batch_id>/preview", methods=["POST"])
@login_required
@limiter.limit("60/minute")
def preview(batch_id):
    batch = _owned_batch(batch_id)
    if not batch.source_path or not batch.template_path:
        return jsonify({"error": "This batch can no longer be previewed."}), 400
    payload = request.get_json(silent=True) or {}
    width, height = _template_size(batch)
    table = _read_source(batch)
    try:
        layout = validate_layout(payload.get("layout"), len(table.headers), width, height,
                                 current_app.config["MAX_FIELDS"])
    except LayoutError as exc:
        return jsonify({"error": str(exc)}), 400

    row_no = max(0, min(int(payload.get("row", 0) or 0), len(table.rows) - 1))
    row = table.rows[row_no] if table.rows else []
    values = [(row[f["column"]] if f["column"] < len(row) else "") for f in layout["fields"]]

    with Image.open(storage.abs_path(batch.template_path)) as tpl:
        template = tpl.convert("RGB")
    img, warnings = render_certificate(template, layout, values, public_url(PREVIEW_CODE), PREVIEW_CODE)
    template.close()
    # Downscale large previews to keep responses small.
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    img.close()
    resp = Response(buf.getvalue(), mimetype="image/png")
    resp.headers["X-Render-Warnings"] = json.dumps(sorted(set(warnings)))[:4000]
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ====================================================================
# STEP 3 — Generate (queue background job)
# ====================================================================
@cert_bp.route("/batch/<batch_id>/generate", methods=["POST"])
@verified_required
@limiter.limit("20/hour")
def generate(batch_id):
    cfg = current_app.config
    batch = _owned_batch(batch_id)
    if batch.status not in ("draft", "failed") or not batch.source_path:
        flash("This batch has already been generated.", "info")
        return redirect(url_for("certificates.view_batch", batch_id=batch.id))
    if batch.certificates.count() > 0:
        return redirect(url_for("certificates.progress_page", batch_id=batch.id))

    name = request.form.get("name", "").strip()[:120]
    if name:
        batch.name = name
    try:
        raw_layout = json.loads(request.form.get("layout", ""))
    except (ValueError, TypeError):
        raw_layout = None

    width, height = _template_size(batch)
    table = _read_source(batch)
    try:
        layout = validate_layout(raw_layout, len(table.headers), width, height, cfg["MAX_FIELDS"])
    except LayoutError as exc:
        db.session.commit()
        flash(str(exc), "danger")
        return redirect(url_for("certificates.edit_batch", batch_id=batch.id))

    records, warnings = build_records(table.rows, layout, cfg["MAX_NAME_LENGTH"])
    batch.layout = layout
    batch.output_format = layout["output_format"]
    if not records:
        db.session.commit()
        flash("No rows have a value in the recipient name column.", "danger")
        return redirect(url_for("certificates.edit_batch", batch_id=batch.id))

    try:
        quotas.check_monthly(g.user.id, len(records))
        quotas.check_storage(g.user.id)
    except quotas.QuotaError as exc:
        db.session.commit()
        flash(str(exc), "danger")
        return redirect(url_for("certificates.edit_batch", batch_id=batch.id))

    batch.status = "queued"
    batch.error = None
    batch.progress_total = len(records)
    batch.progress_done = 0
    enqueue("generate_batch", {"batch_id": str(batch.id)})
    db.session.commit()
    for w in warnings:
        flash(w, "warning")
    return redirect(url_for("certificates.progress_page", batch_id=batch.id))


@cert_bp.route("/batch/<batch_id>/retry", methods=["POST"])
@login_required
def retry(batch_id):
    batch = _owned_batch(batch_id)
    if batch.status != "failed" or not batch.source_path:
        flash("This batch cannot be retried.", "warning")
        return redirect(url_for("certificates.view_batch", batch_id=batch.id))
    batch.status = "queued"
    batch.error = None
    enqueue("generate_batch", {"batch_id": str(batch.id)})
    db.session.commit()
    return redirect(url_for("certificates.progress_page", batch_id=batch.id))


@cert_bp.route("/batch/<batch_id>/progress")
@login_required
def progress_page(batch_id):
    batch = _owned_batch(batch_id)
    if batch.status == "done":
        return redirect(url_for("certificates.view_batch", batch_id=batch.id))
    if batch.status == "draft":
        return redirect(url_for("certificates.edit_batch", batch_id=batch.id))
    return render_template("progress.html", batch=batch)


@cert_bp.route("/batch/<batch_id>/status")
@login_required
def batch_status(batch_id):
    batch = _owned_batch(batch_id)
    return jsonify({
        "status": batch.status,
        "done": batch.progress_done,
        "total": batch.progress_total,
        "error": batch.error,
        "viewUrl": url_for("certificates.view_batch", batch_id=batch.id),
    })


# ====================================================================
# VIEW BATCH
# ====================================================================
@cert_bp.route("/batch/<batch_id>")
@login_required
def view_batch(batch_id):
    batch = _owned_batch(batch_id)
    if batch.status == "draft":
        return redirect(url_for("certificates.edit_batch", batch_id=batch.id))
    if batch.is_active:
        return redirect(url_for("certificates.progress_page", batch_id=batch.id))

    q = request.args.get("q", "").strip()[:100]
    page = request.args.get("page", 1, type=int)
    query = Certificate.query.filter_by(batch_id=batch.id)
    if q:
        query = query.filter(Certificate.participant_name.ilike(f"%{q}%"))
    pagination = query.order_by(Certificate.participant_name).paginate(
        page=page, per_page=CERT_PAGE_SIZE, error_out=False
    )

    counts = dict(
        db.session.query(Certificate.email_status, func.count(Certificate.id))
        .filter(Certificate.batch_id == batch.id)
        .group_by(Certificate.email_status)
        .all()
    )
    total = sum(counts.values())
    with_email = (
        db.session.query(func.count(Certificate.id))
        .filter(Certificate.batch_id == batch.id, Certificate.recipient_email.isnot(None))
        .scalar()
    )
    revoked = (
        db.session.query(func.count(Certificate.id))
        .filter(Certificate.batch_id == batch.id, Certificate.revoked_at.isnot(None))
        .scalar()
    )
    return render_template(
        "batch.html",
        batch=batch,
        certificates=pagination.items,
        pagination=pagination,
        q=q,
        stats={"total": total, "with_email": with_email, "revoked": revoked,
               "sent": counts.get("sent", 0), "queued": counts.get("queued", 0),
               "failed": counts.get("failed", 0)},
    )


# ====================================================================
# DOWNLOADS
# ====================================================================
@cert_bp.route("/certificate/<cert_id>/download")
@login_required
def download_certificate(cert_id):
    cert = _owned_cert(cert_id)
    fmt = request.args.get("format", cert.batch.output_format)
    rel = cert.pdf_path if fmt == "pdf" else cert.file_path
    path = storage.abs_path(rel)
    if not os.path.isfile(path):
        if fmt == "pdf":
            path, fmt = storage.abs_path(cert.file_path), "png"
        if not os.path.isfile(path):
            abort(404)
    return send_file(
        path,
        mimetype="application/pdf" if fmt == "pdf" else "image/png",
        as_attachment=True,
        download_name=safe_download_name(f"certificate {cert.participant_name}", fmt),
    )


@cert_bp.route("/batch/<batch_id>/download-zip")
@login_required
@limiter.limit("20/hour")
def download_zip(batch_id):
    batch = _owned_batch(batch_id)
    fmt = batch.output_format if batch.output_format in ("png", "pdf") else "png"
    certs = Certificate.query.filter_by(batch_id=batch.id).order_by(Certificate.participant_name).all()

    fd, tmp_path = tempfile.mkstemp(suffix=".zip", dir=storage.upload_root())
    os.close(fd)
    used: dict[str, int] = {}
    written = 0
    try:
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for cert in certs:
                rel = cert.pdf_path if fmt == "pdf" else cert.file_path
                try:
                    src = storage.abs_path(rel)
                except storage.UnsafePathError:
                    continue
                if not os.path.isfile(src):
                    continue
                base = safe_download_name(cert.participant_name, fmt)
                stem = base.rsplit(".", 1)[0]
                n = used.get(base.lower(), 0) + 1
                used[base.lower()] = n
                arcname = base if n == 1 else f"{stem} ({n}).{fmt}"
                zf.write(src, arcname)
                written += 1
    except Exception:
        os.remove(tmp_path)
        raise

    if written == 0:
        os.remove(tmp_path)
        flash("No certificate files are available to download.", "warning")
        return redirect(url_for("certificates.view_batch", batch_id=batch.id))

    response = send_file(
        tmp_path,
        mimetype="application/zip",
        as_attachment=True,
        download_name=safe_download_name(f"{batch.display_name} certificates", "zip"),
    )

    def _cleanup():
        try:
            os.remove(tmp_path)
        except OSError:
            pass  # swept later by the cleanup job

    response.call_on_close(_cleanup)
    return response


@cert_bp.route("/batch/<batch_id>/export.csv")
@login_required
def export_csv(batch_id):
    batch = _owned_batch(batch_id, allow_deleted=True)
    headers = batch.source_headers or []
    field_names = (
        [headers[f["column"]] if f["column"] < len(headers) else f"Field {i + 1}"
         for i, f in enumerate(batch.layout["fields"])]
        if batch.layout else ["Name"]
    )
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(field_names + ["Email", "Certificate ID", "Verification URL", "Email status", "Revoked"])
    certs = Certificate.query.filter_by(batch_id=batch.id).order_by(Certificate.participant_name).all()
    for c in certs:
        values = c.fields or [c.participant_name]
        values = (list(values) + [""] * len(field_names))[: len(field_names)]
        writer.writerow([_csv_safe(v) for v in values] + [
            _csv_safe(c.recipient_email or ""),
            str(c.verification_code),
            public_url(c.verification_code),
            c.email_status,
            c.revoked_at.strftime("%Y-%m-%d") if c.revoked_at else "",
        ])
    return Response(
        "﻿" + out.getvalue(),  # BOM so Excel opens UTF-8 correctly
        mimetype="text/csv",
        headers={"Content-Disposition":
                 f'attachment; filename="{safe_download_name(batch.display_name, "csv")}"'},
    )


# ====================================================================
# EMAIL DELIVERY
# ====================================================================
@cert_bp.route("/batch/<batch_id>/email", methods=["POST"])
@verified_required
@limiter.limit("10/hour")
def email_batch(batch_id):
    batch = _owned_batch(batch_id)
    if batch.status != "done":
        abort(400)
    include_failed = request.form.get("include_failed") == "1"
    statuses = ("none", "failed") if include_failed else ("none",)
    updated = (
        Certificate.query
        .filter(
            Certificate.batch_id == batch.id,
            Certificate.recipient_email.isnot(None),
            Certificate.revoked_at.is_(None),
            Certificate.email_status.in_(statuses),
        )
        .update({"email_status": "queued", "email_error": None}, synchronize_session=False)
    )
    if updated:
        enqueue("send_batch_emails", {"batch_id": str(batch.id)})
        flash(f"Sending {updated} email(s) in the background.", "success")
    else:
        flash("There are no certificates waiting to be emailed.", "info")
    db.session.commit()
    return redirect(url_for("certificates.view_batch", batch_id=batch.id))


@cert_bp.route("/certificate/<cert_id>/email", methods=["POST"])
@verified_required
@limiter.limit("30/hour")
def email_certificate(cert_id):
    cert = _owned_cert(cert_id)
    if cert.batch.is_deleted or cert.is_revoked or not cert.recipient_email:
        flash("This certificate cannot be emailed.", "warning")
    else:
        cert.email_status = "queued"
        cert.email_error = None
        enqueue("send_batch_emails", {"batch_id": str(cert.batch_id)})
        db.session.commit()
        flash(f"Email to {cert.recipient_email} queued.", "success")
    return redirect(url_for("certificates.view_batch", batch_id=cert.batch_id))


# ====================================================================
# REVOCATION
# ====================================================================
@cert_bp.route("/certificate/<cert_id>/revoke", methods=["POST"])
@login_required
def revoke_certificate(cert_id):
    cert = _owned_cert(cert_id)
    cert.revoked_at = utcnow()
    cert.revoked_reason = request.form.get("reason", "").strip()[:300] or None
    db.session.commit()
    flash(f"Certificate for {cert.participant_name} revoked.", "success")
    return redirect(request.referrer or url_for("certificates.view_batch", batch_id=cert.batch_id))


@cert_bp.route("/certificate/<cert_id>/unrevoke", methods=["POST"])
@login_required
def unrevoke_certificate(cert_id):
    cert = _owned_cert(cert_id)
    cert.revoked_at = None
    cert.revoked_reason = None
    db.session.commit()
    flash(f"Certificate for {cert.participant_name} restored.", "success")
    return redirect(request.referrer or url_for("certificates.view_batch", batch_id=cert.batch_id))


@cert_bp.route("/batch/<batch_id>/revoke-all", methods=["POST"])
@login_required
def revoke_batch(batch_id):
    batch = _owned_batch(batch_id, allow_deleted=True)
    reason = request.form.get("reason", "").strip()[:300] or None
    count = (
        Certificate.query
        .filter(Certificate.batch_id == batch.id, Certificate.revoked_at.is_(None))
        .update({"revoked_at": utcnow(), "revoked_reason": reason}, synchronize_session=False)
    )
    db.session.commit()
    flash(f"{count} certificate(s) revoked.", "success")
    return redirect(url_for("certificates.view_batch", batch_id=batch.id))


# ====================================================================
# DELETE — remove files, keep verification records
# ====================================================================
@cert_bp.route("/batch/<batch_id>/delete", methods=["POST"])
@login_required
def delete_batch(batch_id):
    batch = _owned_batch(batch_id, allow_deleted=True)
    storage.remove_tree(storage.batch_dir(batch.user_id, batch.id))
    if batch.status == "draft" or batch.certificates.count() == 0:
        db.session.delete(batch)  # nothing to verify: remove entirely
        flash("Draft deleted.", "success")
    else:
        batch.is_deleted = True
        batch.template_path = None
        batch.source_path = None
        Certificate.query.filter(
            Certificate.batch_id == batch.id, Certificate.email_status == "queued"
        ).update({"email_status": "none"}, synchronize_session=False)
        flash("Batch deleted. Certificates can still be verified by their ID.", "success")
    db.session.commit()
    return redirect(url_for("certificates.dashboard"))
