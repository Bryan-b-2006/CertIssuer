"""
routes/auth.py — Register, login, logout, email verification, password reset
==============================================================================
Security:
- Rate limits per IP (and per username on login) via Flask-Limiter.
- Temporary lockout after LOGIN_MAX_FAILURES failed logins.
- Login runs a dummy bcrypt check for unknown users (no timing leak).
- Sessions are recreated on login (no fixation) and carry
  session_version so they can be revoked.
- Forgot-password never reveals whether an account exists.
"""

import re
import logging
from datetime import timedelta

from flask import (
    Blueprint, render_template, redirect, url_for, flash, session, request, current_app, g,
)
from sqlalchemy import func

from app.extensions import limiter
from app.models.database import db, utcnow
from app.models.user import User, password_problem, dummy_password_check
from app.services import mail, tokens
from app.utils.security import login_user, safe_next_url, login_required

logger = logging.getLogger(__name__)

auth_bp = Blueprint("auth", __name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,40}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _login_key() -> str:
    return "login:" + (request.form.get("login", "") or "").strip().lower()[:254]


def send_verification_email(user: User) -> None:
    token = tokens.make_token(user, "verify-email")
    link = current_app.config["APP_BASE_URL"] + url_for("auth.verify_email", token=token)
    try:
        mail.send_template(user.email, "Confirm your email address", "verify_email", user=user, link=link)
    except mail.MailError:
        logger.exception("Could not send verification email")
        flash("We could not send the verification email right now. Try again from Account settings.", "warning")


# ── REGISTER ────────────────────────────────────────────────────────
@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("5/hour", methods=["POST"])
def register():
    if g.user:
        return redirect(url_for("certificates.dashboard"))
    if request.method == "GET":
        return render_template("register.html", form={})

    form = {
        "username": request.form.get("username", "").strip(),
        "email": request.form.get("email", "").strip().lower(),
        "display_name": request.form.get("display_name", "").strip(),
    }
    password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")

    errors = []
    if not USERNAME_RE.match(form["username"]):
        errors.append("Username must be 3–40 characters: letters, numbers, dot, dash or underscore.")
    if not EMAIL_RE.match(form["email"]) or len(form["email"]) > 254:
        errors.append("Enter a valid email address.")
    if len(form["display_name"]) > 120:
        errors.append("Organisation / display name must be at most 120 characters.")
    problem = password_problem(password)
    if problem:
        errors.append(problem)
    if password != confirm:
        errors.append("Passwords do not match.")
    if not request.form.get("accept_terms"):
        errors.append("You must accept the Terms of Service and Privacy Policy.")

    if not errors:
        if User.query.filter(func.lower(User.username) == form["username"].lower()).first():
            errors.append("That username is already taken.")
        if User.query.filter(User.email == form["email"]).first():
            errors.append("An account with that email already exists. Try logging in or resetting your password.")

    if errors:
        for e in errors:
            flash(e, "danger")
        return render_template("register.html", form=form), 400

    user = User(
        username=form["username"],
        email=form["email"],
        display_name=form["display_name"] or None,
    )
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    logger.info("New user registered: id=%s", user.id)

    send_verification_email(user)
    login_user(user)
    if current_app.config["REQUIRE_EMAIL_VERIFICATION"]:
        flash("Account created! Check your inbox to confirm your email address.", "success")
    else:
        flash("Account created! Welcome aboard.", "success")
    return redirect(url_for("certificates.dashboard"))


