"""
jobs/queue.py — Enqueue, claim and run background jobs
=======================================================
Jobs are rows in the `jobs` table.  `claim_next` locks one queued row
with FOR UPDATE SKIP LOCKED (PostgreSQL), so concurrent workers never
pick the same job.  Failed jobs retry with exponential backoff up to
max_attempts; handlers must therefore be idempotent.
"""

import logging
import socket
import os
from datetime import timedelta

from flask import current_app
from sqlalchemy import select

from app.models.database import db, utcnow
from app.models.job import Job

logger = logging.getLogger(__name__)

# type -> (handler(payload), on_final_failure(payload, error))
HANDLERS: dict = {}


def register(job_type: str, on_failure=None):
    def decorator(fn):
        HANDLERS[job_type] = (fn, on_failure)
        return fn
    return decorator


def worker_name() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def enqueue(job_type: str, payload: dict, delay_seconds: int = 0) -> Job:
    """Add a job to the session; the caller commits."""
    job = Job(
        type=job_type,
        payload=payload,
        status="queued",
        max_attempts=current_app.config["JOB_MAX_ATTEMPTS"],
        run_after=utcnow() + timedelta(seconds=delay_seconds),
    )
    db.session.add(job)
    return job


def requeue_stale() -> int:
    """Return jobs stuck in 'running' (crashed worker) to the queue."""
    cutoff = utcnow() - timedelta(seconds=current_app.config["JOB_STALE_SECONDS"])
    stale = Job.query.filter(Job.status == "running", Job.locked_at < cutoff).all()
    for job in stale:
        job.status = "queued"
        job.locked_at = None
        job.locked_by = None
    if stale:
        db.session.commit()
        logger.warning("Requeued %d stale job(s).", len(stale))
    return len(stale)


def claim_next(worker_id: str) -> Job | None:
    stmt = (
        select(Job)
        .where(Job.status == "queued", Job.run_after <= utcnow())
        .order_by(Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = db.session.execute(stmt).scalar_one_or_none()
    if job is None:
        db.session.rollback()
        return None
    job.status = "running"
    job.locked_at = utcnow()
    job.locked_by = worker_id
    job.attempts += 1
    db.session.commit()
    return job


def run_job(job: Job) -> bool:
    """Execute *job*; returns True on success."""
    handler, on_failure = HANDLERS.get(job.type, (None, None))
    job_id, payload = job.id, dict(job.payload or {})
    if handler is None:
        job.status = "failed"
        job.last_error = f"Unknown job type {job.type}"
        db.session.commit()
        return False
    try:
        handler(payload)
        job = db.session.get(Job, job_id)
        job.status = "done"
        job.finished_at = utcnow()
        job.last_error = None
        db.session.commit()
        return True
    except Exception as exc:  # noqa: BLE001 — record any failure
        db.session.rollback()
        logger.exception("Job %s (%s) failed", job_id, job.type)
        job = db.session.get(Job, job_id)
        job.last_error = f"{exc.__class__.__name__}: {exc}"[:2000]
        job.locked_at = None
        if job.attempts >= job.max_attempts:
            job.status = "failed"
            job.finished_at = utcnow()
            db.session.commit()
            if on_failure:
                try:
                    on_failure(payload, exc)
                    db.session.commit()
                except Exception:  # noqa: BLE001
                    db.session.rollback()
                    logger.exception("on_failure hook for job %s failed", job_id)
        else:
            job.status = "queued"
            job.run_after = utcnow() + timedelta(seconds=10 * (2 ** job.attempts))
            db.session.commit()
        return False


def run_pending(worker_id: str = "inline", limit: int = 100) -> int:
    """Run queued jobs until none are due (used by tests and `flask worker --once`)."""
    count = 0
    while count < limit:
        job = claim_next(worker_id)
        if job is None:
            break
        run_job(job)
        count += 1
    return count
