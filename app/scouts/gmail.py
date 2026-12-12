import os

import httpx

from .base import Scout

API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailScout(Scout):
    """Reads YOUR mailbox (gmail.readonly OAuth token) for enquiries and unanswered leads."""
    name = "gmail"

    def configured(self):
        return bool(os.getenv("GMAIL_ACCESS_TOKEN"))

    def search(self, category, terms, market):
        h = {"Authorization": f"Bearer {os.environ['GMAIL_ACCESS_TOKEN']}"}
        q = " OR ".join(f'"{t}"' for t in terms) + " newer_than:30d"
        ids = httpx.get(f"{API}/messages", headers=h, params={"q": q, "maxResults": 10},
                        timeout=15).json().get("messages", [])
        out = []
        for m in ids:
            d = httpx.get(f"{API}/messages/{m['id']}", headers=h, timeout=15, params={
                "format": "metadata", "metadataHeaders": ["Subject", "From"]}).json()
            hd = {x["name"]: x["value"] for x in d["payload"]["headers"]}
            out.append({"title": hd.get("Subject", "(no subject)"), "contact": hd.get("From"),
                        "url": f"https://mail.google.com/mail/u/0/#all/{m['id']}",
                        "snippet": d.get("snippet", "")})
        return out
