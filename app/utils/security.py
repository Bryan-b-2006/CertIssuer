"""
utils/security.py — Authentication & authorisation helpers
============================================================
- `load_current_user` runs before every request.  It loads the user
  from the session and checks `session_version`, so sessions die when
  the password changes or the account is deleted.
- `login_required` / `verified_required` protect routes.
- `require_ownership` blocks horizontal privilege escalation.
"""

import uuid
import logging
from functools import wraps
from urllib.parse import urlsplit

from flask import session, redirect, url_for, flash, abort, g, request, current_app

logger = logging.getLogger(__name__)


def validate_uuid(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def load_current_user() -> None:
    """before_request hook: populate g.user (or None)."""
    from app.models.database import db
    from app.models.user import User

    g.user = None
    uid = validate_uuid(session.get("user_id"))
    if not uid:
        return
    user = db.session.get(User, uid)
    if user is None or session.get("sv") != user.session_version:
        session.clear()
        return
    g.user = user


def login_user(user) -> None:
    """Start a fresh session for *user* (prevents session fixation)."""
    session.clear()
    session.permanent = True
    session["user_id"] = str(user.id)
    session["sv"] = user.session_version
    g.user = user


def safe_next_url(target: str | None) -> str | None:
    """Only allow same-site relative redirects."""
    if not target:
        return None
    parts = urlsplit(target)
    if parts.scheme or parts.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if g.get("user") is None:
            if request.accept_mimetypes.best == "application/json" or request.is_json:
                return {"error": "Authentication required."}, 401
            flash("Please log in to continue.", "warning")
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return f(*args, **kwargs)

    return decorated


def verified_required(f):
    """Require a verified email address when the deployment demands it."""

    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if current_app.config["REQUIRE_EMAIL_VERIFICATION"] and not g.user.email_verified:
            flash("Please verify your email address before creating certificates.", "warning")
            return redirect(url_for("account.settings"))
        return f(*args, **kwargs)

    return decorated


def require_ownership(resource_user_id, current_user_id=None) -> None:
    if current_user_id is None:
        current_user_id = g.user.id if g.get("user") else None
    if current_user_id is None or str(resource_user_id) != str(current_user_id):
        logger.warning("Ownership violation by user %s", current_user_id)
        abort(404)  # 404, not 403: don't confirm the resource exists
