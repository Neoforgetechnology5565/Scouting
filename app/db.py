import hashlib
from contextlib import contextmanager
import json
import os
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
CREATE TABLE IF NOT EXISTS drafts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id INTEGER NOT NULL REFERENCES leads(id),
  subject TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings(
  name TEXT PRIMARY KEY, val TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT DEFAULT CURRENT_TIMESTAMP,
  summary TEXT
);
"""


_pg_ready: set[str] = set()
_RETURNING_TABLES = re.compile(r"^\s*INSERT\s+INTO\s+(leads|drafts|runs)\b", re.I)


class Row(dict):
    """dict row that also supports row[0], like sqlite3.Row."""

    def __getitem__(self, k):
        return list(self.values())[k] if isinstance(k, int) else super().__getitem__(k)


class _Cursor:
    def __init__(self, cur, lastrowid=None):
        self._c, self.lastrowid = cur, lastrowid
        self.rowcount = cur.rowcount

    def fetchone(self):
        return self._c.fetchone()

    def fetchall(self):
        return self._c.fetchall()

    def __iter__(self):
        return iter(self._c.fetchall())


class PgConn:
    """Minimal sqlite3-style facade over psycopg so the app code is backend-agnostic."""

    def __init__(self, url: str):
        import psycopg
        self._con = psycopg.connect(url, row_factory=lambda cur: (
            lambda vals: Row(zip([d.name for d in cur.description], vals))))

    @staticmethod
    def translate(sql: str) -> str:
        sql = sql.replace("?", "%s")
        if re.match(r"\s*INSERT\s+OR\s+IGNORE", sql, re.I):
            sql = re.sub(r"INSERT\s+OR\s+IGNORE", "INSERT", sql, count=1, flags=re.I)
            sql += " ON CONFLICT DO NOTHING"
        if _RETURNING_TABLES.match(sql) and "RETURNING" not in sql.upper():
            sql += " RETURNING id"
        return sql

    def execute(self, sql, args=()):
        sql = self.translate(sql)
        cur = self._con.execute(sql, tuple(args))
        last = None
        if sql.endswith("RETURNING id"):
            r = cur.fetchone()
            last = r["id"] if r else None
        return _Cursor(cur, last)

    def commit(self):
        self._con.commit()

    def close(self):
        self._con.close()


def _pg_schema() -> list[str]:
    ddl = SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")
    return [x for x in ddl.split(";") if x.strip()]


def connect():
    url = os.getenv("DATABASE_URL")
    if not url and os.getenv("VERCEL"):
        raise RuntimeError("Vercel has no permanent disk: set DATABASE_URL to a Postgres link "
                           "(for example a free one from neon.tech)")
    if url:
        con = PgConn(url)
        if url not in _pg_ready:
            for stmt in _pg_schema():
                con.execute(stmt)
            for table, cols in MIGRATIONS.items():
                for col, ddl in cols:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {ddl}")
            con.commit()
            _pg_ready.add(url)
        return con
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, ddl in cols:
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")
    return con


MIGRATIONS = {
    "leads": (("rule_score", "INTEGER"), ("ai_score", "INTEGER"), ("ai_summary", "TEXT"),
              ("requirements", "TEXT NOT NULL DEFAULT '[]'"), ("phone", "TEXT"),
              ("email", "TEXT"), ("website", "TEXT"), ("profile", "TEXT")),
    "drafts": (("channel", "TEXT NOT NULL DEFAULT 'email'"),
               ("hooks", "TEXT NOT NULL DEFAULT '[]'")),
}


@contextmanager
def session():
    """A connection that is always closed, even when the request raises."""
    con = connect()
    try:
        yield con
    finally:
        con.close()


def fingerprint(url: str | None, title: str, company: str | None) -> str:
    """Stable id so the same lead is never saved twice."""
    if url:
        p = urlparse(url)
        key = f"{p.netloc.lower().removeprefix('www.')}{p.path.rstrip('/')}"
    else:
        key = f"{company or ''}|{title}"
    return hashlib.sha1(re.sub(r"\W+", "", key.lower()).encode()).hexdigest()


def insert_lead(con, lead: dict, score: int, reasons: list[str]) -> bool:
    """Insert unless a duplicate exists. Returns True if saved."""
    cur = con.execute(
        "INSERT OR IGNORE INTO leads(fingerprint,source,title,company,url,snippet,category,market,"
        "contact,phone,email,website,score,reasons) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (fingerprint(lead.get("url"), lead["title"], lead.get("company")), lead["source"],
         lead["title"], lead.get("company"), lead.get("url"), lead.get("snippet"),
         lead.get("category"), lead.get("market"), lead.get("contact"), lead.get("phone"),
         lead.get("email"), lead.get("website"), score, json.dumps(reasons)))
    return bool(cur.rowcount)


def row_to_dict(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["reasons"] = json.loads(d["reasons"])
    d["requirements"] = json.loads(d.get("requirements") or "[]")
    d["has_profile"] = bool(d.pop("profile", None))
    return d
