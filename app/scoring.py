"""Explainable 0-100 lead score. Every point comes with a human-readable reason."""
from . import config

FIT_WEIGHT = 40
INTENT_WEIGHT = 8
INTENT_CAP = 32
CONTACT_BONUS = 10
MARKET_BONUS = 8
URGENCY = ["urgent", "asap", "immediately", "deadline", "budget"]


def score_lead(lead: dict) -> tuple[int, list[str]]:
    text = f"{lead.get('title','')} {lead.get('snippet','')}".lower()
    score, reasons = 0, []

    terms = [t for ts in config.CATEGORIES.values() for t in ts]
    hits = [t for t in terms if t.lower() in text]
    if lead.get("category") and not hits:
        hits = [lead["category"]]  # scout was searching for this category
        score += FIT_WEIGHT // 2
        reasons.append(f"Found via '{lead['category']}' search (+{FIT_WEIGHT // 2})")
    elif hits:
        score += FIT_WEIGHT
        reasons.append(f"Matches your services: {', '.join(hits[:3])} (+{FIT_WEIGHT})")

    intent = [p for p in config.INTENT_PHRASES if p in text]
    if intent:
        pts = min(INTENT_CAP, INTENT_WEIGHT * len(intent))
        score += pts
        reasons.append(f"Buying intent: {', '.join(intent[:3])} (+{pts})")

    urgent = [u for u in URGENCY if u in text]
    if urgent:
        score += 10
        reasons.append(f"Urgency/budget signal: {urgent[0]} (+10)")

    if lead.get("source") == "maps" and not lead.get("website"):
        score += 10
        reasons.append("No website: opening for web/software services (+10)")

    if lead.get("contact"):
        score += CONTACT_BONUS
        reasons.append(f"Public contact available (+{CONTACT_BONUS})")
    if lead.get("market") in config.MARKETS:
        score += MARKET_BONUS
        reasons.append(f"Target market {lead['market']} (+{MARKET_BONUS})")

    return min(score, 100), reasons
