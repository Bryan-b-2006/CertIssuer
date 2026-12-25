"""
config.py — Application Configuration
======================================
Centralizes all configuration for the Flask application.
Every setting is read from environment variables so secrets never
live in source code.  See .env.example for the full list.

Environment classes:
- DevelopmentConfig  — localhost, HTTP cookies, inline job worker.
- ProductionConfig   — validated secrets, secure cookies, separate worker.
- TestingConfig      — used by the pytest suite.
"""

import os
from datetime import timedelta

_DEFAULT_SECRET = "CHANGE-ME-IN-PRODUCTION"
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_PROJECT_DIR = os.path.dirname(_APP_DIR)


def _env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return int(value)


class BaseConfig:
    """Settings shared by every environment."""

    # ── Core ────────────────────────────────────────────────────────
    SECRET_KEY = os.environ.get("SECRET_KEY", _DEFAULT_SECRET)
    # Public URL of the site, used in emails, QR codes and share links.
    APP_BASE_URL = os.environ.get("APP_BASE_URL", "http://localhost:5000").rstrip("/")
    APP_NAME = os.environ.get("APP_NAME", "CertIssuer")
    SUPPORT_EMAIL = os.environ.get("SUPPORT_EMAIL", "support@example.com")

    # ── Database ────────────────────────────────────────────────────
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        "postgresql://certapp:certapp@localhost:5432/certapp",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # ── Session security ────────────────────────────────────────────
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", True)
    # Lax (not Strict) so links from verification/reset emails keep
    # the user logged in.  CSRF tokens protect every POST.
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = timedelta(
        minutes=_env_int("SESSION_LIFETIME_MINUTES", 60)
    )
    # Trust X-Forwarded-For / -Proto from exactly one proxy (Nginx).
    PROXY_FIX = _env_bool("PROXY_FIX", False)

    # ── Accounts ────────────────────────────────────────────────────
    REQUIRE_EMAIL_VERIFICATION = _env_bool("REQUIRE_EMAIL_VERIFICATION", False)
    LOGIN_MAX_FAILURES = _env_int("LOGIN_MAX_FAILURES", 5)
    LOGIN_LOCKOUT_MINUTES = _env_int("LOGIN_LOCKOUT_MINUTES", 15)
    EMAIL_TOKEN_MAX_AGE = _env_int("EMAIL_TOKEN_MAX_AGE_HOURS", 48) * 3600
    RESET_TOKEN_MAX_AGE = _env_int("RESET_TOKEN_MAX_AGE_MINUTES", 60) * 60

    # ── Rate limiting (Flask-Limiter) ───────────────────────────────
    RATELIMIT_ENABLED = _env_bool("RATELIMIT_ENABLED", True)
    # memory:// is per-process.  Use redis://localhost:6379 to share
    # limits across Gunicorn workers.
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True

    # ── Upload limits ───────────────────────────────────────────────
    MAX_CONTENT_LENGTH = 15 * 1024 * 1024        # whole request
    MAX_TEMPLATE_SIZE = 10 * 1024 * 1024         # template image bytes
    MAX_TEMPLATE_PIXELS = _env_int("MAX_TEMPLATE_PIXELS", 40_000_000)
    MIN_TEMPLATE_SIDE = 200
    MAX_EXCEL_SIZE = 2 * 1024 * 1024             # spreadsheet bytes
    MAX_XLSX_UNCOMPRESSED = 50 * 1024 * 1024     # zip-bomb guard
    MAX_COLUMNS = 50

    # ── File storage ────────────────────────────────────────────────
    STORAGE_DIR = os.environ.get("STORAGE_DIR", os.path.join(_PROJECT_DIR, "storage"))
    UPLOAD_DIR = os.environ.get("UPLOAD_DIR", os.path.join(_PROJECT_DIR, "uploads"))

    # ── Certificate generation & quotas ─────────────────────────────
    MAX_BATCH_SIZE = _env_int("MAX_BATCH_SIZE", 300)
    MAX_NAME_LENGTH = _env_int("MAX_NAME_LENGTH", 120)
    MAX_FIELDS = _env_int("MAX_FIELDS", 8)
    MONTHLY_CERT_QUOTA = _env_int("MONTHLY_CERT_QUOTA", 2000)
    MAX_STORAGE_MB = _env_int("MAX_STORAGE_MB", 1024)
    DRAFT_TTL_HOURS = _env_int("DRAFT_TTL_HOURS", 24)
    PDF_RESOLUTION = 150

    # ── Background jobs ─────────────────────────────────────────────
    # Run the job worker in a thread inside the web process.  Handy
    # for localhost; production runs `flask worker` separately.
    DEV_INLINE_JOBS = _env_bool("DEV_INLINE_JOBS", False)
    JOB_POLL_SECONDS = float(os.environ.get("JOB_POLL_SECONDS", "2"))
    JOB_STALE_SECONDS = _env_int("JOB_STALE_SECONDS", 900)
    JOB_MAX_ATTEMPTS = _env_int("JOB_MAX_ATTEMPTS", 3)

    # ── Email ───────────────────────────────────────────────────────
    # console = log messages, file = write .eml files, smtp = send.
    MAIL_BACKEND = os.environ.get("MAIL_BACKEND", "console").lower()
    MAIL_FILE_DIR = os.environ.get("MAIL_FILE_DIR", os.path.join(_PROJECT_DIR, "instance", "mail"))
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = _env_int("MAIL_PORT", 587)
    MAIL_USE_TLS = _env_bool("MAIL_USE_TLS", True)
    MAIL_USE_SSL = _env_bool("MAIL_USE_SSL", False)
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_FROM = os.environ.get("MAIL_FROM", "CertIssuer <no-reply@example.com>")
    MAIL_TIMEOUT = _env_int("MAIL_TIMEOUT", 20)
    MAIL_RATE_PER_MIN = _env_int("MAIL_RATE_PER_MIN", 30)

    # ── Logging ─────────────────────────────────────────────────────
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")

    @classmethod
    def validate(cls) -> None:
        """Hook for environment-specific startup checks."""


