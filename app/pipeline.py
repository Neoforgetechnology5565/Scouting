"""Run scouts -> dedupe -> score -> save -> notify."""
import json
import logging

from . import config, db, llm
from .notify import notify
from .scoring import score_lead
from .scouts import SCOUTS

log = logging.getLogger("scouting.pipeline")


def run_scouts(only: list[str] | None = None, categories: list[str] | None = None) -> dict:
    con = db.connect()
    summary = {"new": 0, "duplicates": 0, "notified": 0, "scouts": {}}
    cats = {c: t for c, t in config.CATEGORIES.items() if not categories or c in categories}
    for name, scout in SCOUTS.items():
        if only and name not in only:
            continue
        if not scout.configured():
            summary["scouts"][name] = "skipped: not configured"
            continue
        found = 0
        for category, terms in cats.items():
            for market in config.MARKETS:
                try:
                    results = scout.search(category, terms, market)
                except Exception as e:  # one failing source must not stop the rest
                    log.warning("%s failed: %s", name, e)
                    summary["scouts"][name] = f"error: {e}"
                    results = []
                for lead in results:
                    lead.update(source=name, category=category, market=market)
                    fp = db.fingerprint(lead.get("url"), lead["title"], lead.get("company"))
                    score, reasons = score_lead(lead)
                    cur = con.execute(
                        "INSERT OR IGNORE INTO leads(fingerprint,source,title,company,url,snippet,"
                        "category,market,contact,score,reasons) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (fp, name, lead["title"], lead.get("company"), lead.get("url"),
                         lead.get("snippet"), category, market, lead.get("contact"),
                         score, json.dumps(reasons)))
                    if cur.rowcount:
                        found += 1
                        summary["new"] += 1
                    else:
                        summary["duplicates"] += 1
        summary["scouts"].setdefault(name, f"{found} new leads")
    con.commit()
    summary["qualified"] = qualify_pending(con)
    summary["notified"] = _notify_pending(con)
    con.execute("INSERT INTO runs(summary) VALUES(?)", (json.dumps(summary),))
    con.commit()
    con.close()
    return summary


def _notify_pending(con) -> int:
    rows = con.execute("SELECT * FROM leads WHERE score>=? AND notified=0",
                       (config.NOTIFY_THRESHOLD,)).fetchall()
    for r in rows:
        notify(db.row_to_dict(r))
        con.execute("UPDATE leads SET notified=1 WHERE id=?", (r["id"],))
    con.commit()
    return len(rows)


MAX_LLM_PER_RUN = 25


def qualify_pending(con, limit: int = MAX_LLM_PER_RUN) -> int:
    """LLM-qualify new leads; final score = 40% rules + 60% AI. Failures keep the rule score."""
    if not llm.enabled():
        return 0
    n = 0
    for r in con.execute("SELECT * FROM leads WHERE ai_score IS NULL ORDER BY score DESC LIMIT ?",
                         (limit,)).fetchall():
        try:
            q = llm.qualify(db.row_to_dict(r))
        except Exception as e:
            log.warning("LLM qualify failed for lead %s: %s", r["id"], e)
            continue
        rule = r["rule_score"] if r["rule_score"] is not None else r["score"]
        final = round(0.4 * rule + 0.6 * q["ai_score"])
        reasons = json.loads(r["reasons"]) + [f"AI assessment {q['ai_score']}/100: {q['summary']}"]
        con.execute("UPDATE leads SET rule_score=?, ai_score=?, ai_summary=?, requirements=?, "
                    "score=?, reasons=? WHERE id=?",
                    (rule, q["ai_score"], q["summary"], json.dumps(q["requirements"]), final,
                     json.dumps(reasons), r["id"]))
        n += 1
    con.commit()
    return n
