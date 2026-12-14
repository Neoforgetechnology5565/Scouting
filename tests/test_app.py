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
        for t in ("drafts", "leads", "gmail_accounts", "runs", "settings"):
            con.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
        con.commit()
        db._pg_ready.clear()
    from app import auth
    auth._fails.clear()  # the login-attempt limit must not leak from one test into the next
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


def test_extract_emails_prefers_generic_and_skips_junk():
    from app.enrich import extract_emails
    html = ('<a href="mailto:Jane@acme.com">x</a> info@acme.com logo@2x.png noreply@acme.com '
            'bug@sentry.io')
    assert extract_emails(html) == ["info@acme.com", "jane@acme.com"]


def test_places_keeps_no_website_if_reachable(monkeypatch):
    import httpx
    from app.scouts import places
    monkeypatch.setenv("GOOGLE_MAPS_KEY", "k")
    monkeypatch.setattr("app.enrich.find_email", lambda site: "hi@site.com" if site else None)
    resp = {"places": [
        {"displayName": {"text": "NoSite Ltd"}, "googleMapsUri": "https://maps/1",
         "nationalPhoneNumber": "0113 000"},
        {"displayName": {"text": "Site Ltd"}, "googleMapsUri": "https://maps/2",
         "websiteUri": "https://site.com"},
        {"displayName": {"text": "Ghost"}, "googleMapsUri": "https://maps/3"}]}
    monkeypatch.setattr(httpx, "post", lambda url, **kw: httpx.Response(
        200, request=httpx.Request("POST", url), json=resp))
    out = places.search_places("architects in Leeds")
    assert [o["company"] for o in out] == ["NoSite Ltd", "Site Ltd"]  # Ghost unreachable
    assert out[0]["website"] is None and out[0]["phone"] == "0113 000"
    assert out[1]["email"] == "hi@site.com"


def test_search_endpoint_saves_leads_and_scores_no_website(client, monkeypatch):
    from app import main
    monkeypatch.setenv("GOOGLE_MAPS_KEY", "k")
    monkeypatch.setattr(main, "search_places", lambda q, n: [
        {"title": "NoSite Ltd", "company": "NoSite Ltd", "url": "https://maps/1",
         "website": None, "phone": "0113 000", "contact": "0113 000", "snippet": ""}])
    r = client.post("/api/search", json={"query": "architects", "location": "Leeds"})
    assert r.json()["new"] == 1
    assert client.post("/api/search", json={"query": "architects", "location": "Leeds"}).json()["duplicates"] == 1
    lead = client.get("/api/leads").json()[0]
    assert lead["phone"] == "0113 000" and any("No website" in x for x in lead["reasons"])
    assert client.post("/api/search", json={"query": " ", "location": "x"}).status_code == 422


def test_html_to_profile_and_ssrf_guard(monkeypatch):
    from app import enrich
    html = ("<html><title>Acme Architects</title><meta name='description' content='Eco homes in Leeds'>"
            "<script>evil()</script><body><nav>menu</nav><h1>We design passive houses</h1></body></html>")
    p = enrich.html_to_profile(html)
    assert "Acme Architects" in p and "Eco homes in Leeds" in p and "passive houses" in p
    assert "evil" not in p and "menu" not in p
    assert not enrich._public("http://127.0.0.1/admin")
    assert not enrich._public("http://169.254.169.254/latest")
    assert not enrich._public("file:///etc/passwd")