class DevelopmentConfig(BaseConfig):
    DEBUG = True
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)
    DEV_INLINE_JOBS = _env_bool("DEV_INLINE_JOBS", True)
    LOG_LEVEL = os.environ.get("LOG_LEVEL", "DEBUG")


class ProductionConfig(BaseConfig):
    DEBUG = False
    SESSION_COOKIE_SECURE = True
    PROXY_FIX = _env_bool("PROXY_FIX", True)
    REQUIRE_EMAIL_VERIFICATION = _env_bool("REQUIRE_EMAIL_VERIFICATION", True)

    @classmethod
    def validate(cls) -> None:
        """Fail fast instead of running with insecure defaults."""
        secret = os.environ.get("SECRET_KEY", "")
        if not secret or secret == _DEFAULT_SECRET or len(secret) < 32:
            raise RuntimeError(
                "SECRET_KEY must be set to a random value of at least 32 characters in production."
            )
        if not os.environ.get("DATABASE_URL"):
            raise RuntimeError("DATABASE_URL must be set in production.")
        if cls.MAIL_BACKEND == "smtp" and not cls.MAIL_SERVER:
            raise RuntimeError("MAIL_BACKEND=smtp requires MAIL_SERVER.")


class TestingConfig(BaseConfig):
    TESTING = True
    SECRET_KEY = "test-secret-key-that-is-long-enough-1234567890"
    SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL", "sqlite://")
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    SESSION_COOKIE_SECURE = False
    MAIL_BACKEND = "memory"
    MAIL_RATE_PER_MIN = 0
    DEV_INLINE_JOBS = False
    REQUIRE_EMAIL_VERIFICATION = True
    LOG_LEVEL = "WARNING"


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
    "default": DevelopmentConfig,
}
