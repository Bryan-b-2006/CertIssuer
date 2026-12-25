#!/usr/bin/env bash
# start_app.sh — run CertIssuer locally (Linux/macOS/Git Bash).
#   ./start_app.sh            install deps, migrate, start dev server (+ inline job worker)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

VENV=""
for candidate in .venv venv; do
    if [[ -d "$candidate" ]]; then VENV="$candidate"; break; fi
done
if [[ -z "$VENV" ]]; then
    echo "Creating virtual environment in .venv"
    python3 -m venv .venv
    VENV=.venv
fi

if [[ -f "$VENV/bin/activate" ]]; then
    # shellcheck disable=SC1090,SC1091
    source "$VENV/bin/activate"
else
    # shellcheck disable=SC1090,SC1091
    source "$VENV/Scripts/activate"   # Git Bash on Windows
fi

[[ -f .env ]] || { cp .env.example .env; echo "Created .env from .env.example: review it."; }

pip install --quiet -r requirements.txt
flask --app wsgi db upgrade
python run.py