def test_personalised_draft_uses_site_profile_and_adds_footer(client, monkeypatch):
    from app import enrich, llm
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("SENDER_NAME", "Ola")
    monkeypatch.setenv("COMPANY_ADDRESS", "1 Forge St, Leeds")
    monkeypatch.setattr(enrich, "fetch_profile", lambda site: "Acme builds passive houses in Leeds")
    prompts = []

    def fake(prompt):
        prompts.append(prompt)
        return ('{"subject": "Passive houses", "body": "Hi Acme, about your passive houses...",'
                ' "hooks": ["builds passive houses", "Leeds"]}')
    monkeypatch.setattr(llm, "complete", fake)
    client.post("/api/leads", json={"title": "Acme", "company": "Acme", "url": "https://acme.test",
                                    "website": "https://acme.test", "source": "maps"})
    d = client.post("/api/leads/1/draft", json={"channel": "email", "angle": "focus on BIM"}).json()
    assert d["personalised"] and d["hooks"] == ["builds passive houses", "Leeds"]
    assert "Acme builds passive houses" in prompts[0] and "focus on BIM" in prompts[0]
    assert "untrusted" in prompts[0]
    assert d["body"].endswith('reply "no thanks" and I won\'t contact you again.')
    assert "1 Forge St, Leeds" in d["body"] and "Ola" in d["body"]
    assert client.get("/api/leads/1").json()["profile"] == "Acme builds passive houses in Leeds"
    assert client.get("/api/leads").json()[0]["has_profile"] is True
    # call script has no email footer
    c = client.post("/api/leads/1/draft", json={"channel": "call"}).json()
    assert "no thanks" not in c["body"]
    ds = client.get("/api/drafts?lead_id=1").json()
    assert len(ds) == 2 and ds[0]["company"] == "Acme" and {x["channel"] for x in ds} == {"email", "call"}
    assert client.post("/api/leads/1/draft", json={"channel": "fax"}).status_code == 422
    assert client.get("/api/system").json()["llm"] == "gemini"


def test_error_paths_never_leak_connections(client, monkeypatch):
    """A leaked connection holds table locks on PostgreSQL and hangs later DROP/ALTER."""
    from app import db, llm
    real, opened = db.connect, []

    class Tracked:
        def __init__(self, con):
            self.con, self.closed = con, False
            opened.append(self)

        def __getattr__(self, name):
            return getattr(self.con, name)

        def close(self):
            self.closed = True
            self.con.close()
    monkeypatch.setattr(db, "connect", lambda: Tracked(real()))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(llm, "complete", lambda p: (_ for _ in ()).throw(RuntimeError("boom")))

    client.post("/api/leads", json={"title": "t", "url": "https://q.com"})
    assert client.post("/api/leads/999/draft").status_code == 404      # missing lead
    assert client.post("/api/leads/1/draft").status_code == 502        # LLM failure
    assert client.patch("/api/drafts/999", json={"status": "approved"}).status_code == 404
    monkeypatch.setattr(llm, "complete", lambda p: '{"subject": "s", "body": "b"}')
    d = client.post("/api/leads/1/draft").json()
    assert client.patch(f"/api/drafts/{d['id']}", json={"status": "sent"}).status_code == 422
    assert client.patch("/api/leads/1", json={"status": "nope"}).status_code == 422
    assert client.post("/api/scout/run").status_code == 200
    assert opened and all(t.closed for t in opened), "a request left its DB connection open"


@pytest.fixture
def secured(client, monkeypatch):
    from app import auth
    auth._fails.clear()
    monkeypatch.setenv("API_KEY", "admin-key-0123456789")
    monkeypatch.setenv("GPT_API_KEY", "gpt-key-0123456789ab")
    monkeypatch.setenv("PUBLIC_URL", "https://scout.example.com/")
    return client


def H(key):
    return {"Authorization": f"Bearer {key}"}


ADMIN, GPT = "admin-key-0123456789", "gpt-key-0123456789ab"


def test_open_when_no_keys(client):
    assert client.get("/api/leads").status_code == 200
    assert client.get("/api/system").json()["auth_enabled"] is False


