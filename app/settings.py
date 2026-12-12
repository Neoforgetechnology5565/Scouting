"""Settings you can change from the Admin page instead of editing .env.

Values are stored in the database (table `settings`) and applied to the process environment, so
every scout and the AI code read them exactly as they would read a .env value. A value saved here
wins over .env; clearing it goes back to what .env had. Secret values are never sent back to the
browser: only whether they are set and their last four characters.
"""
import os
import time

import httpx

from . import db


def F(key, label, secret=False, help="", choices=None, minlen=0):
    return {"key": key, "label": label, "secret": secret, "help": help,
            "choices": choices, "minlen": minlen}


GROUPS = [
    {"id": "ai", "title": "AI writing", "kind": "core",
     "help": "One key is enough. It qualifies leads and writes the personalised messages.",
     "fields": [F("GEMINI_API_KEY", "Google Gemini key", True, "aistudio.google.com/apikey"),
                F("OPENAI_API_KEY", "OpenAI key", True),
                F("ANTHROPIC_API_KEY", "Anthropic key", True),
                F("LLM_PROVIDER", "Force a provider (optional)", False, choices=["", "gemini", "openai", "anthropic"]),
                F("LLM_MODEL", "Model name (optional)")]},
    {"id": "google", "title": "Google search & maps", "kind": "core",
     "help": "Finds businesses on Google Maps and results on Google Search.",
     "fields": [F("GOOGLE_MAPS_KEY", "Google Maps Platform key (Places API)", True),
                F("GOOGLE_CSE_KEY", "Programmable Search key", True),
                F("GOOGLE_CSE_CX", "Programmable Search engine ID")]},
    {"id": "gmail", "title": "Gmail", "kind": "core",
     "help": "Lets you connect mailboxes (read-only) from the Setup page.",
     "fields": [F("GOOGLE_OAUTH_CLIENT_ID", "OAuth client ID"),
                F("GOOGLE_OAUTH_CLIENT_SECRET", "OAuth client secret", True),
                F("GOOGLE_OAUTH_REDIRECT_URI", "Redirect URI", False, "Must match Google Cloud exactly")]},
    {"id": "sources", "title": "Other lead sources", "kind": "core",
     "fields": [F("TRUSTPILOT_API_KEY", "Trustpilot API key", True),
                F("OPPORTUNITY_FEEDS", "Job / tender RSS feeds", False, "Comma-separated feed URLs")]},
    {"id": "notify", "title": "Notifications", "kind": "core",
     "help": "Telegram message when a lead scores high.",
     "fields": [F("TELEGRAM_BOT_TOKEN", "Telegram bot token", True),
                F("TELEGRAM_CHAT_ID", "Telegram chat ID")]},
    {"id": "sender", "title": "Your business details", "kind": "core",
     "help": "Used in every message signature and opt-out footer.",
     "fields": [F("COMPANY_NAME", "Company name"), F("SENDER_NAME", "Your name"),
                F("COMPANY_WEBSITE", "Website"), F("COMPANY_ADDRESS", "Business address")]},
    {"id": "access", "title": "Access keys", "kind": "core",
     "help": "API_KEY is your dashboard password. GPT_API_KEY is a limited key for ChatGPT.",
     "fields": [F("ADMIN_KEY", "Admin password (ADMIN_KEY)", True, "Only this opens Admin. At least 8 characters", minlen=8),
                F("API_KEY", "Dashboard password (API_KEY)", True, "For your team: no access to keys. At least 8 characters", minlen=8),
                F("GPT_API_KEY", "ChatGPT key (GPT_API_KEY)", True, "At least 8 characters", minlen=8),
                F("PUBLIC_URL", "Public https address (optional)")]},
    {"id": "reddit", "title": "Reddit", "kind": "social",
     "fields": [F("REDDIT_CLIENT_ID", "Client ID"), F("REDDIT_CLIENT_SECRET", "Client secret", True)]},
    {"id": "x", "title": "X (Twitter)", "kind": "social",
     "fields": [F("X_BEARER_TOKEN", "Bearer token", True)]},
    {"id": "youtube", "title": "YouTube", "kind": "social",
     "fields": [F("YOUTUBE_API_KEY", "YouTube Data API key", True)]},
    {"id": "linkedin", "title": "LinkedIn", "kind": "social",
     "fields": [F("LINKEDIN_ACCESS_TOKEN", "Access token", True)]},
    {"id": "facebook", "title": "Facebook", "kind": "social",
     "fields": [F("FACEBOOK_ACCESS_TOKEN", "Page access token", True)]},
    {"id": "instagram", "title": "Instagram", "kind": "social",
     "fields": [F("INSTAGRAM_ACCESS_TOKEN", "Access token", True)]},
    {"id": "tiktok", "title": "TikTok", "kind": "social",
     "fields": [F("TIKTOK_ACCESS_TOKEN", "Access token", True)]},
]
FIELDS = {f["key"]: f for g in GROUPS for f in g["fields"]}
_ORIG: dict[str, str | None] = {}   # what the environment (.env) had before we overrode it
_APPLIED: set[str] = set()          # keys currently overridden from the database
_last_load = 0.0


def _apply(key: str, value: str | None) -> None:
    _ORIG.setdefault(key, os.environ.get(key))
    if value:
        os.environ[key] = value
    elif _ORIG[key] is not None:
        os.environ[key] = _ORIG[key]
    else:
        os.environ.pop(key, None)


def stored() -> dict[str, str]:
    with db.session() as con:
        return {r[0]: r[1] for r in con.execute("SELECT name,val FROM settings")}


