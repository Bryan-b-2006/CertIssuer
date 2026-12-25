#!/usr/bin/env bash
# ============================================================================
# setup.sh — provision CertIssuer on a fresh Ubuntu (22.04/24.04) EC2 instance
# ============================================================================
# Usage (from the cloned repo, e.g. /home/ubuntu/certissuer):
#
#   sudo APP_DOMAIN=cert.example.com LETSENCRYPT_EMAIL=ops@example.com ./deploy/setup.sh
#
# Optional real email delivery (otherwise emails are only logged and
# email verification is not required):
#
#   sudo APP_DOMAIN=… LETSENCRYPT_EMAIL=… \
#        MAIL_SERVER=email-smtp.ap-south-1.amazonaws.com MAIL_USERNAME=… MAIL_PASSWORD=… \
#        MAIL_FROM="CertIssuer <no-reply@cert.example.com>" ./deploy/setup.sh
#
# Safe to re-run: existing secrets in /etc/certissuer/certissuer.env are kept,
# migrations are applied, and services are restarted.
#
# What it does:
#   1. Installs system packages (Python, PostgreSQL, Nginx, certbot, libraqm)
#   2. Creates the PostgreSQL role and database
#   3. Creates the virtualenv and installs dependencies
#   4. Writes /etc/certissuer/certissuer.env (mode 600)
#   5. Runs database migrations
#   6. Configures Nginx + Let's Encrypt HTTPS
#   7. Installs and starts the web + worker systemd services
#   8. Installs nightly backups and caps journald log size
# ============================================================================
set -euo pipefail

APP_DOMAIN="${APP_DOMAIN:-}"
LETSENCRYPT_EMAIL="${LETSENCRYPT_EMAIL:-}"
APP_DIR="${APP_DIR:-/home/ubuntu/certissuer}"
APP_USER="${APP_USER:-ubuntu}"
DB_NAME="${DB_NAME:-certapp}"
DB_USER="${DB_USER:-certapp}"
ENV_FILE=/etc/certissuer/certissuer.env
GUNICORN_WORKERS="${GUNICORN_WORKERS:-2}"
GUNICORN_THREADS="${GUNICORN_THREADS:-2}"

if [[ -z "$APP_DOMAIN" || -z "$LETSENCRYPT_EMAIL" ]]; then
    echo "ERROR: APP_DOMAIN and LETSENCRYPT_EMAIL are required."
    echo "  sudo APP_DOMAIN=cert.example.com LETSENCRYPT_EMAIL=ops@example.com ./deploy/setup.sh"
    exit 1
fi
if [[ ! -d "$APP_DIR" ]]; then
    echo "ERROR: clone the repository to $APP_DIR first."
    exit 1
fi

# Re-use secrets from a previous run so sessions and DB access survive.
existing() { [[ -f "$ENV_FILE" ]] && grep -E "^$1=" "$ENV_FILE" | head -1 | cut -d= -f2- || true; }
SECRET_KEY="${SECRET_KEY:-$(existing SECRET_KEY)}"
SECRET_KEY="${SECRET_KEY:-$(openssl rand -hex 32)}"
DB_PASSWORD="${DB_PASSWORD:-$(existing DATABASE_URL | sed -E 's#^postgresql://[^:]+:([^@]+)@.*#\1#')}"
DB_PASSWORD="${DB_PASSWORD:-$(openssl rand -base64 24 | tr -d '=+/' | cut -c1-24)}"

MAIL_SERVER="${MAIL_SERVER:-$(existing MAIL_SERVER)}"
MAIL_PORT="${MAIL_PORT:-$(existing MAIL_PORT)}"; MAIL_PORT="${MAIL_PORT:-587}"
MAIL_USERNAME="${MAIL_USERNAME:-$(existing MAIL_USERNAME)}"
MAIL_PASSWORD="${MAIL_PASSWORD:-$(existing MAIL_PASSWORD)}"
MAIL_FROM="${MAIL_FROM:-$(existing MAIL_FROM)}"; MAIL_FROM="${MAIL_FROM:-CertIssuer <no-reply@${APP_DOMAIN}>}"
SUPPORT_EMAIL="${SUPPORT_EMAIL:-$(existing SUPPORT_EMAIL)}"; SUPPORT_EMAIL="${SUPPORT_EMAIL:-$LETSENCRYPT_EMAIL}"
if [[ -n "$MAIL_SERVER" ]]; then
    MAIL_BACKEND=smtp; REQUIRE_EMAIL_VERIFICATION=True
else
    MAIL_BACKEND=console; REQUIRE_EMAIL_VERIFICATION=False
fi

echo "== [1/8] System packages"
apt-get update -y
DEBIAN_FRONTEND=noninteractive apt-get upgrade -y
DEBIAN_FRONTEND=noninteractive apt-get install -y \
    python3 python3-pip python3-venv \
    postgresql postgresql-contrib libpq-dev \
    nginx certbot \
    libraqm0 fonts-dejavu-core openssl cron

echo "== [2/8] PostgreSQL"
sudo -u postgres psql -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '${DB_USER}') THEN
        CREATE ROLE ${DB_USER} LOGIN PASSWORD '${DB_PASSWORD}';
    ELSE
        ALTER ROLE ${DB_USER} WITH LOGIN PASSWORD '${DB_PASSWORD}';
    END IF;
END
\$\$;
SQL
if ! sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='${DB_NAME}'" | grep -q 1; then
    sudo -u postgres createdb -O "${DB_USER}" "${DB_NAME}"
