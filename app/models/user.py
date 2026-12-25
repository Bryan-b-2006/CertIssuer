"""
models/user.py — User model
============================
Passwords are bcrypt-hashed.  `session_version` is stored in the
session cookie; bumping it (password change, reset, account deletion)
invalidates every existing session for that user.
"""

import uuid

import bcrypt
from sqlalchemy import func

from app.models.database import db, UUIDType, utcnow, as_aware

# bcrypt only uses the first 72 bytes of input; we reject longer
# passwords instead of silently truncating them.
MAX_PASSWORD_BYTES = 72
MIN_PASSWORD_LENGTH = 8

_DUMMY_HASH: bytes | None = None


def dummy_password_check(plaintext: str) -> None:
    """Spend the same time as a real check (prevents user enumeration by timing)."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt(rounds=12))
    bcrypt.checkpw(plaintext.encode("utf-8")[:MAX_PASSWORD_BYTES], _DUMMY_HASH)


def password_problem(password: str) -> str | None:
    """Return a user-facing error for an unacceptable password, else None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return f"Password must be at most {MAX_PASSWORD_BYTES} bytes."
    if password.strip() == "":
        return "Password cannot be only whitespace."
    return None


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(UUIDType, primary_key=True, default=uuid.uuid4)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    # Always stored lower-cased.  Nullable for accounts created before
    # email support existed.
    email = db.Column(db.String(254), unique=True, nullable=True, index=True)
    email_verified_at = db.Column(db.DateTime(timezone=True), nullable=True)
    display_name = db.Column(db.String(120), nullable=True)
    password_hash = db.Column(db.String(128), nullable=False)
    session_version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    failed_logins = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    locked_until = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)

    batches = db.relationship("CertificateBatch", backref="owner", lazy="dynamic")
    certificates = db.relationship("Certificate", backref="owner", lazy="dynamic")

    # ── Helpers ─────────────────────────────────────────────────────
    @property
    def issuer_name(self) -> str:
        """Name shown to the public as the certificate issuer."""
        return self.display_name or self.username

    @property
    def email_verified(self) -> bool:
        return self.email_verified_at is not None

    def is_locked(self) -> bool:
        locked = as_aware(self.locked_until)
        return locked is not None and locked > utcnow()

    @staticmethod
    def find_by_login(identifier: str) -> "User | None":
        """Look up a user by username or email, case-insensitively."""
        ident = identifier.strip().lower()
        if not ident:
            return None
        if "@" in ident:
            return User.query.filter(User.email == ident).first()
        return User.query.filter(func.lower(User.username) == ident).first()

    def set_password(self, plaintext: str) -> None:
        hashed = bcrypt.hashpw(plaintext.encode("utf-8"), bcrypt.gensalt(rounds=12))
        self.password_hash = hashed.decode("utf-8")

    def check_password(self, plaintext: str) -> bool:
        data = plaintext.encode("utf-8")
        if len(data) > MAX_PASSWORD_BYTES:
            return False
        return bcrypt.checkpw(data, self.password_hash.encode("utf-8"))

    def bump_session_version(self) -> None:
        self.session_version = (self.session_version or 1) + 1

    def __repr__(self) -> str:
        return f"<User {self.username}>"


# Case-insensitive uniqueness: "Admin" and "admin" cannot coexist.
db.Index("uq_users_username_lower", func.lower(User.username), unique=True)