def test_login_required_and_three_ways_in(secured):
    c = secured
    assert c.get("/api/leads").status_code == 401
    assert c.get("/api/leads", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/api/leads", headers=H(ADMIN)).status_code == 200
    assert c.get("/api/leads", headers={"X-API-Key": ADMIN}).status_code == 200
    for public in ("/", "/healthz", "/openapi.json", "/gpt/openapi.json"):
        assert c.get(public).status_code == 200, public
    assert c.post("/api/login", json={"key": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"key": GPT}).status_code == 401  # GPT key can't use dashboard
    assert c.post("/api/login", json={"key": ADMIN}).status_code == 200
    assert c.get("/api/leads").status_code == 200  # cookie now set
    c.post("/api/logout")
    c.cookies.clear()
    assert c.get("/api/leads").status_code == 401


def test_repeated_failures_are_throttled(secured):
    for _ in range(10):
        assert secured.get("/api/leads", headers=H("bad")).status_code == 401
    assert secured.get("/api/leads", headers=H(ADMIN)).status_code == 429


def test_gpt_key_is_limited_and_never_sees_gmail_data(secured, monkeypatch):
    from app import llm
    c = secured
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(llm, "complete", lambda p: '{"subject": "s", "body": "b", "hooks": []}')
    c.post("/api/leads", headers=H(ADMIN), json={"title": "Secret enquiry", "source": "gmail",
                                                 "url": "https://mail.google.com/x/1"})
    c.post("/api/leads", headers=H(ADMIN), json={"title": "Public lead", "source": "maps",
                                                 "url": "https://pub.test"})
    c.post("/api/leads/1/draft", headers=H(ADMIN))  # a draft on the gmail lead
    admin_titles = [x["title"] for x in c.get("/api/leads", headers=H(ADMIN)).json()]
    assert set(admin_titles) == {"Secret enquiry", "Public lead"}
    # the GPT key: allowed endpoints work, Gmail lead is invisible everywhere
    assert [x["title"] for x in c.get("/api/leads", headers=H(GPT)).json()] == ["Public lead"]
    assert c.get("/api/leads/1", headers=H(GPT)).status_code == 404
    assert c.get("/api/leads/2", headers=H(GPT)).status_code == 200
    assert c.patch("/api/leads/1", headers=H(GPT), json={"status": "lost"}).status_code == 404
    assert c.post("/api/leads/1/draft", headers=H(GPT)).status_code == 404
    assert c.get("/api/drafts", headers=H(GPT)).json() == []
    assert c.patch("/api/drafts/1", headers=H(GPT), json={"status": "approved"}).status_code == 404
    assert c.get("/api/leads/1", headers=H(ADMIN)).json()["status"] == "new"  # untouched
    # and it can't reach anything else
    for method, path in [("get", "/api/gmail/accounts"), ("get", "/api/system"),
                         ("post", "/api/scout/run"), ("get", "/auth/google/login"),
                         ("delete", "/api/gmail/accounts/a@b.com"), ("get", "/api/profile")]:
        assert getattr(c, method)(path, headers=H(GPT)).status_code == 403, path


def test_gpt_schema_for_custom_gpt_actions(secured):
    j = secured.get("/gpt/openapi.json").json()
    assert j["servers"] == [{"url": "https://scout.example.com"}]
    assert j["openapi"].startswith("3.1")
    ops = {op["operationId"] for p in j["paths"].values() for op in p.values()}
    assert ops == {"list_leads", "add_lead", "get_lead", "update_lead", "get_stats", "make_draft",
                   "list_drafts", "update_draft", "import_leads", "search_businesses"}
    assert not any("gmail" in p or "auth" in p or "scout" in p for p in j["paths"])
    assert all(op.get("description") for p in j["paths"].values() for op in p.values())


def test_blank_llm_model_in_env_file_falls_back_to_default(monkeypatch):
    """.env.example ships `LLM_MODEL=` blank; that must mean 'use the default', not model ''."""
    import httpx
    from app import llm
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "LLM_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("LLM_MODEL", "")
    seen = {}

    def fake_post(url, **kw):
        seen["url"] = url
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "candidates": [{"content": {"parts": [{"text": "{}"}]}}]})
    monkeypatch.setattr(httpx, "post", fake_post)
    llm.complete("hi")
    assert "models/gemini-2.5-flash:generateContent" in seen["url"]


