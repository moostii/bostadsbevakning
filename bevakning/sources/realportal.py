"""Realportal (*.realportal.nu) – används av bl.a. Husherren och Sjöborgs.

"Lediga objekt" är server-renderad HTML med en tabell (10 rader per sida).
Vi läser tabellens kolumner via rubrikerna och bläddrar igenom alla sidor.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, unquote_plus, urlencode, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..http import PoliteClient
from ..models import Listing

log = logging.getLogger(__name__)

LIST_PATH = "/common/portal.php?menuid=109&pageid=117&template=bootstrap"
MAX_PAGES = 15
_NOT_HOMES = ("förråd", "garage", "p-plats", "parkering", "lokal", "carport")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _num(text: str) -> float | None:
    m = _NUM_RE.search(text.replace("\xa0", " ").replace(" ", ""))
    return float(m.group(0).replace(",", ".")) if m else None


def _rooms(typ: str, rum: str) -> float | None:
    if "½" in typ:
        n = _num(typ)
        return n + 0.5 if n is not None else None
    r = _num(rum)
    return r if r else _num(typ)


def _move_in(text: str) -> str | None:
    t = text.strip()
    if not t:
        return None
    m = re.search(r"\d{4}-\d{2}-\d{2}", t)
    if t.casefold().startswith("omgående") or not m:
        return t.split(" - ")[0]
    return m.group(0)


def _city(row) -> str | None:
    """Orten står bara i kartlänken (…query=Gatan%2B1%2B70366%2BÖREBRO)."""
    for a in row.css("a[href*='google.com/maps']"):
        q = parse_qs(urlsplit(a.attributes.get("href") or "").query).get("query")
        if q:
            words = unquote_plus(q[0]).replace("+", " ").split()
            tail = [w for w in words if not w.isdigit()][-1:] if words else []
            if tail:
                return tail[0].capitalize()
    return None


def parse_page(html: str, *, name: str, base: str, landlord: str) -> tuple[list[Listing], int]:
    """Returnerar (annonser på sidan, högsta sidnummer i bläddringen)."""
    tree = HTMLParser(html)
    table = tree.css_first("#lediga-table-container table.datatable")
    if table is None:
        raise ValueError(f"{landlord}: hittade inte tabellen med lediga objekt (layoutändring?)")
    headers = [th.text(strip=True).casefold() for th in table.css("thead th")]
    need = {"typ", "rum", "area", "adress", "område", "periodhyra", "tillgänglig"}
    if not need <= set(headers):
        raise ValueError(f"{landlord}: oväntade kolumner {headers}")
    col = {h: i for i, h in enumerate(headers)}
    out = []
    for row in table.css("tbody tr"):
        cells = row.css("td")
        if len(cells) < len(headers):
            continue
        get = lambda h: cells[col[h]].text(strip=True)  # noqa: E731
        typ = get("typ")
        if any(w in typ.casefold() for w in _NOT_HOMES):
            continue
        city = _city(row)
        if city and city.casefold() != "örebro":
            continue
        link = cells[col["adress"]].css_first("a")
        href = link.attributes.get("href") if link else None
        if not href:
            continue
        q = parse_qs(urlsplit(href).query)
        hoid, raknare = q.get("hoid", [""])[0], q.get("raknare", ["1"])[0]
        if not hoid:
            continue
        rent = _num(get("periodhyra"))
        area = get("område") or None
        out.append(Listing(
            id=f"{name}:{hoid}-{raknare}",
            source=name,
            url=urljoin(base, LIST_PATH + "&" + urlencode({"hoid": hoid, "raknare": raknare})),
            address=get("adress"),
            area=area,
            rooms=_rooms(typ, get("rum")),
            size_m2=_num(get("area")),
            rent_sek=int(round(rent)) if rent is not None else None,
            move_in=_move_in(get("tillgänglig")),
            apply_by=None,
            landlord=landlord,
            text=f"{get('adress')} {typ} {area or ''}".strip(),
        ))
    pages = [int(p) for p in re.findall(r"[?&]pageno=(\d+)", html)]
    return out, max(pages, default=1)


class RealportalSource:
    is_aggregator = False
    allow_empty = True  # parse_page kastar själv om tabellen saknas

    def __init__(self, client: PoliteClient, *, name: str, label: str, base: str, landlord: str) -> None:
        self.client = client
        self.name, self.label, self.base, self.landlord = name, label, base, landlord
        self.search_url = base + LIST_PATH

    def fetch(self) -> list[Listing]:
        out: list[Listing] = []
        last = 1
        page = 1
        while page <= min(last, MAX_PAGES):
            html = self.client.get_text(f"{self.search_url}&pageno={page}")
            items, max_page = parse_page(html, name=self.name, base=self.base, landlord=self.landlord)
            out += items
            last = max(last, max_page)
            page += 1
        return out

    def enrich(self, listings: list[Listing]) -> None:
        pass


def husherren(client: PoliteClient) -> RealportalSource:
    return RealportalSource(client, name="husherren", label="Husherren",
                            base="https://husherren.realportal.nu", landlord="Husherren")


def sjoborgs(client: PoliteClient) -> RealportalSource:
    return RealportalSource(client, name="sjoborgs", label="Sjöborgs",
                            base="https://farao.realportal.nu", landlord="Sjöborgs")
