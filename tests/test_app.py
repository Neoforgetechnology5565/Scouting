import os

import pytest
from fastapi.testclient import TestClient

from app.scouts.opportunities import parse_feed


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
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
