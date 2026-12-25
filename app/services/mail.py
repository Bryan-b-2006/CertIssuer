"""
services/mail.py — Pluggable email delivery
============================================
MAIL_BACKEND selects how mail leaves the app:

    console  log the message (default; no setup needed)
    file     write .eml files to MAIL_FILE_DIR (open them in any mail client)
    smtp     send through MAIL_SERVER (Amazon SES, Mailgun, Gmail, Mailpit…)
    memory   keep messages in app.extensions["mail_outbox"] (tests)

Switching to real delivery later is only an environment change.
"""

import os
import smtplib
import ssl
import uuid
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid, formatdate

from flask import current_app, render_template

logger = logging.getLogger(__name__)


class MailError(Exception):
    pass


@dataclass
class Attachment:
    filename: str
    data: bytes
    mimetype: str = "application/octet-stream"


@dataclass
class Message:
    to: str
    subject: str
    text: str
    html: str | None = None
    attachments: list[Attachment] = field(default_factory=list)


def build_email(msg: Message) -> EmailMessage:
    cfg = current_app.config
    em = EmailMessage()
    em["From"] = cfg["MAIL_FROM"]
    em["To"] = msg.to
    em["Subject"] = msg.subject
    em["Date"] = formatdate(localtime=False)
    em["Message-ID"] = make_msgid()
    em.set_content(msg.text)
    if msg.html:
        em.add_alternative(msg.html, subtype="html")
    for att in msg.attachments:
        maintype, _, subtype = att.mimetype.partition("/")
        em.add_attachment(att.data, maintype=maintype, subtype=subtype or "octet-stream", filename=att.filename)
    return em


def send(msg: Message) -> None:
    """Deliver *msg* with the configured backend; raises MailError on failure."""
    backend = current_app.config["MAIL_BACKEND"]
    em = build_email(msg)

    if backend == "console":
        logger.info("[mail:console] To=%s Subject=%s\n%s", msg.to, msg.subject, msg.text)
    elif backend == "file":
        out_dir = current_app.config["MAIL_FILE_DIR"]
        os.makedirs(out_dir, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        path = os.path.join(out_dir, f"{stamp}-{uuid.uuid4().hex[:8]}.eml")
        with open(path, "wb") as fh:
            fh.write(em.as_bytes())
        logger.info("[mail:file] wrote %s", path)
    elif backend == "memory":
        current_app.extensions.setdefault("mail_outbox", []).append(em)
    elif backend == "smtp":
        _send_smtp(em)
    else:
        raise MailError(f"Unknown MAIL_BACKEND: {backend}")


def _send_smtp(em: EmailMessage) -> None:
    cfg = current_app.config
    if not cfg["MAIL_SERVER"]:
        raise MailError("MAIL_SERVER is not configured.")
    try:
        if cfg["MAIL_USE_SSL"]:
            server = smtplib.SMTP_SSL(
                cfg["MAIL_SERVER"], cfg["MAIL_PORT"],
                timeout=cfg["MAIL_TIMEOUT"], context=ssl.create_default_context(),
            )
        else:
            server = smtplib.SMTP(cfg["MAIL_SERVER"], cfg["MAIL_PORT"], timeout=cfg["MAIL_TIMEOUT"])
        with server:
            if cfg["MAIL_USE_TLS"] and not cfg["MAIL_USE_SSL"]:
                server.starttls(context=ssl.create_default_context())
            if cfg["MAIL_USERNAME"]:
                server.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
            server.send_message(em)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"SMTP delivery failed: {exc.__class__.__name__}") from exc


def send_template(to: str, subject: str, template: str, attachments=None, **context) -> None:
    """Render emails/<template>.txt (+ .html) and send them."""
    context.setdefault("app_name", current_app.config["APP_NAME"])
    context.setdefault("base_url", current_app.config["APP_BASE_URL"])
    text = render_template(f"emails/{template}.txt", **context)
    html = render_template(f"emails/{template}.html", **context)
    send(Message(to=to, subject=subject, text=text, html=html, attachments=attachments or []))


def is_deliverable() -> bool:
    """True when mail actually leaves the server (vs. console/file dev modes)."""
    return current_app.config["MAIL_BACKEND"] == "smtp"
