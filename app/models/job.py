"""
models/job.py — Background job queue tables
=============================================
A minimal job queue stored in PostgreSQL.  Workers claim jobs with
SELECT … FOR UPDATE SKIP LOCKED, so several workers can run safely
and no extra infrastructure (Redis, RabbitMQ) is needed.
"""

import uuid

from app.models.database import db, UUIDType, JSONType, utcnow

JOB_STATUSES = ("queued", "running", "done", "failed")


class Job(db.Model):
    __tablename__ = "jobs"
    __table_args__ = (db.Index("ix_jobs_status_run_after", "status", "run_after"),)

    id = db.Column(UUIDType, primary_key=True, default=uuid.uuid4)
    type = db.Column(db.String(40), nullable=False)
    payload = db.Column(JSONType, nullable=False, default=dict)
    status = db.Column(db.String(16), nullable=False, default="queued")
    attempts = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=3)
    run_after = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    locked_at = db.Column(db.DateTime(timezone=True), nullable=True)
    locked_by = db.Column(db.String(100), nullable=True)
    last_error = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<Job {self.type} {self.status}>"


class WorkerHeartbeat(db.Model):
    """One row per worker, updated every poll; used by /healthz."""

    __tablename__ = "worker_heartbeats"

    worker_id = db.Column(db.String(100), primary_key=True)
    last_seen = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