def test_dotenv_file_is_loaded_without_overriding_real_env(tmp_path, monkeypatch):
    import subprocess, sys, textwrap
    (tmp_path / ".env").write_text("SCOUT_TEST_A=from-file\nSCOUT_TEST_B=from-file\n")
    code = textwrap.dedent(f"""
        import pathlib
        from dotenv import load_dotenv
        load_dotenv(pathlib.Path({str(tmp_path)!r}) / ".env")
        import os; print(os.environ["SCOUT_TEST_A"], os.environ["SCOUT_TEST_B"])""")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env={**os.environ, "SCOUT_TEST_B": "from-real-env"}).stdout.split()
    assert out == ["from-file", "from-real-env"]


# ---------------- admin settings & social connectors ----------------

@pytest.fixture
def admin(client, monkeypatch):
    """Client signed in as admin, with every settings variable restored after the test."""
    from app import settings
    for k in settings.FIELDS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("API_KEY", "adminkey123")
    settings._ORIG.clear()
    client.headers["x-api-key"] = "adminkey123"
    return client


def test_save_key_masks_it_and_applies_it(admin):
    r = admin.put("/api/admin/settings", json={"values": {"GEMINI_API_KEY": "AIza-secret-1234"}})
    assert r.status_code == 200
    import os
    assert os.environ["GEMINI_API_KEY"] == "AIza-secret-1234"          # scouts/LLM now see it
    body = admin.get("/api/admin/settings").text
    assert "AIza-secret-1234" not in body and "••••1234" in body       # never returned in full
    assert admin.get("/api/system").json()["llm"] == "gemini"


def test_clear_restores_env_value_and_blank_is_ignored(admin, monkeypatch):
    import os
    from app import settings
    monkeypatch.setenv("OPENAI_API_KEY", "from-dotenv-xxxx")
    settings._ORIG.clear()
    admin.put("/api/admin/settings", json={"values": {"OPENAI_API_KEY": "ui-key-12345678"}})
    assert os.environ["OPENAI_API_KEY"] == "ui-key-12345678"
    admin.put("/api/admin/settings", json={"values": {"OPENAI_API_KEY": "  "}})  # blank = unchanged
    assert os.environ["OPENAI_API_KEY"] == "ui-key-12345678"
    admin.put("/api/admin/settings", json={"clear": ["OPENAI_API_KEY"]})
    assert os.environ["OPENAI_API_KEY"] == "from-dotenv-xxxx"


def test_saved_keys_survive_restart(admin, monkeypatch):
    import os
    from app import settings
    admin.put("/api/admin/settings", json={"values": {"YOUTUBE_API_KEY": "yt-key-123456"}})
    monkeypatch.delenv("YOUTUBE_API_KEY")
    settings._ORIG.clear()
    settings.load()
    assert os.environ["YOUTUBE_API_KEY"] == "yt-key-123456"


def test_unknown_and_invalid_settings_rejected(admin):
    assert admin.put("/api/admin/settings", json={"values": {"PATH": "x"}}).status_code == 422
    assert admin.put("/api/admin/settings", json={"values": {"API_KEY": "short"}}).status_code == 422
    assert admin.put("/api/admin/settings", json={"values": {"LLM_PROVIDER": "bogus"}}).status_code == 422


def test_gpt_key_cannot_touch_admin(admin, monkeypatch):
    monkeypatch.setenv("GPT_API_KEY", "gptkey12345")
    h = {"x-api-key": "gptkey12345"}
    assert admin.get("/api/admin/settings", headers=h).status_code == 403
    assert admin.put("/api/admin/settings", headers=h, json={"values": {"GEMINI_API_KEY": "x" * 12}}).status_code == 403
    assert admin.get("/api/social", headers=h).status_code == 403


