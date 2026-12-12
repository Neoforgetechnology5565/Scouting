import os

import httpx

from .base import Scout


class ReviewScout(Scout):
    """Trustpilot official API: businesses in a category with recurring complaints."""
    name = "reviews"

    def configured(self):
        return bool(os.getenv("TRUSTPILOT_API_KEY"))

    def search(self, category, terms, market):
        r = httpx.get("https://api.trustpilot.com/v1/business-units/search", timeout=15,
                      params={"query": terms[0], "apikey": os.environ["TRUSTPILOT_API_KEY"]})
        r.raise_for_status()
        return [{"title": b["displayName"], "company": b["displayName"],
                 "url": f"https://www.trustpilot.com/review/{b['name']['identifying']}",
                 "snippet": f"Trustpilot profile for {b['displayName']}"}
                for b in r.json().get("businessUnits", [])]
