"""API-key login. Two roles:

  admin  (API_KEY)      full dashboard and API, including Gmail.
  gpt    (GPT_API_KEY)  for a ChatGPT Custom GPT: a short allow-list of endpoints, and it never
                        sees anything that came from your Gmail mailboxes.

If neither key is set the app is open (local use only) and the Setup page says so.
"""
import os
import re
import secrets
import time
from collections import defaultdict, deque
from contextvars import ContextVar

COOKIE = "scout_key"
role_var: ContextVar[str] = ContextVar("role", default="admin")

PUBLIC = {"/", "/healthz", "/openapi.json", "/docs", "/redoc", "/gpt/openapi.json",
          "/api/login", "/api/logout", "/docs/oauth2-redirect", "/api/cron/scout"}

# (method, path regex) the ChatGPT key may call.
GPT_ALLOWED = [
    ("GET", r"/api/leads"), ("POST", r"/api/leads"), ("POST", r"/api/leads/import"),
    ("GET", r"/api/leads/\d+"), ("PATCH", r"/api/leads/\d+"),
    ("POST", r"/api/leads/\d+/draft"),
    ("GET", r"/api/drafts"), ("PATCH", r"/api/drafts/\d+"),
    ("POST", r"/api/search"), ("GET", r"/api/stats"),
]

_fails: dict[str, deque] = defaultdict(deque)
MAX_FAILS, WINDOW = 10, 60.0


def admin_key() -> str:
    return os.getenv("API_KEY", "")


def gpt_key() -> str:
    return os.getenv("GPT_API_KEY", "")


def enabled() -> bool:
    return bool(admin_key() or gpt_key())


def role_for(token: str | None) -> str | None:
    if not token:
        return None
    if admin_key() and secrets.compare_digest(token, admin_key()):
        return "admin"
    if gpt_key() and secrets.compare_digest(token, gpt_key()):
        return "gpt"
    return None


def extract(headers, cookies) -> str | None:
    h = headers.get("authorization", "")
    if h.lower().startswith("bearer "):
        return h[7:].strip()
    return headers.get("x-api-key") or cookies.get(COOKIE)


def gpt_allowed(method: str, path: str) -> bool:
    path = path.rstrip("/") or "/"
    return any(m == method and re.fullmatch(p, path) for m, p in GPT_ALLOWED)


def is_public(path: str) -> bool:
    return path in PUBLIC or path.startswith("/static/")


def hide_private() -> bool:
    """True for the ChatGPT role: Gmail-derived leads must stay invisible to it."""
    return role_var.get() == "gpt"


def client_ip(request) -> str:
    if os.getenv("TRUST_PROXY") == "1":
        fwd = request.headers.get("x-forwarded-for", "")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "?"


def blocked(ip: str) -> bool:
    q, now = _fails[ip], time.monotonic()
    while q and now - q[0] > WINDOW:
        q.popleft()
    return len(q) >= MAX_FAILS


def record_failure(ip: str) -> None:
    _fails[ip].append(time.monotonic())
