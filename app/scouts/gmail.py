import os

import httpx

from .. import gmail_auth
from .base import Scout

API = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailScout(Scout):
    """Reads connected mailboxes (read-only OAuth) for enquiries and unanswered leads.

    Connect mailboxes at /auth/google/login. GMAIL_ACCESS_TOKEN still works as a
    single-mailbox fallback for quick testing.
    """
    name = "gmail"

    def configured(self):
        return bool(gmail_auth.accounts() or os.getenv("GMAIL_ACCESS_TOKEN"))

    def _tokens(self):
        for email in gmail_auth.accounts():
            yield email, gmail_auth.access_token(email)
        if os.getenv("GMAIL_ACCESS_TOKEN"):
            yield "env-token", os.environ["GMAIL_ACCESS_TOKEN"]

    def search(self, category, terms, market):
        q = " OR ".join(f'"{t}"' for t in terms) + " newer_than:30d"
        out = []
        for mailbox, token in self._tokens():
            h = {"Authorization": f"Bearer {token}"}
            r = httpx.get(f"{API}/messages", headers=h, params={"q": q, "maxResults": 10},
                          timeout=15)
            r.raise_for_status()
            for m in r.json().get("messages", []):
                d = httpx.get(f"{API}/messages/{m['id']}", headers=h, timeout=15, params={
                    "format": "metadata", "metadataHeaders": ["Subject", "From"]}).json()
                hd = {x["name"]: x["value"] for x in d["payload"]["headers"]}
                out.append({"title": hd.get("Subject", "(no subject)"),
                            "contact": hd.get("From"),
                            "url": f"https://mail.google.com/mail/u/{mailbox}/#all/{m['id']}"
                                   if mailbox != "env-token" else
                                   f"https://mail.google.com/mail/u/0/#all/{m['id']}",
                            "snippet": d.get("snippet", "")})
        return out
