import hashlib
import json
import re
import sqlite3
from urllib.parse import urlparse

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fingerprint TEXT UNIQUE NOT NULL,
  source TEXT NOT NULL, title TEXT NOT NULL, company TEXT, url TEXT,
  snippet TEXT, category TEXT, market TEXT, contact TEXT,
  score INTEGER NOT NULL DEFAULT 0, reasons TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'new', notes TEXT NOT NULL DEFAULT '',
  notified INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS gmail_accounts(
  email TEXT PRIMARY KEY, refresh_token TEXT NOT NULL,
  connected_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT DEFAULT CURRENT_TIMESTAMP,
  summary TEXT
);
"""


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def fingerprint(url: str | None, title: str, company: str | None) -> str:
    """Stable id so the same lead is never saved twice."""
    if url:
        p = urlparse(url)
        key = f"{p.netloc.lower().removeprefix('www.')}{p.path.rstrip('/')}"
    else:
        key = f"{company or ''}|{title}"
    return hashlib.sha1(re.sub(r"\W+", "", key.lower()).encode()).hexdigest()


def row_to_dict(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["reasons"] = json.loads(d["reasons"])
    return d
