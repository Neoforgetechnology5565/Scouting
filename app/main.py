import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager

from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import auth, config, db, enrich, gmail_auth, llm, settings
from .social import SOCIAL
from .pipeline import qualify_pending, run_scouts
from .scoring import score_lead
from .scouts import SCOUTS
from .scouts.places import PlacesScout, search_places

log = logging.getLogger("scouting")
STATUSES = {"new", "contacted", "qualified", "won", "lost", "ignored"}


def celery_enabled() -> bool:
    return bool(os.getenv("REDIS_URL"))


async def _loop():
    while True:
        await asyncio.sleep(config.INTERVAL_MIN * 60)
        await asyncio.to_thread(run_scouts)


@asynccontextmanager
async def lifespan(app):
    try:
        settings.load()  # keys saved on the Admin page
    except Exception:
        log.exception("could not load saved settings")
    task = (asyncio.create_task(_loop())
            if config.INTERVAL_MIN > 0 and not celery_enabled() else None)  # Celery beat otherwise
    yield
    if task:
        task.cancel()

app = FastAPI(title="NeoForge Technologies", lifespan=lifespan,
              generate_unique_id_function=lambda route: route.name)


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if auth.not_served(request.method, path):
        return JSONResponse({"detail": "Not found"}, 404)
    if path != "/healthz":
        await asyncio.to_thread(settings.ensure_loaded)  # keys saved on the Admin page, shared across instances
    if not auth.enabled() or auth.is_public(path):
        return await call_next(request)
    ip = auth.client_ip(request)
    if auth.blocked(ip):
        return JSONResponse({"detail": "Too many failed attempts; wait a minute"}, 429)
    role = auth.role_for(auth.extract(request.headers, request.cookies))
    if not role:
        auth.record_failure(ip)
        return JSONResponse({"detail": "Missing or wrong API key"}, 401)
    if role == "gpt" and not auth.gpt_allowed(request.method, path):
        return JSONResponse({"detail": "This key is not allowed to do that"}, 403)
    if role == "staff" and auth.staff_blocked(request.method, path):
        return JSONResponse({"detail": "Admin password required"}, 403)
    tok = auth.role_var.set(role)
    try:
        return await call_next(request)
    finally:
        auth.role_var.reset(tok)


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


class Login(BaseModel):
    key: str


@app.post("/api/login", include_in_schema=False)
def login(body: Login, request: Request):
    ip = auth.client_ip(request)
    if auth.blocked(ip):
        raise HTTPException(429, "Too many failed attempts; wait a minute")
    role = auth.role_for(body.key)
    if role not in ("admin", "staff"):
        auth.record_failure(ip)
        raise HTTPException(401, "Wrong key")
    resp = JSONResponse({"ok": True, "role": role})
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    resp.set_cookie(auth.COOKIE, body.key, httponly=True, samesite="lax", secure=secure,
                    max_age=30 * 86400)
    return resp


@app.post("/api/logout", include_in_schema=False)
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


class ManualLead(BaseModel):
    title: str
    phone: str | None = None
    email: str | None = None
    website: str | None = None
    source: str = "manual"
    url: str | None = None
    company: str | None = None
    snippet: str = ""
    contact: str | None = None
    category: str | None = None
    market: str | None = None


class Update(BaseModel):
    status: str | None = None
    notes: str | None = None


class RunRequest(BaseModel):
    scouts: list[str] | None = None
    categories: list[str] | None = None


@app.get("/")
def index():
    page = "admin.html" if auth.mode() == "admin" else "index.html"
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", page))


@app.get("/admin", include_in_schema=False)
def admin_page():
    """Admin shell. It holds no data: everything it shows comes from admin-only endpoints."""
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "admin.html"))


@app.get("/api/leads")
def list_leads(min_score: int = 0, status: str | None = None, source: str | None = None):
    """List saved leads, best score first. Filter by minimum score (0-100), status or source."""
    q, args = "SELECT * FROM leads WHERE score>=?", [min_score]
    if auth.hide_private():
        q += " AND source!='gmail'"
    for col, val in (("status", status), ("source", source)):
        if val:
            q += f" AND {col}=?"
            args.append(val)
    con = db.connect()
    rows = [db.row_to_dict(r) for r in con.execute(q + " ORDER BY score DESC, id DESC", args)]
    con.close()
    return rows


@app.post("/api/leads", status_code=201)
def add_lead(l: ManualLead):
    """Save one lead you found yourself (title is required; add url, company, phone, email)."""
    d = l.model_dump()
    score, reasons = score_lead(d)
    con = db.connect()
    saved = db.insert_lead(con, d, score, reasons)
    con.commit()
    con.close()
    if not saved:
        raise HTTPException(409, "Duplicate lead")
    return {"score": score, "reasons": reasons}


