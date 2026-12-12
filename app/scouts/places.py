import os

import httpx

from .. import enrich
from .base import Scout

FIELDS = ("places.displayName,places.websiteUri,places.googleMapsUri,"
          "places.nationalPhoneNumber,places.internationalPhoneNumber,places.formattedAddress")


def search_places(text_query: str, limit: int = 20) -> list[dict]:
    """Google Maps Platform Places Text Search -> leads.

    A business is kept only if it can be reached: a phone number, a website (or a
    public email found on it). Businesses with no website are kept and flagged.
    """
    r = httpx.post(
        "https://places.googleapis.com/v1/places:searchText", timeout=20,
        headers={"X-Goog-Api-Key": os.environ["GOOGLE_MAPS_KEY"], "X-Goog-FieldMask": FIELDS},
        json={"textQuery": text_query, "pageSize": min(max(limit, 1), 20)})
    r.raise_for_status()
    out = []
    for p in r.json().get("places", []):
        name = p["displayName"]["text"]
        site = p.get("websiteUri")
        phone = p.get("internationalPhoneNumber") or p.get("nationalPhoneNumber")
        email = enrich.find_email(site)
        if not (phone or email or site):
            continue  # nothing to reach them with
        ways = [x for x in (phone, email, site) if x]
        out.append({"title": name, "company": name, "url": site or p["googleMapsUri"],
                    "website": site, "phone": phone, "email": email,
                    "contact": " | ".join(ways),
                    "snippet": f"{p.get('formattedAddress', '')}. "
                               + ("" if site else "No website listed.")})
    return out


class PlacesScout(Scout):
    name = "maps"

    def configured(self):
        return bool(os.getenv("GOOGLE_MAPS_KEY"))

    def search(self, category, terms, market):
        return search_places(f"{terms[0]} companies in {market}")
