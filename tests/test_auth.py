import re
from datetime import timedelta

from app.models.database import db, utcnow
from app.models.user import User
from app.services import tokens
from tests.conftest import make_user, login


def _link_from(outbox, path_prefix):
    body = outbox[-1].get_body(preferencelist=("plain",)).get_content()
    match = re.search(r"https?://[^\s]+" + re.escape(path_prefix) + r"[^\s]+", body)
    assert match, body
    return match.group(0).split("localhost:5000", 1)[1]


def test_register_sends_verification_and_logs_in(client, outbox):
    resp = client.post("/register", data={
        "username": "Bob", "email": "Bob@Example.com", "display_name": "Bob's Club",
        "password": "a long password", "confirm_password": "a long password", "accept_terms": "1",
    })
    assert resp.status_code == 302
    user = User.query.filter_by(username="Bob").one()
    assert user.email == "bob@example.com"
    assert user.issuer_name == "Bob's Club"
    assert not user.email_verified
    assert len(outbox) == 1 and outbox[0]["To"] == "bob@example.com"

    link = _link_from(outbox, "/verify-email/")
    assert client.get(link).status_code == 302
    db.session.refresh(user)
    assert user.email_verified


def test_register_validation_and_case_insensitive_username(client):
    make_user(username="Alice")
    resp = client.post("/register", data={
        "username": "alice", "email": "new@example.com",
        "password": "password123", "confirm_password": "password123", "accept_terms": "1",
    })
    assert resp.status_code == 400
    assert b"already taken" in resp.data

    resp = client.post("/register", data={
        "username": "x", "email": "bad", "password": "short", "confirm_password": "nope",
    })
    assert resp.status_code == 400
    assert User.query.count() == 1


def test_password_too_long_rejected(client):
    long_pw = "é" * 40  # 80 bytes in UTF-8
    resp = client.post("/register", data={
        "username": "carol", "email": "c@example.com",
        "password": long_pw, "confirm_password": long_pw, "accept_terms": "1",
    })
    assert resp.status_code == 400
    assert b"at most 72 bytes" in resp.data


def test_login_with_username_or_email_and_safe_next(client):
    make_user()
    resp = client.post("/login", data={"login": "ALICE@example.com", "password": "password123", "next": "//evil.com"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/dashboard")
    client.post("/logout")
    resp = client.post("/login", data={"login": "alice", "password": "password123", "next": "/account/"})
    assert resp.headers["Location"].endswith("/account/")


def test_passwords_are_not_stripped(client):
    make_user(password=" spaced password ")
    assert login(client, password="spaced password").status_code == 401
    assert login(client, password=" spaced password ").status_code == 302


def test_lockout_after_failures(client, app):
    make_user()
    for _ in range(app.config["LOGIN_MAX_FAILURES"]):
        assert login(client, password="wrong-password").status_code == 401
    # Correct password is refused while locked.
    assert login(client).status_code == 429
    user = User.query.one()
    user.locked_until = utcnow() - timedelta(seconds=1)
    db.session.commit()
    assert login(client).status_code == 302


def test_logout_requires_post(client):
    make_user()
    login(client)
    client.get("/logout")
    assert client.get("/dashboard").status_code == 200  # GET did not log out
    client.post("/logout")
    assert client.get("/dashboard").status_code == 302


def test_password_change_logs_out_other_sessions(app):
    make_user()
    a, b = app.test_client(), app.test_client()
    login(a)
    login(b)
    resp = a.post("/account/password", data={
        "current_password": "password123", "new_password": "brand new pw", "confirm_password": "brand new pw",
    })
    assert resp.status_code == 302
    assert a.get("/dashboard").status_code == 200
    assert b.get("/dashboard").status_code == 302


def test_password_reset_flow_is_single_use(client, outbox):
    make_user()
    resp = client.post("/forgot-password", data={"email": "alice@example.com"})
    assert resp.status_code == 302
    link = _link_from(outbox, "/reset-password/")

    resp = client.post(link, data={"password": "new password 1", "confirm_password": "new password 1"})
    assert resp.status_code == 302
    assert login(client, password="new password 1").status_code == 302
    client.post("/logout")

    # Same link cannot be reused.
    resp = client.post(link, data={"password": "another one 2", "confirm_password": "another one 2"})
    assert resp.status_code == 302 and "/forgot-password" in resp.headers["Location"]


def test_forgot_password_does_not_reveal_accounts(client, outbox):
    resp = client.post("/forgot-password", data={"email": "nobody@example.com"}, follow_redirects=True)
    assert b"If an account exists" in resp.data
    assert outbox == []


def test_email_token_invalid_after_email_change(app):
    user = make_user(verified=False)
    token = tokens.make_token(user, "verify-email")
    user.email = "changed@example.com"
    db.session.commit()
    assert tokens.load_token(token, "verify-email", 3600) is None


def test_delete_account_removes_everything(client):
    make_user()
    login(client)
    resp = client.post("/account/delete", data={"password": "password123", "confirm": "DELETE"})
    assert resp.status_code == 302
    assert User.query.count() == 0
    assert client.get("/dashboard").status_code == 302


def test_unverified_user_cannot_upload(client):
    make_user(verified=False)
    login(client)
    resp = client.get("/upload")
    assert resp.status_code == 302 and "/account" in resp.headers["Location"]
