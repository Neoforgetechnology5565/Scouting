import os

import pytest
from fastapi.testclient import TestClient

from app.scouts.opportunities import parse_feed


PG_URL = os.getenv("SCOUT_TEST_PG_URL")


@pytest.fixture(params=["sqlite"] + (["postgres"] if PG_URL else []))
def client(request, tmp_path, monkeypatch):
    from app import config, db
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    if request.param == "postgres":
        monkeypatch.setenv("DATABASE_URL", PG_URL)
        db._pg_ready.clear()
        con = db.connect()
        for t in ("drafts", "leads", "gmail_accounts", "runs"):
            con.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
        con.commit()
        db._pg_ready.clear()
    from app.main import app
    return TestClient(app)


def test_score_and_dedupe(client):
    lead = {"title": "Looking for ANPR developer, urgent", "url": "https://x.com/a/",
            "contact": "a@x.com", "market": "UK", "category": "ANPR"}
    r = client.post("/api/leads", json=lead)
    assert r.status_code == 201 and r.json()["score"] >= 75
    assert client.post("/api/leads", json={**lead, "url": "https://www.x.com/a"}).status_code == 409
    assert len(client.get("/api/leads?min_score=75").json()) == 1


def test_status_update_validation(client):
    client.post("/api/leads", json={"title": "t", "url": "https://y.com"})
    assert client.patch("/api/leads/1", json={"status": "bogus"}).status_code == 422
    assert client.patch("/api/leads/1", json={"status": "contacted"}).json()["status"] == "contacted"


def test_run_skips_unconfigured(client):
    for k in ("GOOGLE_CSE_KEY", "GOOGLE_MAPS_KEY", "TRUSTPILOT_API_KEY",
              "GMAIL_ACCESS_TOKEN", "OPPORTUNITY_FEEDS"):
        os.environ.pop(k, None)
    s = client.post("/api/scout/run").json()
    assert s["new"] == 0 and all("not configured" in v for v in s["scouts"].values())


def test_parse_rss():
    xml = "<rss><channel><item><title>RFP: ANPR</title><link>http://a/b</link><description>d</description></item></channel></rss>"
    assert parse_feed(xml)[0]["url"] == "http://a/b"


def test_gmail_oauth_flow(client, monkeypatch):
    from app import gmail_auth
    monkeypatch.delenv("GMAIL_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID", raising=False)
    assert client.get("/auth/google/login", follow_redirects=False).status_code == 503
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "sec")
    r = client.get("/auth/google/login", follow_redirects=False)
    assert r.status_code in (302, 307) and "gmail.readonly" in r.headers["location"]
    assert client.get("/auth/google/callback?code=x&state=bad").status_code == 400

    state = r.headers["location"].split("state=")[1].split("&")[0]
    monkeypatch.setattr(gmail_auth, "exchange_code", lambda c: gmail_auth_store("a@b.com"))
    def gmail_auth_store(email):
        from app import db
        con = db.connect()
        con.execute("INSERT INTO gmail_accounts(email,refresh_token) VALUES(?,?)", (email, "rt"))
        con.commit(); con.close()
    assert client.get(f"/auth/google/callback?code=x&state={state}",
                      follow_redirects=False).status_code in (302, 307)
    assert client.get("/api/gmail/accounts").json()["accounts"] == ["a@b.com"]
    assert client.delete("/api/gmail/accounts/a@b.com").status_code == 200
    assert client.get("/api/gmail/accounts").json()["accounts"] == []


def test_llm_qualify_blends_score_and_drafts_need_approval(client, monkeypatch):
    from app import llm
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(llm, "complete", lambda p: (
        '{"ai_score": 90, "summary": "Wants ANPR", "requirements": ["ANPR"]}' if "Assess" in p
        else '{"subject": "Hello", "body": "Hi there"}'))
    r = client.post("/api/leads/import", json=[
        {"title": "Looking for ANPR vendor", "url": "https://l.in/p/1", "source": "linkedin"},
        {"title": "Looking for ANPR vendor", "url": "https://www.l.in/p/1", "source": "linkedin"}])
    assert r.json() == {"added": 1, "duplicates": 1, "qualified": 1}
    lead = client.get("/api/leads").json()[0]
    assert lead["ai_score"] == 90 and lead["requirements"] == ["ANPR"]
    assert lead["score"] == round(0.4 * lead["rule_score"] + 54)

    d = client.post(f"/api/leads/{lead['id']}/draft").json()
    assert d["status"] == "draft"
    assert client.patch(f"/api/drafts/{d['id']}", json={"status": "sent"}).status_code == 422
    assert client.patch(f"/api/drafts/{d['id']}", json={"status": "approved"}).status_code == 200
    assert client.patch(f"/api/drafts/{d['id']}", json={"body": "x"}).status_code == 422
    assert client.patch(f"/api/drafts/{d['id']}", json={"status": "sent"}).json()["status"] == "sent"


def test_llm_failure_keeps_rule_score(client, monkeypatch):
    from app import llm
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(llm, "complete", lambda p: "not json")
    r = client.post("/api/leads/import", json=[{"title": "RFP ANPR", "url": "https://z.com/1"}])
    assert r.json()["qualified"] == 0 and len(client.get("/api/leads").json()) == 1


def test_background_run_needs_redis(client):
    assert client.post("/api/scout/run?background=true").status_code == 503


def test_celery_task_runs_pipeline(client):
    from app.tasks import run_scouts_task
    res = run_scouts_task.apply().get()  # eager, no broker needed
    assert res["new"] == 0 and "scouts" in res


def test_llm_provider_selection_and_gemini_call(monkeypatch):
    import httpx
    from app import llm
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    assert not llm.enabled()
    monkeypatch.setenv("GOOGLE_API_KEY", "g")
    assert llm.provider() == "gemini" and llm.enabled()
    seen = {}

    def fake_post(url, **kw):
        seen.update(url=url, **kw)
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "candidates": [{"content": {"parts": [{"text": '{"ai_score": 70, "summary": "ok"}'}]}}]})
    monkeypatch.setattr(httpx, "post", fake_post)
    q = llm.qualify({"title": "t", "source": "s", "snippet": ""})
    assert q["ai_score"] == 70 and "gemini-2.5-flash:generateContent" in seen["url"]
    assert seen["headers"]["x-goog-api-key"] == "g"
