"""Google OAuth for connecting one or more Gmail mailboxes (read-only)."""
import os
import secrets
import time
from urllib.parse import urlencode

import httpx

from . import db

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/userinfo.email"
_states: dict[str, float] = {}  # single-process CSRF states, 10 min TTL


def oauth_configured() -> bool:
    return bool(os.getenv("GOOGLE_OAUTH_CLIENT_ID") and os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"))


def redirect_uri() -> str:
    return os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:8000/auth/google/callback")


def login_url() -> str:
    now = time.time()
    for k in [k for k, t in _states.items() if now - t > 600]:
        del _states[k]
    state = secrets.token_urlsafe(24)
    _states[state] = now
    return AUTH_URL + "?" + urlencode({
        "client_id": os.environ["GOOGLE_OAUTH_CLIENT_ID"], "redirect_uri": redirect_uri(),
        "response_type": "code", "scope": SCOPES, "access_type": "offline",
        "prompt": "consent", "state": state})


def consume_state(state: str) -> bool:
    return _states.pop(state, None) is not None


def exchange_code(code: str) -> str:
    """Trade the auth code for tokens, store the refresh token, return the mailbox address."""
    r = httpx.post(TOKEN_URL, timeout=15, data={
        "code": code, "client_id": os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
        "redirect_uri": redirect_uri(), "grant_type": "authorization_code"})
    r.raise_for_status()
    tok = r.json()
    if not tok.get("refresh_token"):
        raise ValueError("Google returned no refresh token; remove the app at "
                         "myaccount.google.com/permissions and reconnect.")
    email = httpx.get("https://www.googleapis.com/oauth2/v3/userinfo", timeout=15,
                      headers={"Authorization": f"Bearer {tok['access_token']}"}).json()["email"]
    con = db.connect()
    con.execute("INSERT INTO gmail_accounts(email,refresh_token) VALUES(?,?) "
                "ON CONFLICT(email) DO UPDATE SET refresh_token=excluded.refresh_token",
                (email, tok["refresh_token"]))
    con.commit()
    con.close()
    return email


def accounts() -> list[str]:
    con = db.connect()
    rows = [r[0] for r in con.execute("SELECT email FROM gmail_accounts ORDER BY email")]
    con.close()
    return rows


def disconnect(email: str) -> bool:
    con = db.connect()
    n = con.execute("DELETE FROM gmail_accounts WHERE email=?", (email,)).rowcount
    con.commit()
    con.close()
    return bool(n)


def access_token(email: str) -> str:
    con = db.connect()
    row = con.execute("SELECT refresh_token FROM gmail_accounts WHERE email=?", (email,)).fetchone()
    con.close()
    r = httpx.post(TOKEN_URL, timeout=15, data={
        "client_id": os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
        "refresh_token": row["refresh_token"], "grant_type": "refresh_token"})
    r.raise_for_status()
    return r.json()["access_token"]
