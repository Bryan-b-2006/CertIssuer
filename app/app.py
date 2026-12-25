"""
app.py — Flask application factory
===================================
Creates and wires the app: config, extensions, blueprints, security
headers, error handlers and (in development) the inline job worker.

The database schema is managed by Alembic migrations:
    flask --app wsgi db upgrade
"""

import hashlib
import os
import logging

from flask import Flask, render_template, g, request, url_for
from flask_wtf.csrf import CSRFError
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import config_by_name
from app.extensions import csrf, migrate, limiter
from app.models.database import db
from app.utils.logging_config import setup_logging
from app.utils.security import load_current_user

logger = logging.getLogger(__name__)

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


def create_app(config_name: str | None = None) -> Flask:
    if config_name is None:
        config_name = os.environ.get("APP_ENV") or os.environ.get("FLASK_ENV") or "default"
    config_class = config_by_name.get(config_name, config_by_name["default"])
    config_class.validate()

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(config_class)
    app.config["ENV_NAME"] = config_name

    setup_logging(app.config.get("LOG_LEVEL", "INFO"))
    logger.info("Starting CertIssuer with config: %s", config_name)

    if app.config["PROXY_FIX"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # Pillow raises DecompressionBombError above this many pixels.
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = app.config["MAX_TEMPLATE_PIXELS"] * 2

    # ── Extensions ──────────────────────────────────────────────────
    db.init_app(app)
    migrate.init_app(app, db, directory=os.path.join(os.path.dirname(app.root_path), "migrations"))
    csrf.init_app(app)
    limiter.init_app(app)

    from app import models as _models  # noqa: F401 — register all models with SQLAlchemy

    for dir_path in (app.config["STORAGE_DIR"], app.config["UPLOAD_DIR"]):
        os.makedirs(dir_path, exist_ok=True)

    # ── Blueprints ──────────────────────────────────────────────────
    from app.routes.auth import auth_bp
    from app.routes.account import account_bp
    from app.routes.certificates import cert_bp
    from app.routes.verify import verify_bp, public_bp
    from app.routes.pages import pages_bp

    for bp in (pages_bp, auth_bp, account_bp, cert_bp, verify_bp, public_bp):
        app.register_blueprint(bp)

    from app.jobs.worker import register_cli
    register_cli(app)

    # ── Request hooks ───────────────────────────────────────────────
    app.before_request(load_current_user)

    @app.after_request
    def security_headers(response):
        h = response.headers
        h.setdefault("Content-Security-Policy", CSP)
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if request.is_secure:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        # Logged-in pages may contain personal data: don't cache them.
        if g.get("user") is not None and response.mimetype == "text/html":
            h["Cache-Control"] = "no-store"
        return response

    # ── Template helpers ────────────────────────────────────────────
    asset_versions: dict[str, str] = {}

    def asset(filename: str) -> str:
        """Static URL with a content hash so browsers refetch after deploys."""
        version = asset_versions.get(filename)
        if version is None or app.debug:
            path = os.path.join(app.static_folder, filename)
            try:
                with open(path, "rb") as fh:
                    version = hashlib.sha256(fh.read()).hexdigest()[:10]
            except OSError:
                version = "0"
            asset_versions[filename] = version
        return url_for("static", filename=filename, v=version)

    @app.context_processor
    def inject_globals():
        return {
            "current_user": g.get("user"),
            "asset": asset,
            "app_name": app.config["APP_NAME"],
            "support_email": app.config["SUPPORT_EMAIL"],
        }

    # ── Error handlers (never leak stack traces) ────────────────────
    def error_page(code: int, message: str):
        if request.path.startswith("/batch/") and request.accept_mimetypes.best == "application/json":
            return {"error": message}, code
        return render_template("errors.html", error_code=code, error_message=message), code

    @app.errorhandler(CSRFError)
    def csrf_error(e):
        return error_page(400, "Your session expired or the form was stale. Go back, refresh the page and try again.")

    @app.errorhandler(400)
    def bad_request(e):
        return error_page(400, "Bad request.")

    @app.errorhandler(403)
    def forbidden(e):
        return error_page(403, "You do not have permission to access this resource.")

    @app.errorhandler(404)
    def not_found(e):
        return error_page(404, "The page you are looking for does not exist.")

    @app.errorhandler(413)
    def too_large(e):
        return error_page(413, "The uploaded file is too large.")

    @app.errorhandler(429)
    def too_many(e):
        return error_page(429, "Too many requests. Please wait a minute and try again.")

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        logger.error("Internal server error: %s", e)
        return error_page(500, "An internal error occurred. Please try again later.")

    return app


if __name__ == "__main__":
    raise SystemExit("Run the app with `python run.py` from the project root.")
