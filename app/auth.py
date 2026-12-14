"""API-key login. Two roles:

  admin  (ADMIN_KEY)    everything, including the Admin page (keys, Gmail, social connections).
         If ADMIN_KEY is not set, API_KEY is the admin key (single-password setup).
  staff  (API_KEY)      the dashboard only (leads, search, outreach), once ADMIN_KEY is set.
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

PUBLIC = {"/", "/admin", "/healthz", "/openapi.json", "/docs", "/redoc", "/gpt/openapi.json",
          "/api/login", "/api/logout", "/docs/oauth2-redirect", "/api/cron/scout"}

# (method, path regex) the ChatGPT key may call.
GPT_ALLOWED = [
    ("GET", r"/api/leads"), ("POST", r"/api/leads"), ("POST", r"/api/leads/import"),
    ("GET", r"/api/leads/\d+"), ("PATCH", r"/api/leads/\d+"),
    ("POST", r"/api/leads/\d+/draft"),
    ("GET", r"/api/drafts"), ("PATCH", r"/api/drafts/\d+"),
    ("POST", r"/api/search"), ("GET", r"/api/stats"),
]

# Staff (dashboard password) may not call these: they belong to the admin password.
STAFF_BLOCKED = [
    ("*", r"/api/admin/.*"), ("*", r"/api/social"),
    ("*", r"/auth/google/(login|callback)"), ("DELETE", r"/api/gmail/accounts/.*"),
]

_fails: dict[str, deque] = defaultdict(deque)
MAX_FAILS, WINDOW = 10, 60.0


def mode() -> str:
    """APP_MODE: "all" (default: one site), "site" (no Admin at all) or "admin" (Admin only)."""
    m = os.getenv("APP_MODE", "all").strip().lower()
    return m if m in ("site", "admin") else "all"


# What each split deployment serves. Anything else is a 404 there, before any login check.
ADMIN_ONLY_PATHS = [
    ("*", r"/admin"), ("*", r"/api/admin/.*"), ("*", r"/api/social"),
    ("*", r"/auth/google/(login|callback)"), ("*", r"/api/gmail/accounts(/.*)?"),
]
ADMIN_SITE_PATHS = [  # the Admin deployment serves only these
    ("*", r"/"), ("*", r"/healthz"), ("*", r"/api/login"), ("*", r"/api/logout"),
    ("GET", r"/api/system"), *ADMIN_ONLY_PATHS,
]


def not_served(method: str, path: str) -> bool:
    """True if this deployment must answer 404 for the request (APP_MODE split)."""
    path = path.rstrip("/") or "/"
    hit = lambda rules: any(m in ("*", method) and re.fullmatch(p, path) for m, p in rules)
    if mode() == "site":
        return hit(ADMIN_ONLY_PATHS)
    if mode() == "admin":
        return not hit(ADMIN_SITE_PATHS)
    return False


def admin_key() -> str:
    """The dashboard password (API_KEY)."""
    return os.getenv("API_KEY", "")


def admin_pw() -> str:
    """The separate admin password (ADMIN_KEY); empty means API_KEY is also the admin key."""
    return os.getenv("ADMIN_KEY", "")


def gpt_key() -> str:
    return os.getenv("GPT_API_KEY", "")


def enabled() -> bool:
    return bool(admin_key() or gpt_key() or admin_pw()) or mode() == "admin"  # Admin site never runs open


def role_for(token: str | None) -> str | None:
    if not token:
        return None
    if admin_pw() and secrets.compare_digest(token, admin_pw()):
        return "admin"
    if mode() == "admin":
        return None  # only the admin password opens the Admin site
    if admin_key() and secrets.compare_digest(token, admin_key()):
        return "staff" if admin_pw() else "admin"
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


def staff_blocked(method: str, path: str) -> bool:
    path = path.rstrip("/") or "/"
    return any(m in ("*", method) and re.fullmatch(p, path) for m, p in STAFF_BLOCKED)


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
