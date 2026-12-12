import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel

from . import config, db, gmail_auth
from .pipeline import run_scouts
from .scoring import score_lead
from .scouts import SCOUTS

STATUSES = {"new", "contacted", "qualified", "won", "lost", "ignored"}


async def _loop():
    while True:
        await asyncio.sleep(config.INTERVAL_MIN * 60)
        await asyncio.to_thread(run_scouts)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(_loop()) if config.INTERVAL_MIN > 0 else None
    yield
    if task:
        task.cancel()

app = FastAPI(title="NeoForge Scouting Platform", lifespan=lifespan)


class ManualLead(BaseModel):
    title: str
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
    fp = db.fingerprint(l.url, l.title, l.company)
    con = db.connect()
    cur = con.execute(
        "INSERT OR IGNORE INTO leads(fingerprint,source,title,company,url,snippet,category,"
        "market,contact,score,reasons) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (fp, l.source, l.title, l.company, l.url, l.snippet, l.category, l.market,
         l.contact, score, json.dumps(reasons)))
    con.commit()
    con.close()
    if not cur.rowcount:
        raise HTTPException(409, "Duplicate lead")
    return {"score": score, "reasons": reasons}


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
async def run(req: RunRequest | None = None):
    req = req or RunRequest()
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
