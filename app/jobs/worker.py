"""
jobs/worker.py — Worker loop and `flask worker` CLI command
============================================================
Production (EC2):   flask --app wsgi worker        (systemd unit)
Localhost:          flask --app wsgi worker        (second terminal)
                    or DEV_INLINE_JOBS=1 to run it as a thread in the dev server
Tests / one-off:    flask --app wsgi worker --once
"""

import signal
import threading
import time
import logging

import click
from flask import Flask, current_app
from sqlalchemy.exc import SQLAlchemyError

from app.jobs import handlers  # noqa: F401 — registers handlers
from app.jobs.queue import claim_next, run_job, requeue_stale, run_pending, worker_name
from app.models.database import db, utcnow
from app.models.job import WorkerHeartbeat

logger = logging.getLogger(__name__)

CLEANUP_INTERVAL = 3600
HEARTBEAT_INTERVAL = 30


def _heartbeat(worker_id: str) -> None:
    beat = db.session.get(WorkerHeartbeat, worker_id)
    if beat is None:
        beat = WorkerHeartbeat(worker_id=worker_id)
        db.session.add(beat)
    beat.last_seen = utcnow()
    db.session.commit()


def work_loop(stop: threading.Event, worker_id: str | None = None) -> None:
    worker_id = worker_id or worker_name()
    poll = current_app.config["JOB_POLL_SECONDS"]
    last_cleanup = last_beat = 0.0
    logger.info("Worker %s started", worker_id)

    while not stop.is_set():
        try:
            now = time.monotonic()
            if now - last_beat > HEARTBEAT_INTERVAL:
                _heartbeat(worker_id)
                requeue_stale()
                last_beat = now
            if now - last_cleanup > CLEANUP_INTERVAL:
                handlers.cleanup({})
                last_cleanup = now
            job = claim_next(worker_id)
            if job is None:
                stop.wait(poll)
                continue
            run_job(job)
        except SQLAlchemyError:
            db.session.rollback()
            logger.exception("Database error in worker loop; retrying shortly")
            stop.wait(5)
        except Exception:  # noqa: BLE001 — never let the loop die
            db.session.rollback()
            logger.exception("Unexpected error in worker loop")
            stop.wait(5)
        finally:
            db.session.remove()
    logger.info("Worker %s stopped", worker_id)


def start_inline_worker(app: Flask) -> None:
    """Run the worker as a daemon thread inside the web process (dev only)."""
    stop = threading.Event()

    def target():
        with app.app_context():
            work_loop(stop, worker_id=f"{worker_name()}:inline")

    thread = threading.Thread(target=target, name="inline-job-worker", daemon=True)
    thread.start()
    app.extensions["inline_worker"] = (thread, stop)


def register_cli(app: Flask) -> None:
    @app.cli.command("worker")
    @click.option("--once", is_flag=True, help="Process due jobs, then exit.")
    def worker_command(once: bool):
        """Run the background job worker."""
        if once:
            count = run_pending(worker_id=worker_name())
            click.echo(f"Processed {count} job(s).")
            return
        stop = threading.Event()

        def _stop(signum, _frame):
            logger.info("Received signal %s, finishing current job…", signum)
            stop.set()

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)
        work_loop(stop)

    @app.cli.command("cleanup")
    def cleanup_command():
        """Delete abandoned drafts, stray uploads and old jobs."""
        click.echo(handlers.cleanup({}))
