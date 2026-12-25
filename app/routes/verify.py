"""
routes/verify.py — Public verification & shareable certificate pages
=====================================================================
No login required.  Anyone holding a certificate ID (a random UUID,
2^122 possibilities) can:

    /verify/<code>     check whether it is valid, revoked or unknown
    /c/<code>          view the certificate, download it, add to LinkedIn

Only the recipient name, issue date, batch name and issuer display
name are disclosed — never emails, usernames or internal IDs.
"""

import os
from urllib.parse import urlencode

from flask import Blueprint, render_template, abort, redirect, url_for, request, send_file, current_app

from app.extensions import limiter
from app.models.certificate import Certificate
from app.services import storage
from app.utils.security import validate_uuid

verify_bp = Blueprint("verify", __name__)
public_bp = Blueprint("public", __name__)


def _find(code: str) -> Certificate | None:
    parsed = validate_uuid(code)
    if not parsed:
        return None
    return Certificate.query.filter_by(verification_code=parsed).first()


def _image_path(cert: Certificate, fmt: str = "png") -> str | None:
    if cert.batch.is_deleted:
        return None
    try:
        path = storage.abs_path(cert.pdf_path if fmt == "pdf" else cert.file_path)
    except storage.UnsafePathError:
        return None
    return path if os.path.isfile(path) else None


@verify_bp.route("/verify")
@limiter.limit("60/minute")
def verify_page():
    code = request.args.get("code", "").strip()
    if code:
        return redirect(url_for("verify.verify_certificate", code=code))
    return render_template("verify.html", state=None, certificate=None)


@verify_bp.route("/verify/<code>")
@limiter.limit("60/minute")
def verify_certificate(code):
    cert = _find(code)
    if cert is None:
        return render_template("verify.html", state="invalid", certificate=None, code=code[:64]), 404
    state = "revoked" if cert.is_revoked else "valid"
    return render_template("verify.html", state=state, certificate=cert, code=code)


@public_bp.route("/c/<code>")
@limiter.limit("60/minute")
def certificate_page(code):
    cert = _find(code)
    if cert is None:
        abort(404)
    base = current_app.config["APP_BASE_URL"]
    page_url = f"{base}/c/{cert.verification_code}"
    has_image = _image_path(cert) is not None
    linkedin_url = "https://www.linkedin.com/profile/add?" + urlencode({
        "startTask": "CERTIFICATION_NAME",
        "name": cert.batch.display_name,
        "organizationName": cert.owner.issuer_name,
        "issueYear": cert.created_at.year,
        "issueMonth": cert.created_at.month,
        "certUrl": page_url,
        "certId": str(cert.verification_code),
    })
    return render_template(
        "certificate_public.html",
        cert=cert,
        has_image=has_image,
        has_pdf=cert.batch.output_format == "pdf" and _image_path(cert, "pdf") is not None,
        page_url=page_url,
        image_url=f"{base}/c/{cert.verification_code}/image",
        linkedin_url=linkedin_url,
    )


@public_bp.route("/c/<code>/image")
@limiter.limit("120/minute")
def certificate_image(code):
    cert = _find(code)
    path = _image_path(cert) if cert else None
    if not path or cert.is_revoked:
        abort(404)
    return send_file(path, mimetype="image/png", max_age=3600)


@public_bp.route("/c/<code>/download")
@limiter.limit("30/minute")
def certificate_download(code):
    cert = _find(code)
    if cert is None or cert.is_revoked:
        abort(404)
    fmt = "pdf" if request.args.get("format") == "pdf" else "png"
    path = _image_path(cert, fmt)
    if not path:
        abort(404)
    from app.routes.certificates import safe_download_name
    return send_file(
        path,
        mimetype="application/pdf" if fmt == "pdf" else "image/png",
        as_attachment=True,
        download_name=safe_download_name(f"certificate {cert.participant_name}", fmt),
    )
