"""HomeQ (homeq.se) – kö-fri förmedling som bl.a. Lansa, Stigsdotter och Boet använder.

Sökningen är ett enda publikt anrop (samma som homeq.se/search gör i webbläsaren),
robots.txt begränsar det inte. Vi hämtar alla annonser i Örebro kommun i ett svep.

HomeQ har inget stadsdelsfält, bara koordinater. Vi räknar därför avståndet till
Stortorget: inom CENTRUM_KM blir området "Centrum", annars t.ex. "Örebro (3,4 km
från Stortorget)" så att områdesfiltret kan sålla utan ⚠️-markering.
"""
from __future__ import annotations

import logging
import math
from urllib.parse import quote

from ..http import PoliteClient
from ..models import Listing

log = logging.getLogger(__name__)

SITE = "https://www.homeq.se"
API_URL = "https://search.homeq.se/api/v3/search"
SHAPE = "municipality.1880"  # Örebro kommun
SEARCH_URL = f"{SITE}/search?selectedShapes={SHAPE}"
STORTORGET = (59.2735, 15.2133)
CENTRUM_KM = 1.2


def km_from_centre(lat: float, lon: float) -> float:
    dy = (lat - STORTORGET[0]) * 111.2
    dx = (lon - STORTORGET[1]) * 111.2 * math.cos(math.radians(STORTORGET[0]))
    return math.hypot(dx, dy)


def _area(x: dict) -> str | None:
    loc = x.get("location") or {}
    city = x.get("city") or x.get("municipality")
    if loc.get("lat") is None or loc.get("lon") is None:
        return None if city in (None, "Örebro") else city
    d = km_from_centre(loc["lat"], loc["lon"])
    if d <= CENTRUM_KM:
        return "Centrum"
    km = f"{d:.1f}".replace(".", ",")
    return f"{city or 'Örebro'} ({km} km från Stortorget)"


def _to_listing(x: dict) -> Listing:
    address = (x.get("title") or "").strip()
    text = [address]
    if x.get("is_short_lease"):
        text.append("korttidskontrakt")
    return Listing(
        id=f"homeq:{x['id']}",
        source="homeq",
        url=SITE + quote(x["uri"], safe="/"),
        address=address,
        area=_area(x),
        rooms=float(x["rooms"]) if x.get("rooms") is not None else None,
        size_m2=float(x["area"]) if x.get("area") is not None else None,
        rent_sek=int(round(x["rent"])) if x.get("rent") is not None else None,
        move_in=x.get("date_access") or None,
        apply_by=None,
        landlord=None,  # HomeQ anger bara ett företags-ID; namnet syns i annonsen
        text=" ".join(text),
    )


def parse_search(data: dict) -> list[Listing]:
    if not isinstance(data, dict) or "results" not in data:
        raise ValueError("HomeQ: oväntat svar (saknar 'results')")
    out = []
    for x in data["results"]:
        # Projekt är samlingssidor; student- och seniorbostäder har särskilda krav.
        if x.get("type") != "individual" or x.get("audience") != "everyone":
            continue
        out.append(_to_listing(x))
    return out


class HomeqSource:
    name = "homeq"
    label = "HomeQ"
    is_aggregator = True  # samlar många hyresvärdar; egen källa vinner vid dubbletter
    search_url = SEARCH_URL

    def __init__(self, client: PoliteClient) -> None:
        self.client = client

    def fetch(self) -> list[Listing]:
        data = self.client.post_json(API_URL, {"shapes": [SHAPE]})
        listings = parse_search(data)
        total = data.get("total_hits")
        if isinstance(total, int) and total > len(data["results"]):
            log.warning("HomeQ: fick %d av %d träffar", len(data["results"]), total)
        return listings

    def enrich(self, listings: list[Listing]) -> None:
        pass  # allt vi filtrerar på finns redan i söksvaret
