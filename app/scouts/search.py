import os

import httpx

from .base import Scout

INTENT_QUERY = '("looking for" OR "need" OR "hiring" OR "RFP") '


class SearchScout(Scout):
    """Google Programmable Search JSON API (authorized search provider)."""
    name = "search"

    def configured(self):
        return bool(os.getenv("GOOGLE_CSE_KEY") and os.getenv("GOOGLE_CSE_CX"))

    def search(self, category, terms, market):
        out = []
        for term in terms[:2]:
            r = httpx.get("https://www.googleapis.com/customsearch/v1", timeout=15, params={
                "key": os.environ["GOOGLE_CSE_KEY"], "cx": os.environ["GOOGLE_CSE_CX"],
                "q": f'{INTENT_QUERY}"{term}" {market}', "num": 10})
            r.raise_for_status()
            for it in r.json().get("items", []):
                out.append({"title": it["title"], "url": it["link"],
                            "snippet": it.get("snippet", "")})
        return out
