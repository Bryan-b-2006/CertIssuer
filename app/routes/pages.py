"""
routes/pages.py — Landing, legal pages and health check
========================================================
"""

from datetime import timedelta

from flask import Blueprint, Response, render_template, redirect, url_for, g, jsonify
from sqlalchemy import text, func

from app.models.database import db, utcnow, as_aware
from app.models.job import WorkerHeartbeat

pages_bp = Blueprint("pages", __name__)


@pages_bp.route("/")
def landing():
    if g.user:
        return redirect(url_for("certificates.dashboard"))
    return render_template("pages/landing.html")


@pages_bp.route("/terms")
def terms():
    return render_template("pages/terms.html")


@pages_bp.route("/privacy")
def privacy():
    return render_template("pages/privacy.html")


@pages_bp.route("/report")
def report():
    return render_template("pages/report.html")


@pages_bp.route("/fonts.css")
def fonts_css():
    """@font-face rules generated from the font manifest (editor only)."""
    from app.utils.fonts import fonts_css as build_css
    resp = Response(build_css(url_for("static", filename="fonts/")), mimetype="text/css")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@pages_bp.route("/fonts/preview/<path:name>.png")
def font_preview(name):
    """Font name rendered in its own font, for the editor's font picker."""
    from flask import abort
    from app.utils.fonts import ALLOWED_FONTS
    from app.utils.image_helpers import font_preview_png
    if name not in ALLOWED_FONTS:
        abort(404)
    resp = Response(font_preview_png(name), mimetype="image/png")
    resp.headers["Cache-Control"] = "public, max-age=604800"
    return resp


@pages_bp.route("/healthz")
def healthz():
    """Liveness/readiness probe for load balancers and uptime monitors."""
    try:
        db.session.execute(text("SELECT 1"))
        last_seen = db.session.query(func.max(WorkerHeartbeat.last_seen)).scalar()
    except Exception:
        db.session.rollback()
        return jsonify({"status": "error", "database": False}), 503
    last_seen = as_aware(last_seen)
    worker_ok = last_seen is not None and last_seen > utcnow() - timedelta(minutes=2)
    return jsonify({
        "status": "ok",
        "database": True,
        "worker": worker_ok,
        "worker_last_seen": last_seen.isoformat() if last_seen else None,
    })