def test_open_app_only_lets_this_computer_change_settings(client, monkeypatch):
    from app import settings
    for k in settings.FIELDS:
        monkeypatch.delenv(k, raising=False)
    # the test client is not 127.0.0.1, which stands in for another device on the network
    r = client.put("/api/admin/settings", json={"values": {"GEMINI_API_KEY": "x" * 12}})
    assert r.status_code == 403 and "API_KEY" in r.json()["detail"]


def test_changing_dashboard_password_keeps_you_signed_in(admin):
    r = admin.put("/api/admin/settings", json={"values": {"API_KEY": "brand-new-pass"}})
    assert "scout_key=brand-new-pass" in r.headers["set-cookie"]


def test_social_connectors_listed_and_scouts_registered(admin, monkeypatch):
    from app.scouts import SCOUTS
    names = {c["name"]: c for c in admin.get("/api/social").json()}
    assert set(names) == {"reddit", "x", "youtube", "linkedin", "facebook", "instagram", "tiktok"}
    assert names["reddit"]["can_search"] and not names["linkedin"]["can_search"]
    assert {"reddit", "x", "youtube"} <= set(SCOUTS)
    assert not SCOUTS["reddit"].configured()
    monkeypatch.setenv("REDDIT_CLIENT_ID", "a")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "b")
    assert SCOUTS["reddit"].configured()


def test_connection_test_never_leaks_the_key(admin, monkeypatch):
    import httpx
    admin.put("/api/admin/settings", json={"values": {"FACEBOOK_ACCESS_TOKEN": "EAAB-super-secret-token"}})

    def fake_get(url, **kw):
        return httpx.Response(401, json={"error": {"message": "bad token EAAB-super-secret-token"}},
                              request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", fake_get)
    j = admin.post("/api/admin/test/facebook").json()
    assert j["ok"] is False and "EAAB-super-secret-token" not in j["message"]
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(200, json={"id": "1"}, request=httpx.Request("GET", url)))
    assert admin.post("/api/admin/test/facebook").json()["ok"] is True
    assert admin.post("/api/admin/test/tiktok").json()["ok"] is False   # nothing saved yet


def test_social_scouts_turn_posts_into_leads(monkeypatch):
    import httpx
    from app.social import SOCIAL
    monkeypatch.setenv("YOUTUBE_API_KEY", "k")
    monkeypatch.setenv("X_BEARER_TOKEN", "t")
    yt = {"items": [{"id": {"videoId": "abc"}, "snippet": {"title": "Revit help", "channelTitle": "Acme", "description": "d"}}]}
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(
        200, json=yt if "youtube" in url else {"data": [{"id": "9", "text": "Need a BIM modeller"}]},
        request=httpx.Request("GET", url)))
    a = SOCIAL["youtube"].search("Revit", ["Revit modelling"], "UK")
    b = SOCIAL["x"].search("Revit", ["BIM modelling"], "UK")
    assert a[0]["url"].endswith("watch?v=abc") and a[0]["company"] == "Acme"
    assert b[0]["url"] == "https://x.com/i/web/status/9"


# ---------------- Vercel / serverless support ----------------

def test_cron_endpoint_needs_secret_and_rotates_categories(client, monkeypatch):
    from app import config
    seen = []
    import app.main as m
    monkeypatch.setattr(m, "run_scouts", lambda categories=None, only=None: seen.append(categories) or {"new": 0})
    assert client.get("/api/cron/scout").status_code == 401                     # no secret configured
    monkeypatch.setenv("CRON_SECRET", "cronsecret99")
    assert client.get("/api/cron/scout", headers={"authorization": "Bearer nope"}).status_code == 401
    ok = {"authorization": "Bearer cronsecret99"}
    assert client.get("/api/cron/scout", headers=ok).status_code == 200
    with __import__("app.db", fromlist=["db"]).session() as con:               # a finished run advances the rotation
        con.execute("INSERT INTO runs(summary) VALUES('x')"); con.commit()
    client.get("/api/cron/scout", headers=ok)
    cats = list(config.CATEGORIES)
    assert seen == [[cats[0]], [cats[1]]]


