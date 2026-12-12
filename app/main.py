import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from . import config, db, enrich, gmail_auth, llm
from .pipeline import qualify_pending, run_scouts
from .scoring import score_lead
from .scouts import SCOUTS
from .scouts.places import PlacesScout, search_places

STATUSES = {"new", "contacted", "qualified", "won", "lost", "ignored"}


def celery_enabled() -> bool:
    return bool(os.getenv("REDIS_URL"))


async def _loop():
    while True:
        await asyncio.sleep(config.INTERVAL_MIN * 60)
        await asyncio.to_thread(run_scouts)


@asynccontextmanager
async def lifespan(app):
    task = (asyncio.create_task(_loop())
            if config.INTERVAL_MIN > 0 and not celery_enabled() else None)  # Celery beat otherwise
    yield
    if task:
        task.cancel()

app = FastAPI(title="NeoForge Technologies", lifespan=lifespan)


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
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))


@app.get("/api/leads")
def leads(min_score: int = 0, status: str | None = None, source: str | None = None):
    q, args = "SELECT * FROM leads WHERE score>=?", [min_score]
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
def lead_detail(lead_id: int):
    con = db.connect()
    row = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    con.close()
    if not row:
        raise HTTPException(404)
    d = db.row_to_dict(row)
    d["profile"] = row["profile"]
    return d


@app.patch("/api/leads/{lead_id}")
def update_lead(lead_id: int, u: Update):
    if u.status and u.status not in STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(STATUSES)}")
    con = db.connect()
    if u.status:
        con.execute("UPDATE leads SET status=? WHERE id=?", (u.status, lead_id))
    if u.notes is not None:
        con.execute("UPDATE leads SET notes=? WHERE id=?", (u.notes, lead_id))
    con.commit()
    row = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
    con.close()
    if not row:
        raise HTTPException(404)
    return db.row_to_dict(row)


@app.post("/api/scout/run")
async def run(req: RunRequest | None = None, background: bool = False):
    req = req or RunRequest()
    if background:
        if not celery_enabled():
            raise HTTPException(503, "Set REDIS_URL and start a Celery worker for background runs")
        from .tasks import run_scouts_task
        return {"queued": run_scouts_task.delay(req.scouts, req.categories).id}
    return await asyncio.to_thread(run_scouts, req.scouts, req.categories)


@app.get("/api/scouts")
def scouts():
    return {n: ("ready" if s.configured() else "needs credentials") for n, s in SCOUTS.items()}


@app.get("/api/profile")
def profile():
    return {"categories": config.CATEGORIES, "markets": config.MARKETS,
            "notify_threshold": config.NOTIFY_THRESHOLD}


@app.get("/api/stats")
def stats():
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
    req = req or DraftRequest()
    if not llm.enabled():
        raise HTTPException(503, "Set GEMINI_API_KEY, ANTHROPIC_API_KEY or OPENAI_API_KEY")
    with db.session() as con:
        row = con.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone()
        if not row:
            raise HTTPException(404)
<<<<<<< HEAD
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
=======
        try:
            d = llm.draft_outreach(db.row_to_dict(row))
        except Exception as e:
            raise HTTPException(502, f"LLM failed: {e}")
        cur = con.execute("INSERT INTO drafts(lead_id,subject,body) VALUES(?,?,?)",
                          (lead_id, d["subject"], d["body"]))
        con.commit()
        return {"id": cur.lastrowid, "lead_id": lead_id, "status": "draft", **d}
>>>>>>> origin/main


@app.get("/api/drafts")
def drafts(status: str | None = None, lead_id: int | None = None):
    con = db.connect()
    q = ("SELECT d.*, l.title AS lead_title, l.company AS company FROM drafts d "
         "JOIN leads l ON l.id=d.lead_id WHERE 1=1")
    a = []
    for col, val in (("d.status", status), ("d.lead_id", lead_id)):
        if val is not None:
            q += f" AND {col}=?"
            a.append(val)
    rows = [_draft_row(r) for r in con.execute(q + " ORDER BY d.id DESC", a)]
    con.close()
    return rows


@app.patch("/api/drafts/{draft_id}")
def update_draft(draft_id: int, u: DraftUpdate):
    with db.session() as con:
        row = con.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
        if not row:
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
<<<<<<< HEAD
        return _draft_row(con.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone())
=======
        return dict(con.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone())
>>>>>>> origin/main


@app.post("/api/leads/import")
def import_leads(leads: list[ManualLead]):
    """Bulk-add leads you found by hand (e.g. LinkedIn/Facebook posts)."""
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
    """Find businesses of a type in a place and save the reachable ones as leads."""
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
<<<<<<< HEAD


@app.get("/api/system")
def system():
    snd = llm.sender()
    return {"company": snd["company"], "llm": llm.provider() if llm.enabled() else None,
            "gmail": gmail_auth.accounts(), "oauth_configured": gmail_auth.oauth_configured(),
            "maps": PlacesScout().configured(), "sender_ready": bool(snd["name"] and snd["address"]),
            "scouts": {n: s.configured() for n, s in SCOUTS.items()}}
=======
>>>>>>> origin/main
