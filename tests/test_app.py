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
