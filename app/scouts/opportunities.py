"""Opportunity scout: public RSS/Atom feeds (job boards, tenders, project postings)."""
import os
import xml.etree.ElementTree as ET

import httpx

from .base import Scout


def parse_feed(xml_text: str) -> list[dict]:
    root = ET.fromstring(xml_text)
    items = []
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        g = lambda n: next((c for c in it if c.tag.split("}")[-1] == n), None)  # noqa: E731
        title, link = g("title"), g("link")
        desc = g("description") if g("description") is not None else g("summary")
        url = (link.get("href") or link.text) if link is not None else None
        items.append({"title": (title.text or "").strip() if title is not None else "",
                      "snippet": (desc.text or "").strip() if desc is not None else "",
                      "url": url})
    return items


class OpportunityScout(Scout):
    name = "opportunities"

    def configured(self):
        return bool(os.getenv("OPPORTUNITY_FEEDS"))

    def search(self, category, terms, market):
        out = []
        for feed in filter(None, (f.strip() for f in os.environ["OPPORTUNITY_FEEDS"].split(","))):
            r = httpx.get(feed, timeout=15, follow_redirects=True)
            r.raise_for_status()
            for it in parse_feed(r.text):
                text = f"{it['title']} {it['snippet']}".lower()
                if any(t.lower() in text for t in terms):
                    out.append(it)
        return out
