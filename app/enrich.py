"""Find publicly listed contact emails on a business's own website."""
<<<<<<< HEAD
import ipaddress
import os
import re
import socket
=======
import os
import re
>>>>>>> origin/main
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


<<<<<<< HEAD
def _public(url: str) -> bool:
    """http(s) only, and the host must not resolve to a private/loopback address."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    try:
        return all(ipaddress.ip_address(i[4][0]).is_global
                   for i in socket.getaddrinfo(u.hostname, None))
    except (socket.gaierror, ValueError):
        return False


def fetch_html(url: str) -> str | None:
    if not _public(url):
        return None
    try:
        r = httpx.get(url, timeout=8, follow_redirects=True,
                      headers={"User-Agent": "NeoForgeScoutingBot/1.0"})
        if r.is_success and "text/html" in r.headers.get("content-type", "text/html"):
            return r.text[:500_000]
    except httpx.HTTPError:
        pass
    return None


def html_to_profile(html: str, limit: int = 3000) -> str:
    """Boil a page down to what the business says about itself."""
    h = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer)[^>]*>.*?</\1>", " ", html)
    parts = []
    t = re.search(r"(?is)<title[^>]*>(.*?)</title>", h)
    if t:
        parts.append(t.group(1))
    for m in re.finditer(r'(?is)<meta[^>]+name=["\'](?:description|og:description)["\'][^>]*>', h):
        c = re.search(r'content=["\'](.*?)["\']', m.group(0), re.S)
        if c:
            parts.append(c.group(1))
    body = re.sub(r"(?s)<[^>]+>", " ", h)
    body = re.sub(r"&nbsp;|&amp;", " ", body)
    parts.append(re.sub(r"\s+", " ", body))
    return re.sub(r"\s+", " ", " ".join(parts)).strip()[:limit]


def fetch_profile(website: str | None) -> str | None:
    """What the business does, in its own words: homepage plus an /about page if present."""
    if not website:
        return None
    texts = []
    for url in (website, urljoin(website, "/about"), urljoin(website, "/about-us")):
        html = fetch_html(url)
        if html:
            texts.append(html_to_profile(html, 2000))
        if sum(map(len, texts)) > 3000:
            break
    return " ".join(texts)[:4000] or None


=======
>>>>>>> origin/main
def find_email(website: str | None) -> str | None:
    """Look at the homepage and /contact only. Public pages, short timeouts, size-capped."""
    if not website or os.getenv("ENRICH_EMAILS", "1") == "0":
        return None
<<<<<<< HEAD
    for url in (website, urljoin(website, "/contact")):
        html = fetch_html(url)
        emails = extract_emails(html) if html else []
        if emails:
            return emails[0]
=======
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
>>>>>>> origin/main
    return None
