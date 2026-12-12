"""Find publicly listed contact emails on a business's own website."""
import os
import re
from urllib.parse import urljoin, urlparse

import httpx

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
JUNK_DOMAINS = ("sentry", "wixpress", "example.", "domain.com", "email.com", "yourdomain")
JUNK_LOCAL = ("noreply", "no-reply", "donotreply", "u003e")
IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
GENERIC_FIRST = ("info", "contact", "hello", "enquiries", "enquiry", "sales", "office")


def extract_emails(html: str) -> list[str]:
    found = []
    for m in EMAIL.findall(html):
        e = m.lower().rstrip(".")
        local, _, dom = e.partition("@")
        if e.endswith(IMG_EXT) or any(j in dom for j in JUNK_DOMAINS) or \
                any(local.startswith(j) for j in JUNK_LOCAL):
            continue
        if e not in found:
            found.append(e)
    # prefer generic business inboxes, then the rest
    return sorted(found, key=lambda e: e.split("@")[0] not in GENERIC_FIRST)


def find_email(website: str | None) -> str | None:
    """Look at the homepage and /contact only. Public pages, short timeouts, size-capped."""
    if not website or os.getenv("ENRICH_EMAILS", "1") == "0":
        return None
    if urlparse(website).scheme not in ("http", "https"):
        return None
    for url in (website, urljoin(website, "/contact")):
        try:
            r = httpx.get(url, timeout=8, follow_redirects=True,
                          headers={"User-Agent": "NeoForgeScoutingBot/1.0"})
            if r.is_success and "text/html" in r.headers.get("content-type", "text/html"):
                emails = extract_emails(r.text[:500_000])
                if emails:
                    return emails[0]
        except httpx.HTTPError:
            continue
    return None