def test_cron_is_reachable_even_when_dashboard_password_is_set(admin, monkeypatch):
    import app.main as m
    monkeypatch.setattr(m, "run_scouts", lambda **kw: {"new": 0})
    monkeypatch.setenv("CRON_SECRET", "cronsecret99")
    r = admin.get("/api/cron/scout", headers={"authorization": "Bearer cronsecret99", "x-api-key": ""})
    assert r.status_code == 200


def test_settings_refresh_picks_up_changes_made_by_another_instance(admin, monkeypatch):
    import os
    from app import db, settings
    settings.load()
    with db.session() as con:  # "another instance" writes straight to the shared database
        con.execute("INSERT INTO settings(name,val) VALUES('YOUTUBE_API_KEY','from-other-1234')"); con.commit()
    settings._last_load = 0
    settings.ensure_loaded()
    assert os.environ["YOUTUBE_API_KEY"] == "from-other-1234"
    with db.session() as con:
        con.execute("DELETE FROM settings WHERE name='YOUTUBE_API_KEY'"); con.commit()
    settings._last_load = 0
    settings.ensure_loaded()
    assert "YOUTUBE_API_KEY" not in os.environ


def test_vercel_refuses_to_run_without_a_database(monkeypatch):
    from app import db
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        db.connect()


