"""Momentum (Mina sidor/marknad) – plattformen bakom bl.a. ÖBO, Melins och K2A.

Sidan är en Angular-app som hämtar annonserna som JSON. Vi låter en headless
webbläsare besöka den publika sidan som en vanlig besökare och läser JSON-svaret
som sidan själv hämtar – vi anropar aldrig API:t direkt. Bilder/typsnitt blockeras
för att belasta sajten så lite som möjligt.
"""
from __future__ import annotations

import logging
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Callable, Iterator
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from ..http import USER_AGENT
from ..models import Listing

log = logging.getLogger(__name__)

PAGE_SIZE = 100
MAX_PAGES = 5
TZ = ZoneInfo("Europe/Stockholm")
BLOCKED_RESOURCES = {"image", "font", "media"}
_DATE_RE = re.compile(r"/Date\((-?\d+)")
_ROOMS_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*rum", re.I)
_SHORT_ROOMS_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*R", re.I)
_COMPANY_RE = re.compile(r"\bAB\b")


def ms_date(value: str | None) -> str | None:
    if not value:
        return None
    m = _DATE_RE.search(value)
    if not m:
        return None
    d = datetime.fromtimestamp(int(m.group(1)) / 1000, TZ).date()
    return None if d.year >= 9000 else d.isoformat()  # 9999-12-31 = "tills vidare"


def rooms_from_text(text: str | None) -> float | None:
    m = _ROOMS_RE.search(text or "")
    return float(m.group(1).replace(",", ".")) if m else None


def _rooms(size: dict) -> float | None:
    r = rooms_from_text(size.get("roomsDisplayName"))
    if r is None and size.get("rooms") is not None:
        r = float(size["rooms"])
    if r is None:
        m = _SHORT_ROOMS_RE.search(size.get("shortRoomsDisplayName") or "")
        r = float(m.group(1).replace(",", ".")) if m else None
    return r


def _clean_address(text: str | None) -> str:
    a = re.sub(r"\s+", " ", text or "").strip()
    return a.title() if a.isupper() else a


def _area(location: dict, landlord: str) -> str | None:
    """Stadsdel. Hoppar över delar som bara är hyresvärdens/bolagets namn eller "Örebro"."""
    name = ((location.get("area") or {}).get("displayName") or "").strip()
    paths = [(p.get("displayName") or "").strip() for p in location.get("areaPath") or []]
    parts: list[str] = []
    for p in [name, *paths]:
        cf = p.casefold()
        if (not p or cf in {x.casefold() for x in parts} or cf == "örebro"
                or landlord.casefold() in cf or _COMPANY_RE.search(p)):
            continue
        parts.append(p)
    return ", ".join(parts) or None


def in_city(item: dict, city: str) -> bool:
    """Ligger annonsen i `city`? areaPath (ort) om den finns, annars områdesnamn + annonstext."""
    loc = item.get("location") or {}
    paths = [(p.get("displayName") or "") for p in loc.get("areaPath") or []]
    hay = paths if paths else [(loc.get("area") or {}).get("displayName") or "", item.get("description") or ""]
    return any(city.casefold() in h.casefold() for h in hay)


def parse_objects(data: dict, market: str, *, name: str, site: str, landlord: str, label: str | None = None,
                  city: str | None = None) -> list[Listing]:
    if not isinstance(data, dict) or "items" not in data:
        raise ValueError(f"{label or landlord}: oväntat svar, saknar 'items' (API-ändring?)")
    out = []
    for it in data["items"]:
        if city and not in_city(it, city):
            continue
        address = _clean_address(it.get("displayName"))
        size = it.get("size") or {}
        price = (it.get("pricing") or {}).get("price")
        rooms_text = size.get("roomsDisplayName") or size.get("shortRoomsDisplayName") or ""
        out.append(Listing(
            id=f"{name}:{it.get('number') or it['id']}",
            source=name,
            url=f"{site}/market/{market}/{it['id']}",
            address=address,
            area=_area(it.get("location") or {}, landlord),
            rooms=_rooms(size),
            size_m2=float(size["area"]) if size.get("area") is not None else None,
            rent_sek=int(round(price)) if price is not None else None,
            move_in=ms_date((it.get("availability") or {}).get("availableFrom")),
            apply_by=ms_date((it.get("application") or {}).get("openTo")),
            landlord=landlord,
            text=f"{address} {rooms_text}\n{it.get('description') or ''}".strip(),
        ))
    return out


