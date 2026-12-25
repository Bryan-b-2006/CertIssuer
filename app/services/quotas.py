"""
services/quotas.py — Per-user usage limits
===========================================
Public sign-up means anyone can create an account, so usage is
capped per user: certificates per calendar month (UTC) and total
disk usage.  Limits come from config and can be raised per deploy.
"""

from datetime import datetime, timezone

from flask import current_app
from sqlalchemy import func

from app.models.database import db
from app.models.certificate import Certificate
from app.services import storage


class QuotaError(Exception):
    pass


def month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def certificates_this_month(user_id) -> int:
    return (
        db.session.query(func.count(Certificate.id))
        .filter(Certificate.user_id == user_id, Certificate.created_at >= month_start())
        .scalar()
        or 0
    )


def storage_used_mb(user_id) -> float:
    return storage.dir_size_bytes(storage.user_dir(user_id)) / (1024 * 1024)


def check_storage(user_id) -> None:
    limit = current_app.config["MAX_STORAGE_MB"]
    if storage_used_mb(user_id) >= limit:
        raise QuotaError(
            f"You have reached your storage limit of {limit} MB. Delete old batches to free space."
        )


def check_monthly(user_id, adding: int) -> None:
    limit = current_app.config["MONTHLY_CERT_QUOTA"]
    used = certificates_this_month(user_id)
    if used + adding > limit:
        remaining = max(0, limit - used)
        raise QuotaError(
            f"This batch needs {adding} certificates but only {remaining} remain in your monthly "
            f"limit of {limit}."
        )


def usage_summary(user_id) -> dict:
    cfg = current_app.config
    used, limit = certificates_this_month(user_id), cfg["MONTHLY_CERT_QUOTA"]
    mb, mb_limit = storage_used_mb(user_id), cfg["MAX_STORAGE_MB"]

    def pct(a, b):
        return min(100, round(a * 100 / b)) if b else 0

    return {
        "certs_used": used,
        "certs_limit": limit,
        "certs_pct": pct(used, limit),
        "storage_mb": round(mb, 1),
        "storage_limit_mb": mb_limit,
        "storage_pct": pct(mb, mb_limit),
    }