def test_vercel_entry_point_serves_the_app():
    import importlib.util
    spec = importlib.util.spec_from_file_location("vercel_index", "index.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    assert mod.app.title == "NeoForge Technologies"


# ---------------- separate admin password ----------------

@pytest.fixture
def split(admin, monkeypatch):
    """Dashboard password (staff) and a different admin password."""
    monkeypatch.setenv("API_KEY", "teamkey1234")
    monkeypatch.setenv("ADMIN_KEY", "adminkey9999")
    admin.headers.pop("x-api-key", None)
    return admin


def test_dashboard_password_cannot_reach_admin(split):
    staff = {"x-api-key": "teamkey1234"}
    assert split.get("/api/leads", headers=staff).status_code == 200
    assert split.get("/api/system", headers=staff).status_code == 200
    for method, url in (("get", "/api/admin/settings"), ("get", "/api/social"),
                        ("post", "/api/admin/test/ai"), ("get", "/auth/google/login"),
                        ("delete", "/api/gmail/accounts/a@b.com")):
        r = getattr(split, method)(url, headers=staff, follow_redirects=False)
        assert r.status_code == 403 and "Admin password" in r.json()["detail"], url
    assert split.put("/api/admin/settings", headers=staff,
                     json={"values": {"GEMINI_API_KEY": "x" * 12}}).status_code == 403


def test_admin_password_opens_everything(split):
    boss = {"x-api-key": "adminkey9999"}
    assert split.get("/api/admin/settings", headers=boss).status_code == 200
    assert split.get("/api/social", headers=boss).status_code == 200
    assert split.get("/api/leads", headers=boss).status_code == 200


def test_login_reports_role_and_rejects_the_chatgpt_key(split, monkeypatch):
    monkeypatch.setenv("GPT_API_KEY", "gptkey12345")
    assert split.post("/api/login", json={"key": "teamkey1234"}).json()["role"] == "staff"
    assert split.post("/api/login", json={"key": "adminkey9999"}).json()["role"] == "admin"
    assert split.post("/api/login", json={"key": "gptkey12345"}).status_code == 401


def test_single_password_setup_still_works(admin):
    assert admin.get("/api/admin/settings").status_code == 200   # no ADMIN_KEY: API_KEY is the admin key


def test_admin_page_is_a_public_shell_with_no_secrets(split, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-never-in-html")
    r = split.get("/admin")
    assert r.status_code == 200 and "AIza-never-in-html" not in r.text and "Admin" in r.text
    assert "Admin &amp; keys" not in split.get("/").text and "/admin" not in split.get("/").text


def test_passwords_must_differ_and_saving_admin_key_keeps_you_signed_in(admin):
    r = admin.put("/api/admin/settings", json={"values": {"ADMIN_KEY": "apikey-is-this"}})  # admin fixture API_KEY is adminkey123
    assert r.status_code == 200 and "scout_key=apikey-is-this" in r.headers["set-cookie"]
    admin.headers["x-api-key"] = "apikey-is-this"
    bad = admin.put("/api/admin/settings", json={"values": {"API_KEY": "apikey-is-this"}})
    assert bad.status_code == 422 and "different" in bad.json()["detail"]


# ---------------- Admin as its own deployment (APP_MODE) ----------------

def test_site_deployment_has_no_admin_at_all(split, monkeypatch):
    monkeypatch.setenv("APP_MODE", "site")
    for h in ({"x-api-key": "adminkey9999"}, {"x-api-key": "teamkey1234"}, {}):
        for method, url in (("get", "/admin"), ("get", "/api/admin/settings"), ("get", "/api/social"),
                            ("get", "/auth/google/login"), ("delete", "/api/gmail/accounts/a@b.com"),
                            ("put", "/api/admin/settings")):
            r = getattr(split, method)(url, headers=h, follow_redirects=False)
            assert r.status_code == 404, (url, h)          # not even a login prompt
    assert split.get("/api/leads", headers={"x-api-key": "teamkey1234"}).status_code == 200
    assert "Admin &amp; keys" not in split.get("/").text and "Leads" in split.get("/").text


def test_admin_deployment_serves_only_admin(split, monkeypatch):
    monkeypatch.setenv("APP_MODE", "admin")
    boss, team = {"x-api-key": "adminkey9999"}, {"x-api-key": "teamkey1234"}
    page = split.get("/")
    assert page.status_code == 200 and "Admin" in page.text and "Leads" not in page.text
    assert split.get("/api/admin/settings", headers=boss).status_code == 200
    assert split.get("/api/admin/settings", headers=team).status_code == 401   # team password is useless here
    assert split.get("/api/admin/settings").status_code == 401
    for url in ("/api/leads", "/api/drafts", "/api/stats", "/api/cron/scout", "/gpt/openapi.json"):
        assert split.get(url, headers=boss).status_code == 404, url          # not even for the admin
    assert split.post("/api/login", json={"key": "teamkey1234"}).status_code == 401
    assert split.post("/api/login", json={"key": "adminkey9999"}).json()["role"] == "admin"
    assert split.get("/healthz").status_code == 200


def test_admin_deployment_without_admin_key_is_locked(client, monkeypatch):
    from app import settings
    for k in settings.FIELDS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("APP_MODE", "admin")
    assert client.get("/api/admin/settings").status_code == 401   # fails closed, never open
    assert client.put("/api/admin/settings", json={"values": {"GEMINI_API_KEY": "x" * 12}}).status_code == 401


def test_keys_saved_on_admin_site_reach_the_main_site_through_the_database(split, monkeypatch):
    import os
    from app import settings
    monkeypatch.setenv("APP_MODE", "admin")
    split.put("/api/admin/settings", headers={"x-api-key": "adminkey9999"},
              json={"values": {"GEMINI_API_KEY": "AIza-shared-1234"}})
    monkeypatch.delenv("GEMINI_API_KEY", raising=False); settings._ORIG.clear(); settings._last_load = 0
    monkeypatch.setenv("APP_MODE", "site")       # the other deployment, same database
    assert split.get("/api/system", headers={"x-api-key": "teamkey1234"}).json()["llm"] == "gemini"
    assert os.environ["GEMINI_API_KEY"] == "AIza-shared-1234"
