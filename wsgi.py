"""
wsgi.py — Gunicorn / Flask CLI entry point
============================================
    gunicorn -c deploy/gunicorn.conf.py wsgi:application
    flask --app wsgi db upgrade
    flask --app wsgi worker

Defaults to the production config; set FLASK_ENV=development in .env
for local work (the Flask CLI loads .env automatically).
"""

import os

from dotenv import load_dotenv

load_dotenv()

from app.app import create_app  # noqa: E402

application = create_app(os.environ.get("APP_ENV") or os.environ.get("FLASK_ENV") or "production")
app = application
