"""
routes/account.py — Account settings
=====================================
Profile (display name), email change (re-verification), password
change (logs out other sessions) and account deletion (GDPR-style
erasure of all the user's data and files).
"""

import logging

from flask import Blueprint, render_template, redirect, url_for, flash, request, session, g

from app.models.database import db
from app.models.certificate import CertificateBatch, Certificate
from app.models.user import User, password_problem
from app.routes.auth import EMAIL_RE, send_verification_email
from app.services import storage, quotas
from app.utils.security import login_required, login_user

logger = logging.getLogger(__name__)

account_bp = Blueprint("account", __name__, url_prefix="/account")


@account_bp.route("/")
@login_required
def settings():
    return render_template("account.html", usage=quotas.usage_summary(g.user.id))


@account_bp.route("/profile", methods=["POST"])
@login_required
def update_profile():
    display_name = request.form.get("display_name", "").strip()
    if len(display_name) > 120:
        flash("Display name must be at most 120 characters.", "danger")
    else:
        g.user.display_name = display_name or None
        db.session.commit()
        flash("Profile updated.", "success")
    return redirect(url_for("account.settings"))


@account_bp.route("/email", methods=["POST"])
@login_required
def update_email():
    email = request.form.get("email", "").strip().lower()
    if not g.user.check_password(request.form.get("password", "")):
        flash("Current password is incorrect.", "danger")
    elif not EMAIL_RE.match(email) or len(email) > 254:
        flash("Enter a valid email address.", "danger")
    elif email == g.user.email:
        flash("That is already your email address.", "info")
    elif User.query.filter(User.email == email).first():
        flash("That email address is already in use.", "danger")
    else:
        g.user.email = email
        g.user.email_verified_at = None
        db.session.commit()
        send_verification_email(g.user)
        flash("Email updated. Check your inbox to confirm the new address.", "success")
    return redirect(url_for("account.settings"))


@account_bp.route("/password", methods=["POST"])
@login_required
def update_password():
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    if not g.user.check_password(current):
        flash("Current password is incorrect.", "danger")
        return redirect(url_for("account.settings"))
    problem = password_problem(new)
    if not problem and new != request.form.get("confirm_password", ""):
        problem = "New passwords do not match."
    if problem:
        flash(problem, "danger")
        return redirect(url_for("account.settings"))
    g.user.set_password(new)
    g.user.bump_session_version()
    db.session.commit()
    login_user(g.user)  # keep this session, invalidate all others
    flash("Password changed. Other devices have been logged out.", "success")
    return redirect(url_for("account.settings"))


@account_bp.route("/delete", methods=["POST"])
@login_required
def delete_account():
    user = g.user
    if not user.check_password(request.form.get("password", "")):
        flash("Password is incorrect; your account was not deleted.", "danger")
        return redirect(url_for("account.settings"))
    if request.form.get("confirm", "").strip() != "DELETE":
        flash('Type DELETE to confirm account deletion.', "danger")
        return redirect(url_for("account.settings"))

    user_id = user.id
    storage.remove_tree(storage.user_dir(user_id))
    Certificate.query.filter_by(user_id=user_id).delete(synchronize_session=False)
    CertificateBatch.query.filter_by(user_id=user_id).delete(synchronize_session=False)
    db.session.delete(user)
    db.session.commit()
    session.clear()
    logger.info("Account deleted: id=%s", user_id)
    flash("Your account and all of its data have been deleted.", "info")
    return redirect(url_for("pages.landing"))