def load() -> None:
    """Apply saved values to the environment (call at startup and before each scout run)."""
    global _last_load
    now = stored()
    for k, v in now.items():
        if k in FIELDS:
            _apply(k, v)
            _APPLIED.add(k)
    for k in list(_APPLIED - set(now)):  # removed from the database by another instance
        _apply(k, None)
        _APPLIED.discard(k)
    _last_load = time.monotonic()


def ensure_loaded(max_age: float = 15.0) -> None:
    """Re-read saved settings at most every `max_age` seconds. On serverless hosts several
    instances share one database, so each refreshes from it instead of loading only at startup."""
    if time.monotonic() - _last_load >= max_age:
        try:
            load()
        except Exception:
            globals()["_last_load"] = time.monotonic()  # do not hammer a database that is down


def save(values: dict[str, str], clear: list[str]) -> list[str]:
    for k in [*values, *clear]:
        if k not in FIELDS:
            raise ValueError(f"Unknown setting {k}")
    for k, v in values.items():
        if len(v.strip()) < FIELDS[k]["minlen"]:
            raise ValueError(f"{FIELDS[k]['label']} must be at least {FIELDS[k]['minlen']} characters")
        ch = FIELDS[k]["choices"]
        if ch is not None and v not in ch:
            raise ValueError(f"{FIELDS[k]['label']}: pick one of {', '.join(c or 'auto' for c in ch)}")
    after = {k: (os.getenv(k) or "") for k in ("ADMIN_KEY", "API_KEY", "GPT_API_KEY")}
    for k in after:
        if k in clear:
            after[k] = ""
        if k in values:
            after[k] = values[k].strip()
    used = [v for v in after.values() if v]
    if len(used) != len(set(used)):
        raise ValueError("Admin, dashboard and ChatGPT passwords must all be different")
    with db.session() as con:
        for k in [*values, *clear]:
            con.execute("DELETE FROM settings WHERE name=?", (k,))
        for k, v in values.items():
            if v.strip():
                con.execute("INSERT INTO settings(name,val) VALUES(?,?)", (k, v.strip()))
        con.commit()
    for k in clear:
        _apply(k, None)
        _APPLIED.discard(k)
    for k, v in values.items():
        _apply(k, v.strip() or None)
        if v.strip():
            _APPLIED.add(k)
    return [*values, *clear]


def mask(v: str) -> str:
    return "••••" + v[-4:] if len(v) > 8 else "••••"


def view() -> list[dict]:
    """Every group with each field's state. Secrets are masked; nothing secret leaves the server."""
    db_keys = set(stored())
    out = []
    for g in GROUPS:
        fields = []
        for f in g["fields"]:
            cur = os.getenv(f["key"], "")
            fields.append({**f, "set": bool(cur), "from_ui": f["key"] in db_keys,
                           "value": "" if f["secret"] else cur,
                           "preview": mask(cur) if cur and f["secret"] else ""})
        out.append({k: g[k] for k in ("id", "title", "kind")} | {"help": g.get("help", ""),
                    "fields": fields, "testable": g["id"] in TESTS or g["kind"] == "social"})
    return out


def redact(text: str) -> str:
    for f in FIELDS.values():
        v = os.getenv(f["key"])
        if f["secret"] and v and len(v) > 3:
            text = text.replace(v, "•••")
    return text


def _ai():
    from . import llm
    if not llm.enabled():
        return False, "Add an AI key first"
    llm.complete('Reply with JSON {"ok": true}')
    return True, f"{llm.provider()} answered"


def _maps():
    r = httpx.post("https://places.googleapis.com/v1/places:searchText", timeout=15,
                   headers={"X-Goog-Api-Key": os.environ["GOOGLE_MAPS_KEY"],
                            "X-Goog-FieldMask": "places.id"},
                   json={"textQuery": "cafe", "pageSize": 1})
    return (r.status_code < 300, "Google Maps key works" if r.status_code < 300
            else f"HTTP {r.status_code}: {r.text[:160]}")


def _cse():
    r = httpx.get("https://www.googleapis.com/customsearch/v1", timeout=15, params={
        "key": os.environ["GOOGLE_CSE_KEY"], "cx": os.environ["GOOGLE_CSE_CX"], "q": "test", "num": 1})
    return (r.status_code < 300, "Search works" if r.status_code < 300
            else f"HTTP {r.status_code}: {r.text[:160]}")


def _telegram():
    r = httpx.get(f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/getMe", timeout=15)
    return (r.status_code < 300, "Bot found" if r.status_code < 300 else f"HTTP {r.status_code}")


def _google():
    if os.getenv("GOOGLE_MAPS_KEY"):
        return _maps()
    if os.getenv("GOOGLE_CSE_KEY") and os.getenv("GOOGLE_CSE_CX"):
        return _cse()
    return False, "Add a Maps key or a Search key and engine ID first"


def _need(keys, fn):
    def run():
        if not all(os.getenv(k) for k in keys):
            return False, "Save the key first"
        return fn()
    return run


TESTS = {"ai": _ai, "google": _google, "notify": _need(["TELEGRAM_BOT_TOKEN"], _telegram)}


def test(group_id: str) -> tuple[bool, str]:
    from .social import SOCIAL
    try:
        if group_id in SOCIAL:
            c = SOCIAL[group_id]
            ok, msg = c.test() if c.connected() else (False, "Save the key first")
        elif group_id in TESTS:
            ok, msg = TESTS[group_id]()
        else:
            return False, "Nothing to test for this group"
    except Exception as e:
        ok, msg = False, str(e)[:200]
    return ok, redact(msg)