# ── LOGIN ───────────────────────────────────────────────────────────
@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("20/minute", methods=["POST"])
@limiter.limit("10/minute", methods=["POST"], key_func=_login_key)
def login():
    if g.user:
        return redirect(url_for("certificates.dashboard"))
    next_url = safe_next_url(request.values.get("next"))
    if request.method == "GET":
        return render_template("login.html", next=next_url)

    identifier = request.form.get("login", "").strip()
    password = request.form.get("password", "")
    user = User.find_by_login(identifier)

    if user is None:
        dummy_password_check(password)
        flash("Invalid username/email or password.", "danger")
        return render_template("login.html", next=next_url, login=identifier), 401

    if user.is_locked():
        flash("Too many failed attempts. Please wait a few minutes or reset your password.", "danger")
        return render_template("login.html", next=next_url, login=identifier), 429

    if not user.check_password(password):
        cfg = current_app.config
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= cfg["LOGIN_MAX_FAILURES"]:
            user.locked_until = utcnow() + timedelta(minutes=cfg["LOGIN_LOCKOUT_MINUTES"])
            user.failed_logins = 0
            logger.warning("Account temporarily locked: id=%s", user.id)
        db.session.commit()
        flash("Invalid username/email or password.", "danger")
        return render_template("login.html", next=next_url, login=identifier), 401

    user.failed_logins = 0
    user.locked_until = None
    db.session.commit()
    login_user(user)
    logger.info("Successful login: id=%s", user.id)
    flash(f"Welcome back, {user.issuer_name}!", "success")
    return redirect(next_url or url_for("certificates.dashboard"))


# ── LOGOUT (POST only: a GET link could be triggered cross-site) ────
@auth_bp.route("/logout", methods=["GET", "POST"])
def logout():
    if request.method == "GET":
        return redirect(url_for("certificates.dashboard") if g.user else url_for("auth.login"))
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))


# ── EMAIL VERIFICATION ──────────────────────────────────────────────
@auth_bp.route("/verify-email/<token>")
def verify_email(token):
    user = tokens.load_token(token, "verify-email", current_app.config["EMAIL_TOKEN_MAX_AGE"])
    if user is None:
        flash("That confirmation link is invalid or has expired. Request a new one from Account settings.", "danger")
        return redirect(url_for("account.settings") if g.user else url_for("auth.login"))
    if not user.email_verified_at:
        user.email_verified_at = utcnow()
        db.session.commit()
    flash("Your email address is confirmed.", "success")
    return redirect(url_for("certificates.dashboard") if g.user else url_for("auth.login"))


@auth_bp.route("/verify-email/resend", methods=["POST"])
@login_required
@limiter.limit("3/hour")
def resend_verification():
    if not g.user.email:
        flash("Add an email address first.", "warning")
    elif g.user.email_verified:
        flash("Your email is already confirmed.", "info")
    else:
        send_verification_email(g.user)
        flash("Confirmation email sent.", "success")
    return redirect(url_for("account.settings"))


# ── PASSWORD RESET ──────────────────────────────────────────────────
@auth_bp.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("5/hour", methods=["POST"])
def forgot_password():
    if request.method == "GET":
        return render_template("forgot_password.html")
    email = request.form.get("email", "").strip().lower()
    user = User.query.filter(User.email == email).first() if EMAIL_RE.match(email) else None
    if user:
        token = tokens.make_token(user, "reset-password")
        link = current_app.config["APP_BASE_URL"] + url_for("auth.reset_password", token=token)
        try:
            mail.send_template(user.email, "Reset your password", "reset_password", user=user, link=link)
        except mail.MailError:
            logger.exception("Could not send reset email")
    flash("If an account exists for that email, a reset link is on its way.", "info")
    return redirect(url_for("auth.login"))


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
@limiter.limit("10/hour", methods=["POST"])
def reset_password(token):
    user = tokens.load_token(token, "reset-password", current_app.config["RESET_TOKEN_MAX_AGE"])
    if user is None:
        flash("That reset link is invalid, expired or already used.", "danger")
        return redirect(url_for("auth.forgot_password"))
    if request.method == "GET":
        return render_template("reset_password.html", token=token)

    password = request.form.get("password", "")
    problem = password_problem(password)
    if not problem and password != request.form.get("confirm_password", ""):
        problem = "Passwords do not match."
    if problem:
        flash(problem, "danger")
        return render_template("reset_password.html", token=token), 400

    user.set_password(password)
    user.bump_session_version()  # logs out all sessions & voids this link
    user.failed_logins = 0
    user.locked_until = None
    if user.email and not user.email_verified_at:
        user.email_verified_at = utcnow()  # they proved inbox access
    db.session.commit()
    session.clear()
    flash("Password updated. Please log in.", "success")
    return redirect(url_for("auth.login"))
