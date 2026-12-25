"""
run.py — Development entry point
==================================
Run from the project root:
    python run.py

Uses FLASK_ENV / APP_ENV from .env (default: development).  When
DEV_INLINE_JOBS is on (the development default) the background job
worker runs as a thread in this process, so no second terminal is
needed.  Otherwise start it with:  flask --app wsgi worker
"""
import os

from dotenv import load_dotenv

load_dotenv()  # Load .env BEFORE importing the app

from app.app import create_app  # noqa: E402
from app.jobs.worker import start_inline_worker  # noqa: E402

application = create_app()

if __name__ == "__main__":
    debug = application.config.get("DEBUG", False)
    # With the debug reloader, only the reloaded child runs the worker.
    if application.config["DEV_INLINE_JOBS"] and (not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true"):
        start_inline_worker(application)
    application.run(
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        debug=debug,
    )
