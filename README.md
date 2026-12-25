# CertIssuer: verifiable certificates in minutes

Upload a certificate design and a spreadsheet of names. CertIssuer generates one
personalised certificate per row (PNG or PDF), can email each one to its recipient, and
gives every certificate a QR code and a public page where anyone can confirm it is genuine.

## Contents

[Features](#features) · [How it works for users](#how-it-works-for-users) ·
[Architecture](#architecture) · [Run locally](#run-locally) · [Deploy to EC2](#deploy-to-ec2-ubuntu-22042404) ·
[Fonts](#fonts) · [Security](#security) · [Configuration](#configuration) ·
[Troubleshooting](#troubleshooting) · [Before launch](#before-launch)

## Features

**Designing**
- **Visual editor**: place up to 8 text fields on your design, each bound to a spreadsheet
  column (name, course, date, …). Drag to move; drag any of the **four corners** to resize.
  Centre guides snap into place. Works with mouse, touch and keyboard (arrow keys nudge,
  Shift for bigger steps).
- **56 fonts, shown as they look.** The font picker previews every font in its own style,
  with search and category tabs (Sans serif, Serif, Formal & display, Script, Multilingual).
  Tags show which fonts have real bold and italic.
- **Text styles**: bold, italic, UPPERCASE, letter spacing, outline (any colour) and a soft
  shadow. Long names automatically shrink to fit their box.
- **Colours**: a 25-colour palette of certificate inks plus a free colour picker, and an
  eyedropper (Chrome/Edge) that samples a colour straight from your design.
- **Exact preview**: renders a real row on the server using the same code that creates the
  final certificates, so what you see is what you get.
- **QR code** and printed **certificate ID**, both movable and resizable.

**Generating and delivering**
- **Background generation** with a live progress bar. You can leave the page, and a crash
  resumes where it stopped without duplicates.
- **Outputs**: PNG or PDF, ZIP download (duplicate names handled), CSV export of
  verification links.
- **Email delivery**: one email per recipient with the certificate attached and a share
  link. Pluggable backend: console, file or SMTP.
- **Hindi and other scripts**: automatic fallback fonts cover Devanagari and more.

**Verifying and sharing**
- **Public pages**: `/verify/<id>` confirms validity; `/c/<id>` shows the certificate with
  download, copy-link and an "Add to LinkedIn" button.
- **Revocation** of single certificates or a whole batch, with an optional reason that
  shows on the verification page.

**Accounts and safety**
- Sign-up with email confirmation, login by username or email, password reset, account
  settings and self-service deletion.
- Monthly certificate and storage quotas per user, rate limits, temporary account lockout,
  CSRF protection and a strict Content-Security-Policy. See [Security](#security).

## How it works for users

1. **Upload** a design (PNG or JPEG, up to 10 MB) and a recipients file (`.xlsx` or `.csv`,
   up to 2 MB, up to 300 rows). The first row must be column headers, for example:

   | Name | Course | Email |
   |---|---|---|
   | Ada Lovelace | Analytical Engines | ada@example.com |

2. **Design.** Field 1 is the recipient name. Use **+ Add text field** for more (course,
   date, …). Pick a font, style and colour for each, then turn on the QR code if you want
   one. Choose an **email column** if you plan to email the certificates. Press
   **Preview exact output** to check any row.
3. **Generate.** The progress page updates live. When it finishes you can download the ZIP
   or CSV, email recipients, or open any certificate's public page.
4. **Manage.** Revoke a certificate, resend a failed email, or delete the batch. Deleting
   removes the files but keeps verification records, so issued certificates keep verifying.

## Architecture

```
Browser → Nginx (443) → Gunicorn (127.0.0.1:8000) → Flask ─┬─ PostgreSQL (data + job queue)
                                                           └─ Local disk (storage/)
                         flask worker (systemd) ───────────┘  renders certificates, sends email
```

Background jobs are rows in PostgreSQL, claimed with `FOR UPDATE SKIP LOCKED`, so no
Redis or Celery is needed.

```
app/
  app.py              application factory, security headers, error pages
  config.py           all settings (environment variables)
  extensions.py       CSRF, Flask-Migrate, Flask-Limiter
  models/             User, CertificateBatch, Certificate, Job
  routes/             auth, account, certificates (batches + editor), verify + public pages,
                      landing/legal/health/font previews
  services/           storage (safe paths), mail, tokens, quotas, layout validation
  jobs/               queue, handlers (generate / email / cleanup), worker + CLI
  utils/              fonts (registry), image_helpers (rendering), upload validation,
                      spreadsheet reading
  templates/          Jinja templates (pages, emails)
  static/             CSS, JS (no inline scripts), fonts/ (+ fonts.json manifest)
migrations/           Alembic migrations (flask db upgrade)
scripts/              fetch_fonts.py (downloads the bundled fonts)
deploy/               nginx, gunicorn, systemd (web + worker), setup.sh, backup.sh
tests/                pytest suite (SQLite by default, PostgreSQL via TEST_DATABASE_URL)
```

## Run locally

Requires Python 3.10+ and PostgreSQL. The quickest way to get PostgreSQL (plus a fake
mail inbox) is `docker compose -f docker-compose.dev.yml up -d`.

**Windows (PowerShell)**

```powershell
.\start_app.ps1
```

**Linux / macOS**

```bash
./start_app.sh
```

Both scripts do the same steps:
1. Create `.venv` if it's missing.
2. Copy `.env.example` to `.env` the first time.
3. Install dependencies.
4. Run `flask --app wsgi db upgrade`.
5. Start `python run.py`.

Then open http://127.0.0.1:5000. In development the background worker runs inside the
dev server (`DEV_INLINE_JOBS=True`), so one terminal is enough. To reach the dev server
from another device, set `HOST=0.0.0.0` in `.env`.

To do the same steps by hand:

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                  # then edit DATABASE_URL, SECRET_KEY
flask --app wsgi db upgrade
python run.py
```

Useful commands:

| Command | What it does |
|---|---|
| `flask --app wsgi db upgrade` | Apply database migrations |
| `flask --app wsgi worker` | Run the background worker (production, or if `DEV_INLINE_JOBS` is off) |
| `flask --app wsgi worker --once` | Process due jobs, then exit |
| `flask --app wsgi cleanup` | Delete stale drafts, stray uploads and old jobs |
| `python scripts/fetch_fonts.py` | Download any missing fonts (see [Fonts](#fonts)) |

### Email without an SMTP server

| `MAIL_BACKEND` | What happens |
|---|---|
| `console` (default) | Emails, including verification and reset links, are printed in the server log |
| `file` | Each email is saved as an `.eml` file in `instance/mail/`. Open it in Outlook or Thunderbird |
| `smtp` | Sent through `MAIL_SERVER`, e.g. Amazon SES, Brevo, Mailgun, Gmail, or Mailpit from `docker-compose.dev.yml` |

When you have a provider, set `MAIL_BACKEND=smtp` plus `MAIL_SERVER`, `MAIL_PORT`,
`MAIL_USERNAME`, `MAIL_PASSWORD` and `MAIL_FROM`. No code changes are needed.
`REQUIRE_EMAIL_VERIFICATION` decides whether users must confirm their email before
creating certificates. It defaults to **on** in production, so only run production
without SMTP if you also set it to `False`. `setup.sh` handles this automatically.

### Tests

```bash
pytest                                     # in-memory SQLite, no setup
TEST_DATABASE_URL=postgresql://certapp:certapp@localhost:5432/certapp_test pytest
ruff check .
```

The suite has 55 tests covering accounts, uploads, generation, quotas, ownership,
migrations, email, revocation, fonts and security headers. CI
(`.github/workflows/ci.yml`) runs ruff and the suite on both SQLite and PostgreSQL.

## Deploy to EC2 (Ubuntu 22.04/24.04)

1. Point a DNS record at the instance.
2. Open ports 80 and 443 in the security group.
3. Clone the repo to `/home/ubuntu/certissuer`.
4. Run:

```bash
sudo APP_DOMAIN=cert.example.com LETSENCRYPT_EMAIL=you@example.com ./deploy/setup.sh
# With real email:
sudo APP_DOMAIN=… LETSENCRYPT_EMAIL=… MAIL_SERVER=email-smtp.ap-south-1.amazonaws.com \
     MAIL_USERNAME=… MAIL_PASSWORD=… MAIL_FROM="CertIssuer <no-reply@cert.example.com>" ./deploy/setup.sh
```

The script:
- installs packages (including `libraqm0`, for correct Hindi/Arabic text shaping);
- creates the database;
- writes `/etc/certissuer/certissuer.env`;
- runs migrations;
- gets a Let's Encrypt certificate;
- starts the two systemd units, `certissuer` (Gunicorn) and `certissuer-worker`;
- installs nightly backups to `/var/backups/certissuer`.

Copy those backups off the instance. The script is safe to re-run, and keeps the
existing secrets.

**Updating:** `git pull`, then run `sudo ./deploy/setup.sh` again with the same
variables. Alternatively, run `venv/bin/flask --app wsgi db upgrade` and then
`sudo systemctl restart certissuer certissuer-worker`.

**Health check:** `GET /healthz` reports whether the database is reachable and when the
worker last reported in.

### Upgrading an existing installation

The first `flask db upgrade` detects tables created by the old `db.create_all()` and
adds the new columns without touching existing data:
- existing users keep working and are asked to add an email address;
- old batches show as "Untitled batch";
- old certificates keep verifying.

## Fonts

The 56 font families are committed to the repo under `app/static/fonts/` (about 43 MB,
all open-licence fonts from Google Fonts) and served from your own server, with no CDN.
`app/static/fonts/fonts.json` lists them and records which weights and italics exist.

- The editor loads the font files it needs; the font picker shows small server-rendered
  preview images (`/fonts/preview/<name>.png`), so opening the list costs about 100 KB.
- Bold and italic are only offered when a font has a real face for them; they are never
  faked. If a style is unavailable the server ignores it.
- A name containing characters the chosen font lacks (e.g. Hindi in a Latin-only font)
  automatically uses a Noto fallback font.

**To add a font:** append `("Display Name", "ofl/repo-directory", "Category")` to
`FAMILIES` in `scripts/fetch_fonts.py`, then run `python scripts/fetch_fonts.py` and
commit the new files and `fonts.json`. The script skips fonts you already have, and falls
back to guessing file names if GitHub's API rate limit is hit.

## Security

| Area | Implementation |
|---|---|
| Passwords | bcrypt (cost 12). Max 72 bytes and never stripped. Dummy hash for unknown users (no timing oracle) |
| Sessions | Signed, HttpOnly, Secure (prod), SameSite=Lax. `session_version` revokes all sessions on password change |
| Brute force | Flask-Limiter per IP and per login, plus temporary account lockout |
| CSRF | Flask-WTF on every POST, logout included |
| XSS | Jinja autoescaping. CSP `script-src 'self'` with no inline scripts |
| Uploads | Magic bytes, size, pixel-count (decompression bomb) and zip-size (zip bomb) checks. Server-generated filenames. Templates re-encoded |
| Layouts | Everything the editor sends is re-validated server-side. Only fonts from the manifest are accepted |
| Paths | Every file path goes through `storage.safe_join` (`commonpath` check) |
| Access control | Every batch or certificate lookup is scoped to its owner (404 otherwise) |
| CSV export | Formula-injection escaping |
| Privacy | Spreadsheets deleted after generation. Drafts purged after 24 h. Public pages never show emails or usernames |
| Abuse | Monthly certificate and storage quotas. Issuer display name plus a "verified issuer" badge. Report-abuse page |

## Configuration

Every setting is an environment variable; see [.env.example](.env.example). The ones you
are most likely to change:

| Variable | Purpose |
|---|---|
| `DATABASE_URL`, `SECRET_KEY` | Required in production (the app refuses to start with a weak key) |
| `APP_BASE_URL` | Public URL, used in emails, QR codes and share links |
| `MAIL_BACKEND` and `MAIL_*` | Email delivery (see above) |
| `MAX_BATCH_SIZE`, `MAX_FIELDS` | Rows per batch and text fields per certificate |
| `MONTHLY_CERT_QUOTA`, `MAX_STORAGE_MB` | Per-user limits |
| `RATELIMIT_STORAGE_URI` | `redis://…` to share rate limits across workers |

## Troubleshooting

| Problem | Fix |
|---|---|
| Editor looks old or a feature is missing after an update | Hard-refresh with `Ctrl+F5` so the browser loads the new JavaScript |
| Generation stays on "Waiting for a worker…" | In production, check `journalctl -u certissuer-worker`. Locally, make sure `DEV_INLINE_JOBS` isn't set to `False` |
| "Cannot shape complex scripts" warning in the preview | Hindi/Arabic letters can look misplaced where Pillow lacks libraqm (common on Windows). On EC2 `setup.sh` installs it |
| Can't create certificates: "verify your email" | Confirm via the emailed link. Locally, find the link in the server log or `instance/mail/`, or set `REQUIRE_EMAIL_VERIFICATION=False` |
| Uploads over 5 MB fail behind Nginx | Use the supplied `deploy/nginx.conf` (`client_max_body_size 16M`) |
| `flask db upgrade` complains about duplicate usernames | Two accounts differ only by capitalisation; rename one, then rerun |

## Before launch

- Have the **Terms** and **Privacy** pages (`app/templates/pages/`) reviewed and
  completed. They are templates.
- Set up a sending domain with SPF, DKIM and DMARC for your mail provider.
- Set `RATELIMIT_STORAGE_URI=redis://…` if you want rate limits shared across
  Gunicorn workers. The default `memory://` limits each worker separately.
- Copy the nightly backups off the server.

## License

MIT
