import logging
import os

import httpx

log = logging.getLogger("scouting.notify")


def notify(lead: dict) -> bool:
    msg = (f"🔎 High-score lead ({lead['score']}/100)\n{lead['title']}\n"
           f"Source: {lead['source']}\n{lead.get('url') or ''}\n"
           + "\n".join(f"• {r}" for r in lead["reasons"]))
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        log.info("NOTIFY (no Telegram configured): %s", msg)
        return False
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage",
                       json={"chat_id": chat, "text": msg}, timeout=10)
        return r.is_success
    except httpx.HTTPError as e:
        log.warning("Telegram failed: %s", e)
        return False
