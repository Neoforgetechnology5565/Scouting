import os

import httpx

from ..scout_base import Scout

UA = "NeoForgeScouting/1.0 (lead research; official API)"
INTENT = "(looking for OR need OR hiring OR recommend OR quote)"


def _check(resp: httpx.Response, ok_text: str) -> tuple[bool, str]:
    if resp.status_code < 300:
        return True, ok_text
    try:
        j = resp.json()
        detail = j.get("error") or j.get("message") or j.get("detail") or ""
        detail = detail.get("message", detail) if isinstance(detail, dict) else detail
    except Exception:
        detail = ""
    return False, f"HTTP {resp.status_code} {str(detail)[:160]}".strip()


class Connector:
    name = ""
    label = ""
    env: tuple[str, ...] = ()       # credential variables it needs (all must be set)
    note = ""                       # what the platform's official API allows

    def connected(self) -> bool:
        return all(os.getenv(k) for k in self.env)

    def test(self) -> tuple[bool, str]:
        raise NotImplementedError

    def info(self) -> dict:
        return {"name": self.name, "label": self.label, "connected": self.connected(),
                "can_search": isinstance(self, Scout), "note": self.note}


class Reddit(Connector, Scout):
    name, label = "reddit", "Reddit"
    env = ("REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET")
    note = "Searches public posts asking for services (official API)."

    def configured(self):
        return self.connected()

    def _token(self):
        r = httpx.post("https://www.reddit.com/api/v1/access_token", timeout=15,
                       auth=(os.environ["REDDIT_CLIENT_ID"], os.environ["REDDIT_CLIENT_SECRET"]),
                       data={"grant_type": "client_credentials"}, headers={"User-Agent": UA})
        r.raise_for_status()
        tok = r.json().get("access_token")
        if not tok:
            raise RuntimeError("Reddit returned no token")
        return tok

    def test(self):
        try:
            self._token()
            return True, "Connected"
        except Exception as e:
            return False, str(e)[:160]

    def search(self, category, terms, market):
        tok, out = self._token(), []
        for term in terms[:2]:
            r = httpx.get("https://oauth.reddit.com/search", timeout=15, params={
                "q": f'"{term}" {INTENT}', "limit": 10, "sort": "new", "type": "link"},
                headers={"Authorization": f"bearer {tok}", "User-Agent": UA})
            r.raise_for_status()
            for c in r.json().get("data", {}).get("children", []):
                d = c.get("data", {})
                out.append({"title": d.get("title", "")[:200],
                            "url": "https://www.reddit.com" + d.get("permalink", ""),
                            "snippet": (d.get("selftext") or "")[:400]})
        return out


class X(Connector, Scout):
    name, label = "x", "X (Twitter)"
    env = ("X_BEARER_TOKEN",)
    note = "Searches recent public posts (official API; needs an X API plan with search access)."

    def configured(self):
        return self.connected()

    def _get(self, q, n=10):
        return httpx.get("https://api.x.com/2/tweets/search/recent", timeout=15, params={
            "query": q[:480], "max_results": n, "tweet.fields": "author_id"},
            headers={"Authorization": "Bearer " + os.environ["X_BEARER_TOKEN"]})

    def test(self):
        try:
            return _check(self._get('"test" -is:retweet', 10), "Connected")
        except Exception as e:
            return False, str(e)[:160]

    def search(self, category, terms, market):
        out = []
        for term in terms[:2]:
            r = self._get(f'"{term}" {INTENT} -is:retweet lang:en')
            r.raise_for_status()
            for t in r.json().get("data", []):
                out.append({"title": t["text"][:140], "url": f"https://x.com/i/web/status/{t['id']}",
                            "snippet": t["text"][:400]})
        return out


class YouTube(Connector, Scout):
    name, label = "youtube", "YouTube"
    env = ("YOUTUBE_API_KEY",)
    note = "Searches public videos for demand signals (official Data API)."

    def configured(self):
        return self.connected()

    def _get(self, q, n):
        return httpx.get("https://www.googleapis.com/youtube/v3/search", timeout=15, params={
            "part": "snippet", "type": "video", "maxResults": n, "q": q,
            "key": os.environ["YOUTUBE_API_KEY"]})

    def test(self):
        try:
            return _check(self._get("test", 1), "Connected")
        except Exception as e:
            return False, str(e)[:160]

    def search(self, category, terms, market):
        out = []
        for term in terms[:2]:
            r = self._get(f"{term} {market} looking for", 10)
            r.raise_for_status()
            for it in r.json().get("items", []):
                s = it["snippet"]
                out.append({"title": s["title"][:200], "company": s.get("channelTitle"),
                            "url": "https://www.youtube.com/watch?v=" + it["id"]["videoId"],
                            "snippet": s.get("description", "")[:400]})
        return out


class _Manual(Connector):
    """Credential is stored and verified; the platform has no public prospect search."""
    url = ""
    header = True
    param = None
    ok = "Token accepted"

    def test(self):
        tok = os.environ[self.env[0]]
        try:
            if self.header:
                r = httpx.get(self.url, timeout=15, headers={"Authorization": "Bearer " + tok})
            else:
                r = httpx.get(self.url, timeout=15, params={self.param: tok, "fields": "id,name"})
            return _check(r, self.ok)
        except Exception as e:
            return False, str(e)[:160]


class LinkedIn(_Manual):
    name, label = "linkedin", "LinkedIn"
    env = ("LINKEDIN_ACCESS_TOKEN",)
    url = "https://api.linkedin.com/v2/userinfo"
    note = "No public prospect search in LinkedIn's API: add leads with Import / Add lead."


class Facebook(_Manual):
    name, label = "facebook", "Facebook"
    env = ("FACEBOOK_ACCESS_TOKEN",)
    url, header, param = "https://graph.facebook.com/v19.0/me", False, "access_token"
    note = "Page access for your own Page; no public prospect search. Add leads manually."


class Instagram(_Manual):
    name, label = "instagram", "Instagram"
    env = ("INSTAGRAM_ACCESS_TOKEN",)
    url, header, param = "https://graph.instagram.com/me", False, "access_token"
    note = "Your own business account only; no public prospect search. Add leads manually."


class TikTok(_Manual):
    name, label = "tiktok", "TikTok"
    env = ("TIKTOK_ACCESS_TOKEN",)
    url = "https://open.tiktokapis.com/v2/user/info/?fields=open_id,display_name"
    note = "Your own account only; no public prospect search. Add leads manually."


SOCIAL = {c.name: c for c in (Reddit(), X(), YouTube(), LinkedIn(), Facebook(), Instagram(), TikTok())}
SEARCHABLE = {n: c for n, c in SOCIAL.items() if isinstance(c, Scout)}
