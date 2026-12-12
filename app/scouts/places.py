import os

import httpx

from .base import Scout


class PlacesScout(Scout):
    """Google Maps Platform Places (Text Search) for business discovery.

    Flags businesses with no website, which is a digital-services opening.
    """
    name = "maps"

    def configured(self):
        return bool(os.getenv("GOOGLE_MAPS_KEY"))

    def search(self, category, terms, market):
        r = httpx.post(
            "https://places.googleapis.com/v1/places:searchText", timeout=15,
            headers={"X-Goog-Api-Key": os.environ["GOOGLE_MAPS_KEY"], "X-Goog-FieldMask":
                     "places.displayName,places.websiteUri,places.googleMapsUri,"
                     "places.nationalPhoneNumber,places.formattedAddress"},
            json={"textQuery": f"{terms[0]} companies in {market}"})
        r.raise_for_status()
        out = []
        for p in r.json().get("places", []):
            name = p["displayName"]["text"]
            site = p.get("websiteUri")
            out.append({"title": name, "company": name, "url": site or p["googleMapsUri"],
                        "contact": p.get("nationalPhoneNumber"),
                        "snippet": f"{p.get('formattedAddress','')}. "
                                   + ("" if site else "No website listed.")})
        return out