@app.get("/api/leads/{lead_id}")
def get_lead(lead_id: int):
    """One lead in full: contact details, score and reasons, and what their website says."""
    con = db.connect()
    row = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    con.close()
    if not row or (auth.hide_private() and row["source"] == "gmail"):
        raise HTTPException(404)
    d = db.row_to_dict(row)
    d["profile"] = row["profile"]
    return d


@app.patch("/api/leads/{lead_id}")
def update_lead(lead_id: int, u: Update):
    """Change a lead's status (new, contacted, qualified, won, lost, ignored) or its notes."""
    if u.status and u.status not in STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(STATUSES)}")
    with db.session() as con:
        row = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
        if not row or (auth.hide_private() and row["source"] == "gmail"):
            raise HTTPException(404)
        if u.status:
            con.execute("UPDATE leads SET status=? WHERE id=?", (u.status, lead_id))
        if u.notes is not None:
            con.execute("UPDATE leads SET notes=? WHERE id=?", (u.notes, lead_id))
        con.commit()
        return db.row_to_dict(con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone())


@app.post("/api/scout/run")
async def run_scouts_now(req: RunRequest | None = None, background: bool = False):
    req = req or RunRequest()
    if background:
        if not celery_enabled():
            raise HTTPException(503, "Set REDIS_URL and start a Celery worker for background runs")
        from .tasks import run_scouts_task
        return {"queued": run_scouts_task.delay(req.scouts, req.categories).id}
    return await asyncio.to_thread(run_scouts, req.scouts, req.categories)


@app.get("/api/scouts")
def scout_status():
    return {n: ("ready" if s.configured() else "needs credentials") for n, s in SCOUTS.items()}


@app.get("/api/profile")
def profile():
    return {"categories": config.CATEGORIES, "markets": config.MARKETS,
            "notify_threshold": config.NOTIFY_THRESHOLD}


@app.get("/api/stats")
def get_stats():
    """Counts: total leads, hot leads (75+), and breakdowns by source and status."""
    con = db.connect()
    d = {"total": con.execute("SELECT COUNT(*) FROM leads").fetchone()[0],
         "hot": con.execute("SELECT COUNT(*) FROM leads WHERE score>=?",
                            (config.NOTIFY_THRESHOLD,)).fetchone()[0],
         "by_source": {r[0]: r[1] for r in con.execute(
             "SELECT source,COUNT(*) FROM leads GROUP BY source")},
         "by_status": {r[0]: r[1] for r in con.execute(
             "SELECT status,COUNT(*) FROM leads GROUP BY status")}}
    con.close()
    return d


@app.get("/auth/google/login")
def google_login():
    if not gmail_auth.oauth_configured():
        raise HTTPException(503, "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET")
    return RedirectResponse(gmail_auth.login_url())


@app.get("/auth/google/callback")
def google_callback(code: str | None = None, state: str = "", error: str | None = None):
    if error or not code:
        raise HTTPException(400, f"Google sign-in failed: {error or 'no code'}")
    if not gmail_auth.consume_state(state):
        raise HTTPException(400, "Invalid or expired state; start again at /auth/google/login")
    try:
        gmail_auth.exchange_code(code)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return RedirectResponse("/")


@app.get("/api/gmail/accounts")
def gmail_accounts():
    return {"accounts": gmail_auth.accounts(), "oauth_configured": gmail_auth.oauth_configured()}


@app.delete("/api/gmail/accounts/{email}")
def gmail_disconnect(email: str):
    if not gmail_auth.disconnect(email):
        raise HTTPException(404)
    return {"disconnected": email}


class DraftUpdate(BaseModel):
    subject: str | None = None
    body: str | None = None
    status: str | None = None


# draft -> approved/rejected (by you) -> sent (you mark it after sending it yourself).
# The platform never sends outreach.
TRANSITIONS = {"draft": {"approved", "rejected"}, "approved": {"sent", "rejected", "draft"},
               "rejected": {"draft"}, "sent": set()}


class DraftRequest(BaseModel):
    channel: Literal["email", "call", "linkedin"] = "email"
    angle: str | None = None  # optional steer from you, e.g. "focus on ANPR"