def parse_apply_by(detail: dict) -> str | None:
    return ms_date((detail.get("application") or {}).get("openTo"))


def is_list_response(url: str, market: str) -> bool:
    parts = urlsplit(url)
    return parts.path.endswith("/market/objects") and parse_qs(parts.query).get("type") == [market]


class MomentumSource:
    is_aggregator = False

    def __init__(self, *, name: str, label: str, site: str, landlord: str, markets: dict[str, str],
                 city: str | None = None, channel: str | None = None,
                 nav_interval: float = 1.2, timeout_ms: int = 45_000) -> None:
        self.name, self.label, self.site, self.landlord = name, label, site, landlord
        self.markets = markets
        self.city = city
        self.search_url = f"{site}/market/{next(iter(markets))}"
        self.channel = os.environ.get("BEVAKNING_BROWSER_CHANNEL", "chrome") if channel is None else channel
        self.executable = os.environ.get("BEVAKNING_BROWSER_PATH") or None
        self.nav_interval = nav_interval
        self.timeout_ms = timeout_ms
        self._last_nav = 0.0

    def parse(self, data: dict, market: str) -> list[Listing]:
        return parse_objects(data, market, name=self.name, site=self.site, landlord=self.landlord,
                             label=self.label, city=self.city)

    @contextmanager
    def _page(self) -> Iterator:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            if self.executable:
                browser = p.chromium.launch(executable_path=self.executable, headless=True)
            else:
                try:
                    browser = p.chromium.launch(channel=self.channel or None, headless=True)
                except Exception as e:
                    if not self.channel:
                        raise
                    log.warning("%s: kunde inte starta webbläsaren '%s' (%s) – provar Playwrights Chromium",
                                self.label, self.channel, e)
                    browser = p.chromium.launch(headless=True)
            try:
                ctx = browser.new_context(user_agent=USER_AGENT, locale="sv-SE")
                ctx.route("**/*", lambda route: route.abort()
                          if route.request.resource_type in BLOCKED_RESOURCES else route.continue_())
                yield ctx.new_page()
            finally:
                browser.close()

    def _capture_json(self, page, url: str, predicate: Callable[[str], bool]) -> dict:
        wait = self.nav_interval - (time.monotonic() - self._last_nav)
        if wait > 0:
            time.sleep(wait)
        self._last_nav = time.monotonic()
        with page.expect_response(lambda r: predicate(r.url), timeout=self.timeout_ms) as info:
            page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        resp = info.value
        if resp.status != 200:
            raise RuntimeError(f"{self.label}: {resp.url} gav HTTP {resp.status}")
        return resp.json()

    def fetch(self) -> list[Listing]:
        out: list[Listing] = []
        with self._page() as page:
            for market in self.markets:
                seen_items = 0
                for page_no in range(1, MAX_PAGES + 1):
                    data = self._capture_json(
                        page, f"{self.site}/market/{market}?pageSize={PAGE_SIZE}&page={page_no}",
                        lambda u, m=market: is_list_response(u, m),
                    )
                    out += self.parse(data, market)
                    n = len(data.get("items") or [])
                    seen_items += n
                    if not n or seen_items >= int(data.get("count") or 0):
                        break
        return out

    def enrich(self, listings: list[Listing]) -> None:
        todo = [l for l in listings if l.apply_by is None]
        if not todo:
            return
        with self._page() as page:
            for listing in todo:
                object_id = listing.url.rstrip("/").rsplit("/", 1)[-1]
                try:
                    detail = self._capture_json(
                        page, listing.url,
                        lambda u, o=object_id: urlsplit(u).path.endswith(f"/market/objects/{o}"),
                    )
                    listing.apply_by = parse_apply_by(detail)
                except Exception as e:  # en enskild detaljsida får inte stoppa körningen
                    log.warning("%s: kunde inte läsa detaljer för %s: %s", self.label, listing.url, e)


def melins() -> MomentumSource:
    return MomentumSource(name="melins", label="Melins", site="https://minasidor.melinsfastigheter.se",
                          landlord="Melins", markets={"residential": "Bostad"}, city="Örebro")


def k2a() -> MomentumSource:
    # K2A visar alla orter i samma lista; Örebro känns igen på bolagsnamn/annonstext.
    return MomentumSource(name="k2a", label="K2A", site="https://minasidor.k2a.se",
                          landlord="K2A", markets={"residential": "Hyresbostad"}, city="Örebro")