fi

echo "== [3/8] Python environment"
cd "$APP_DIR"
sudo -u "$APP_USER" python3 -m venv venv
sudo -u "$APP_USER" venv/bin/pip install --upgrade pip
sudo -u "$APP_USER" venv/bin/pip install -r requirements.txt
install -d -o "$APP_USER" -g "$APP_USER" -m 750 storage uploads

echo "== [4/8] Environment file"
install -d -m 750 /etc/certissuer
umask 077
cat >"$ENV_FILE" <<EOF
FLASK_ENV=production
SECRET_KEY=${SECRET_KEY}
DATABASE_URL=postgresql://${DB_USER}:${DB_PASSWORD}@localhost:5432/${DB_NAME}
APP_BASE_URL=https://${APP_DOMAIN}
SUPPORT_EMAIL=${SUPPORT_EMAIL}
STORAGE_DIR=${APP_DIR}/storage
UPLOAD_DIR=${APP_DIR}/uploads
SESSION_COOKIE_SECURE=True
REQUIRE_EMAIL_VERIFICATION=${REQUIRE_EMAIL_VERIFICATION}
MAIL_BACKEND=${MAIL_BACKEND}
MAIL_SERVER=${MAIL_SERVER}
MAIL_PORT=${MAIL_PORT}
MAIL_USE_TLS=True
MAIL_USERNAME=${MAIL_USERNAME}
MAIL_PASSWORD=${MAIL_PASSWORD}
MAIL_FROM=${MAIL_FROM}
GUNICORN_WORKERS=${GUNICORN_WORKERS}
GUNICORN_THREADS=${GUNICORN_THREADS}
GUNICORN_LOG_LEVEL=info
LOG_LEVEL=INFO
EOF
umask 022
chmod 600 "$ENV_FILE"

echo "== [5/8] Database migrations"
(set -a; source "$ENV_FILE"; set +a; cd "$APP_DIR" && sudo --preserve-env -u "$APP_USER" venv/bin/flask --app wsgi db upgrade)

echo "== [6/8] Nginx + HTTPS"
mkdir -p /var/www/certissuer/.well-known/acme-challenge
rm -f /etc/nginx/sites-enabled/default
if [[ ! -f "/etc/letsencrypt/live/${APP_DOMAIN}/fullchain.pem" ]]; then
    # Bootstrap: HTTP-only server so certbot can answer the ACME challenge.
    cat >/etc/nginx/sites-available/certissuer <<EOF
server {
    listen 80;
    server_name ${APP_DOMAIN};
    location /.well-known/acme-challenge/ { root /var/www/certissuer; }
    location / { return 503; }
}
EOF
    ln -sf /etc/nginx/sites-available/certissuer /etc/nginx/sites-enabled/certissuer
    nginx -t && systemctl reload nginx
    certbot certonly --webroot -w /var/www/certissuer \
        --non-interactive --agree-tos -m "${LETSENCRYPT_EMAIL}" -d "${APP_DOMAIN}"
fi
sed "s/your-domain.com/${APP_DOMAIN}/g; s#/home/ubuntu/certissuer#${APP_DIR}#g" deploy/nginx.conf \
    >/etc/nginx/sites-available/certissuer
ln -sf /etc/nginx/sites-available/certissuer /etc/nginx/sites-enabled/certissuer
nginx -t
systemctl reload nginx
# Reload Nginx whenever certbot renews the certificate.
install -d /etc/letsencrypt/renewal-hooks/deploy
printf '#!/bin/sh\nsystemctl reload nginx\n' >/etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh
chmod +x /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh

echo "== [7/8] systemd services"
for unit in certissuer.service certissuer-worker.service; do
    sed "s#/home/ubuntu/certissuer#${APP_DIR}#g; s/^User=ubuntu/User=${APP_USER}/; s/^Group=ubuntu/Group=${APP_USER}/" \
        "deploy/${unit}" >"/etc/systemd/system/${unit}"
done
systemctl daemon-reload
systemctl enable certissuer certissuer-worker
systemctl restart certissuer certissuer-worker

echo "== [8/8] Backups and log retention"
install -m 750 deploy/backup.sh /usr/local/bin/certissuer-backup
cat >/etc/cron.d/certissuer-backup <<EOF
# Nightly CertIssuer backup at 02:30 UTC
30 2 * * * root /usr/local/bin/certissuer-backup >>/var/log/certissuer-backup.log 2>&1
EOF
mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=500M\n' >/etc/systemd/journald.conf.d/certissuer.conf
systemctl restart systemd-journald

sleep 2
systemctl --no-pager --lines=5 status certissuer certissuer-worker || true
curl -fsS "https://${APP_DOMAIN}/healthz" || echo "(health check not reachable yet: check DNS and security groups)"

echo
echo "Setup complete: https://${APP_DOMAIN}"
echo "  Env file:      ${ENV_FILE}"
echo "  Web logs:      journalctl -u certissuer -f"
echo "  Worker logs:   journalctl -u certissuer-worker -f"
echo "  Backups:       /var/backups/certissuer (copy them off-server!)"
if [[ "$MAIL_BACKEND" != "smtp" ]]; then
    echo "  NOTE: email is in console mode (logged, not sent) and email verification is off."
    echo "        Re-run with MAIL_SERVER/MAIL_USERNAME/MAIL_PASSWORD set to enable real email."
fi