@app.post("/api/leads/{lead_id}/draft", status_code=201)
def make_draft(lead_id: int, req: DraftRequest | None = None):
    """Write a message for ONE business, using what its website says about it. Channels: email,
    call (phone script) or linkedin. The result is a draft only: nothing is ever sent."""
    req = req or DraftRequest()
    if not llm.enabled():
        raise HTTPException(503, "Set GEMINI_API_KEY, ANTHROPIC_API_KEY or OPENAI_API_KEY")
    with db.session() as con:
        row = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
        if not row or (auth.hide_private() and row["source"] == "gmail"):
            raise HTTPException(404)
        profile = row["profile"]
        if not profile and row["website"]:
            profile = enrich.fetch_profile(row["website"])
            if profile:
                con.execute("UPDATE leads SET profile=? WHERE id=?", (profile, lead_id))
        try:
            d = llm.draft_outreach(db.row_to_dict(row), req.channel, profile, req.angle)
        except Exception as e:
            raise HTTPException(502, f"LLM failed: {e}")
        cur = con.execute(
            "INSERT INTO drafts(lead_id,subject,body,channel,hooks) VALUES(?,?,?,?,?)",
            (lead_id, d["subject"], d["body"], req.channel, json.dumps(d["hooks"])))
        con.commit()
        return {"id": cur.lastrowid, "lead_id": lead_id, "status": "draft",
                "channel": req.channel, "personalised": bool(d["hooks"]), **d}


def _draft_row(r) -> dict:
    d = dict(r)
    d["hooks"] = json.loads(d.get("hooks") or "[]")
    return d


@app.get("/api/drafts")
def list_drafts(status: str | None = None, lead_id: int | None = None):
    """List outreach drafts, newest first. Filter by status (draft, approved, sent, rejected) or lead_id."""
    con = db.connect()
    q = ("SELECT d.*, l.title AS lead_title, l.company AS company FROM drafts d "
         "JOIN leads l ON l.id=d.lead_id WHERE 1=1")
    a = []
    if auth.hide_private():
        q += " AND l.source!='gmail'"
    for col, val in (("d.status", status), ("d.lead_id", lead_id)):
        if val is not None:
            q += f" AND {col}=?"
            a.append(val)
    rows = [_draft_row(r) for r in con.execute(q + " ORDER BY d.id DESC", a)]
    con.close()
    return rows


@app.patch("/api/drafts/{draft_id}")
def update_draft(draft_id: int, u: DraftUpdate):
    """Edit a draft's subject/body, or move it: draft -> approved -> sent, or rejected."""
    with db.session() as con:
        row = con.execute("SELECT d.*, l.source AS lead_source FROM drafts d "
                          "JOIN leads l ON l.id=d.lead_id WHERE d.id=?", (draft_id,)).fetchone()
        if not row or (auth.hide_private() and row["lead_source"] == "gmail"):
            raise HTTPException(404)
        if u.status and u.status != row["status"] and \
                u.status not in TRANSITIONS.get(row["status"], ()):
            raise HTTPException(422, f"Cannot go from {row['status']} to {u.status}")
        if row["status"] in ("approved", "sent") and (u.subject or u.body):
            raise HTTPException(422, "Edit only drafts; set it back to draft first")
        con.execute("UPDATE drafts SET subject=?, body=?, status=? WHERE id=?",
                    (u.subject or row["subject"], u.body or row["body"],
                     u.status or row["status"], draft_id))
        con.commit()
        return _draft_row(con.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone())


@app.post("/api/leads/import")
def import_leads(leads: list[ManualLead]):
    """Bulk-add leads you found by hand (e.g. LinkedIn/Facebook posts). Duplicates are skipped."""
    added = dup = 0
    con = db.connect()
    for l in leads:
        d = l.model_dump()
        score, reasons = score_lead(d)
        ok = db.insert_lead(con, d, score, reasons)
        added, dup = added + ok, dup + (not ok)
    con.commit()
    qualified = qualify_pending(con)
    con.close()
    return {"added": added, "duplicates": dup, "qualified": qualified}


class SearchRequest(BaseModel):
    query: str  # e.g. "architecture firms"
    location: str  # e.g. "Leeds, UK"
    limit: int = 20


@app.post("/api/search")
async def search_businesses(req: SearchRequest):
    """Find businesses of a type in a place (e.g. query "architecture firms", location "Leeds, UK")
    and save the reachable ones (phone, email or website) as leads."""
    if not PlacesScout().configured():
        raise HTTPException(503, "Set GOOGLE_MAPS_KEY to search for businesses")
    if not req.query.strip() or not req.location.strip():
        raise HTTPException(422, "query and location are required")
    try:
        found = await asyncio.to_thread(
            search_places, f"{req.query.strip()} in {req.location.strip()}", req.limit)
    except Exception as e:
        raise HTTPException(502, f"Maps search failed: {e}")
    con = db.connect()
    new = dup = 0
    for lead in found:
        lead.update(source="maps", category=req.query.strip(), market=req.location.strip())
        score, reasons = score_lead(lead)
        ok = db.insert_lead(con, lead, score, reasons)
        new, dup = new + ok, dup + (not ok)
    con.commit()
    qualified = await asyncio.to_thread(qualify_pending, con)
    con.close()
    return {"found": len(found), "new": new, "duplicates": dup, "qualified": qualified}


