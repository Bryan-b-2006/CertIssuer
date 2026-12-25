"""
services/tokens.py — Signed, expiring tokens for email links
=============================================================
Tokens are signed with SECRET_KEY (itsdangerous) and embed the
user's session_version and email.  A password reset bumps
session_version, so each reset link works once; changing email
invalidates outstanding verification links.
"""

from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from app.models.database import db
from app.models.user import User
from app.utils.security import validate_uuid

PURPOSES = ("verify-email", "reset-password")


def _serializer(purpose: str) -> URLSafeTimedSerializer:
    if purpose not in PURPOSES:
        raise ValueError(purpose)
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=f"certissuer-{purpose}")


def make_token(user: User, purpose: str) -> str:
    return _serializer(purpose).dumps(
        {"uid": str(user.id), "sv": user.session_version, "em": user.email or ""}
    )


def load_token(token: str, purpose: str, max_age: int) -> User | None:
    try:
        data = _serializer(purpose).loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    uid = validate_uuid(data.get("uid"))
    if not uid:
        return None
    user = db.session.get(User, uid)
    if user is None:
        return None
    if data.get("sv") != user.session_version or data.get("em", "") != (user.email or ""):
        return None
    return user