@app.get("/api/system")
def system():
    snd = llm.sender()
    return {"auth_enabled": auth.enabled(), "gpt_key_set": bool(auth.gpt_key()),
            "admin_key_set": bool(auth.admin_key()), "admin_password_set": bool(auth.admin_pw()),
            "role": auth.role_var.get(), "mode": auth.mode(), "company": snd["company"], "llm": llm.provider() if llm.enabled() else None,
            "gmail": gmail_auth.accounts(), "oauth_configured": gmail_auth.oauth_configured(),
            "maps": PlacesScout().configured(), "sender_ready": bool(snd["name"] and snd["address"]),
            "scouts": {n: s.configured() for n, s in SCOUTS.items()}}


@app.get("/gpt/openapi.json", include_in_schema=False)
def gpt_schema(request: Request):
    """Trimmed OpenAPI schema for a ChatGPT Custom GPT Action: only what the GPT key may call."""
    import copy
    full = copy.deepcopy(app.openapi())
    paths = {}
    for path, ops in full["paths"].items():
        keep = {m: op for m, op in ops.items() if auth.gpt_allowed(m.upper(), _example(path))}
        if keep:
            paths[path] = keep
    base = os.getenv("PUBLIC_URL", "").rstrip("/") or str(request.base_url).rstrip("/")
    return {"openapi": full["openapi"],
            "info": {"title": "NeoForge Technologies Scouting",
                     "description": "Find, qualify and write to potential clients. Drafts only: "
                                    "nothing is ever sent.", "version": "1.0"},
            "servers": [{"url": base}], "paths": paths,
            "components": {"schemas": full.get("components", {}).get("schemas", {})}}


def _example(path: str) -> str:
    """Fill {params} with a number so the allow-list regexes can match a schema path."""
    return re.sub(r"\{[^}]+\}", "1", path)


# ---------- Admin: keys and social connections ----------

class SettingsUpdate(BaseModel):
    values: dict[str, str] = {}
    clear: list[str] = []


def _admin_only(request: Request):
    """Admin pages need the admin key. With no key set the app is open, so only this computer may
    change settings (otherwise anyone on the network could replace your keys)."""
    if auth.role_var.get() == "staff":
        raise HTTPException(403, "Admin password required")
    if auth.role_var.get() != "admin":
        raise HTTPException(403, "Admin only")
    # request.client is the real socket peer: X-Forwarded-For is client-controlled, so it is not trusted here
    if not auth.enabled() and (request.client.host if request.client else "") not in ("127.0.0.1", "::1"):
        raise HTTPException(403, "Set API_KEY in the .env file first, then sign in to use Admin "
                                 "from another device")


@app.get("/api/admin/settings")
def admin_settings(request: Request):
    """Every setting group with its state. Secret values are masked, never returned."""
    _admin_only(request)
    return {"groups": settings.view(), "auth_enabled": auth.enabled()}


@app.put("/api/admin/settings")
def admin_save(body: SettingsUpdate, request: Request):
    """Save or clear settings. Empty values are ignored; list a key under `clear` to remove it."""
    _admin_only(request)
    try:
        changed = settings.save({k: v for k, v in body.values.items() if v.strip()}, body.clear)
    except ValueError as e:
        raise HTTPException(422, str(e))
    resp = JSONResponse({"saved": changed})
    # keep this browser signed in after the password it is signed in with changes
    new = (body.values.get("ADMIN_KEY") or (body.values.get("API_KEY") if not auth.admin_pw() else "") or "").strip()
    if new:
        secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        resp.set_cookie(auth.COOKIE, new, httponly=True, samesite="lax", secure=secure,
                        max_age=30 * 86400)
    return resp


@app.post("/api/admin/test/{group}")
def admin_test(group: str, request: Request):
    """Check that the saved key for a group really works (makes one small request to that service)."""
    _admin_only(request)
    ok, msg = settings.test(group)
    return {"ok": ok, "message": msg}


@app.get("/api/social")
def social_status(request: Request):
    _admin_only(request)
    return [c.info() for c in SOCIAL.values()]


# ---------- Scheduled run for hosts without a background process (Vercel Cron) ----------

@app.get("/api/cron/scout", include_in_schema=False)
def cron_scout(request: Request):
    """Called by the host's scheduler with `Authorization: Bearer $CRON_SECRET`. Each call scouts
    ONE category (round-robin) so a run fits inside a serverless time limit."""
    import secrets
    secret = os.getenv("CRON_SECRET", "")
    got = request.headers.get("authorization", "")
    if not secret or not secrets.compare_digest(got, f"Bearer {secret}"):
        raise HTTPException(401, "Set CRON_SECRET and call with it")
    with db.session() as con:
        n = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    cats = list(config.CATEGORIES)
    return run_scouts(categories=[cats[n % len(cats)]])
