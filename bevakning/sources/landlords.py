"""Mindre hyresvärdar i Örebro med en egen "lediga lägenheter"-sida i vanlig HTML.

Varje parser läser en sida och kontrollerar först att sidans struktur (ett
"ankare") finns kvar. Saknas ankaret kastas ett fel → varning i ntfy. Finns
ankaret men inga annonser är det normalt (allow_empty) – små värdar har ofta
inget ledigt.
"""
from __future__ import annotations

import logging
import re
from typing import Callable
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from ..http import PoliteClient
from ..models import Listing

log = logging.getLogger(__name__)

_NOT_HOMES = ("förråd", "garage", "p-plats", "parkering", "lokal", "kontor", "carport")


# ---------- gemensamma hjälpfunktioner ----------

def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ")).strip()


def _number(text: str | None) -> float | None:
    """Första talet i texten, med mellanslag eller punkt som tusentalsavgränsare:
    "8 965 kr" -> 8965, "10.525 kr" -> 10525, "35,8 kvm" -> 35.8."""
    t = re.sub(r"(?<=\d)\.(?=\d{3}(?!\d))", "", _clean(text))
    m = re.search(r"\d[\d ]*(?:[.,]\d+)?", t)
    if not m:
        return None
    return float(m.group(0).replace(" ", "").replace(",", "."))


def _rent(text: str | None) -> int | None:
    n = _number(text)
    return int(round(n)) if n is not None else None


def _rooms(text: str | None) -> float | None:
    """"2 rok", "1 rkv", "1rok", "2 rum och kök", "1 ½ rok", "Antal rum: 2"."""
    t = _clean(text).casefold()
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(½)?\s*(?:rok|rkv|rk\b|rum|r\.?o\.?k)", t)
    if not m:
        return None
    n = float(m.group(1).replace(",", "."))
    return n + 0.5 if m.group(2) else n


def _date(text: str | None) -> str | None:
    t = _clean(text)
    m = re.search(r"\d{4}-\d{2}-\d{2}", t)
    return m.group(0) if m else (t or None)


def _labelled(items: list[str], label: str) -> str | None:
    """Värdet efter "Etikett:" i en lista av textrader."""
    for it in items:
        if it.casefold().startswith(label.casefold() + ":"):
            return it.split(":", 1)[1].strip()
    return None


def _require(tree: HTMLParser, selector: str, label: str) -> None:
    if tree.css_first(selector) is None:
        raise ValueError(f"{label}: hittade inte {selector!r} på sidan (layoutändring?)")


def _is_home(*texts: str | None) -> bool:
    hay = " ".join(t or "" for t in texts).casefold()
    return not any(w in hay for w in _NOT_HOMES)


# ---------- parsers, en per hyresvärd ----------

def parse_alvar(html: str) -> list[Listing]:
    tree = HTMLParser(html)
    _require(tree, ".lediga-objekt-list", "Alvar Petterssons")
    out = []
    for item in tree.css(".ledigt-objekt-item"):
        if item.attributes.get("data-objekttyp") != "lagenhet":
            continue
        link = item.css_first("a.ledigt-objekt-link")
        href = link.attributes.get("href") if link else None
        if not href:
            continue
        objekt = parse_qs(urlsplit(href).query).get("objekt", [href])[0]
        meta = [_clean(d.text()) for d in item.css(".ledigt-objekt-meta > div")]
        rooms = next((m for m in meta if _rooms(m) is not None), None)
        size = next((m for m in meta if "kvm" in m and m is not rooms), None)
        rent = next((m for m in meta if "kr" in m), None)
        ledig = next((m for m in meta if m.casefold().startswith("ledig")), None)
        address = _clean(item.css_first("h3").text()) if item.css_first("h3") else ""
        area_node = item.css_first(".ledigt-objekt-area")
        out.append(Listing(
            id=f"alvar:{objekt}", source="alvar", url=href, address=address,
            area=_clean(area_node.text()) if area_node else None,
            rooms=_rooms(rooms), size_m2=_number(size), rent_sek=_rent(rent),
            move_in=_date(ledig.split(" ", 1)[1]) if ledig and " " in ledig else None,
            apply_by=None, landlord="Alvar Petterssons", text=" ".join([address, *meta]),
        ))
    return out


def parse_behrn(html: str) -> list[Listing]:
    tree = HTMLParser(html)
    _require(tree, ".objects", "Behrn")
    out = []
    for obj in tree.css(".objects .object"):
        if obj.attributes.get("data-type") != "bostad":
            continue
        title_node = obj.css_first(".object--title")
        if title_node and "student" in title_node.text().casefold():
            continue  # studentbostäder har särskilda krav (som hos ÖBO/HomeQ)
        link = obj.css_first("a")
        href = link.attributes.get("href") if link else None
        if not href:
            continue
        title = _clean(obj.css_first(".object--title").text()) if obj.css_first(".object--title") else ""
        meta = [_clean(li.text()) for li in obj.css(".object--meta li")]
        rooms = _labelled(meta, "Rum")
        out.append(Listing(
            id="behrn:" + urlsplit(href).path.strip("/").rsplit("/", 1)[-1], source="behrn", url=href,
            address=title, area=None,
            rooms=_number(rooms) if rooms else None,
            size_m2=_number(next((m for m in meta if m.endswith("kvm")), None)),
            rent_sek=_rent(_labelled(meta, "Hyra")),
            move_in=_date(_labelled(meta, "Tillträde")), apply_by=None, landlord="Behrn",
            text=" ".join([title, *meta]),
        ))
    return out


def parse_gortz(html: str) -> list[Listing]:
    tree = HTMLParser(html)
    _require(tree, "table#prislista-table", "Görtz")
    table = tree.css_first("table#prislista-table")
    headers = [_clean(th.text()).casefold() for th in table.css("thead th")]
    col = {h: i for i, h in enumerate(headers) if h}
    if not {"rum", "boarea", "hyra", "inflytt", "adress"} <= set(col):
        raise ValueError(f"Görtz: oväntade kolumner {headers}")
    out = []
    for row in table.css("tbody tr"):
        cells = [_clean(td.text()) for td in row.css("td")]
        if len(cells) < len(headers):
            continue
        status = cells[-1].casefold()
        if any(w in status for w in ("uthyrd", "kontrakt", "reserv")):
            continue
        address = cells[col["adress"]].removesuffix(", Örebro")
        lgh = (row.attributes.get("data-lghnr") or "").strip("_") or cells[col.get("lgh nr", 0)]
        out.append(Listing(
            id=f"gortz:{lgh}", source="gortz",
            url=row.attributes.get("data-permalink") or "https://gortzfastigheter.se/hyresledigt/",
            address=address, area=None, rooms=_rooms(cells[col["rum"]]),
            size_m2=_number(cells[col["boarea"]]), rent_sek=_rent(cells[col["hyra"]]),
            move_in=cells[col["inflytt"]] or None, apply_by=None, landlord="Görtz",
            text=" ".join(cells),
        ))
    return out


def parse_op(html: str) -> list[Listing]:
    tree = HTMLParser(html)
    _require(tree, "#mobile-list", "OP fastigheter")
    out = []
    for card in tree.css("#mobile-list article.mobile-card"):
        a = card.attributes
        address = _clean(a.get("data-adress"))
        area = card.css_first(".mobile-omrade")
        out.append(Listing(
            id=f"op:{a.get('data-id') or a.get('data-slug')}", source="op",
            url=f"https://www.opfastigheter.se/bostader/#{a.get('data-slug') or ''}",
            address=address, area=_clean(area.text()) if area else None,
            rooms=_rooms(a.get("data-storlek")), size_m2=_number(a.get("data-yta")),
            rent_sek=_rent(a.get("data-hyra")), move_in=_clean(a.get("data-tilltrade")) or None,
            apply_by=None, landlord="OP fastigheter",
            text=" ".join(_clean(a.get(k)) for k in ("data-adress", "data-storlek", "data-fastighetsinfo", "data-ovrigt")),
        ))
    return out


def parse_pgj(html: str) -> list[Listing]:
    tree = HTMLParser(html)
    if tree.css_first(".apartments") is None and tree.css_first(".apartment-list") is None:
        raise ValueError("PG Jönsson: hittade inte lägenhetslistan (layoutändring?)")
    out = []
    for apt in tree.css("a.apartment"):
        node = lambda sel: apt.css_first(sel)  # noqa: E731
        text = lambda sel: _clean(node(sel).text()) if node(sel) else ""  # noqa: E731
        obj = text(".obj")
        room = text(".room")  # "1 rok, 44 kvm"
        address = text("h2")
        out.append(Listing(
            id=f"pgj:{obj or address}", source="pgj",
            url=urljoin("https://www.pgj.se/", quote(apt.attributes.get("href") or "", safe="/")),
            address=address, area=apt.attributes.get("data-place") or text(".place") or None,
            rooms=_rooms(room), size_m2=_number(room.split(",", 1)[1]) if "," in room else None,
            rent_sek=_rent(text(".rent")), move_in=_date(text(".move-in").removeprefix("Inflytt")),
            apply_by=None, landlord="PG Jönsson", text=" ".join([address, room, text(".description")]),
        ))
    return out


def parse_ivarssons(html: str) -> list[Listing]:
    tree = HTMLParser(html)
    if "hyreslagenheter" not in html:
        raise ValueError("Ivarssons: sidan för hyreslägenheter känns inte igen (layoutändring?)")
    out = []
    for a in tree.css("a[href*='/news/']"):
        box = a.css_first(".lediga-box")
        if box is None or box.css_first("h2") is None:
            continue
        href = a.attributes.get("href") or ""
        heading = _clean(box.css_first("h2").text())  # "2 rok, Hertig Karls Allé 22"
        address = heading.split(",", 1)[1].strip() if "," in heading else heading
        meta = [_clean(li.text()) for li in box.css(".lediga-add li")]
        if not _is_home(heading):
            continue
        rum = _labelled(meta, "Antal rum")
        out.append(Listing(
            id="ivarssons:" + urlsplit(href).path.strip("/").rsplit("/", 1)[-1], source="ivarssons", url=href,
            address=address, area=None,
            rooms=_number(rum) if rum else _rooms(heading),
            size_m2=_number(_labelled(meta, "Storlek")), rent_sek=_rent(_labelled(meta, "Hyra")),
            move_in=_labelled(meta, "Ledig"), apply_by=None, landlord="Ivarssons",
            text=" ".join([heading, *meta]),
        ))
    return out


def parse_aqv(html: str) -> list[Listing]:
    """Åqvists lista har bara rubriker ("Kungsgatan 13 – Ledig lägenhet 2 rum och kök");
    hyra, yta och område hämtas från annonssidan i enrich()."""
    tree = HTMLParser(html)
    _require(tree, ".elementor-posts-container", "Carlsson & Åqvist")
    out = []
    for art in tree.css("article.category-ledig-lagenhet"):
        link = art.css_first(".elementor-post__title a")
        if link is None:
            continue
        href = link.attributes.get("href") or ""
        title = _clean(link.text())
        address = re.split(r"\s+[–-]\s+", title, maxsplit=1)[0]
        out.append(Listing(
            id="aqv:" + urlsplit(href).path.strip("/").rsplit("/", 1)[-1], source="aqv", url=href,
            address=address, area=None, rooms=_rooms(title), size_m2=None, rent_sek=None,
            move_in=None, apply_by=None, landlord="Carlsson & Åqvist", text=title,
        ))
    return out


def enrich_aqv(listing: Listing, html: str) -> None:
    tree = HTMLParser(html)
    body = tree.css_first("main") or tree.body
    lines = [_clean(re.sub(r"^[·•\-\s]+", "", ln)) for ln in (body.text(separator="\n") if body else "").split("\n")]
    lines = [ln for ln in lines if ln]
    area = _labelled(lines, "Område")
    if area:
        listing.area = area
    listing.size_m2 = _number(_labelled(lines, "Storlek")) or listing.size_m2
    listing.rent_sek = _rent(_labelled(lines, "Hyra")) or listing.rent_sek
    listing.rooms = _rooms(_labelled(lines, "Antal rum")) or listing.rooms
    listing.move_in = _labelled(lines, "Tillträde") or listing.move_in
    listing.text = " ".join([listing.text or "", *lines[:60]])


# ---------- källklass ----------

class HtmlListSource:
    is_aggregator = False
    allow_empty = True  # parsern kastar själv om sidans struktur saknas

    def __init__(self, client: PoliteClient, *, name: str, label: str, url: str,
                 parse: Callable[[str], list[Listing]],
                 enrich_one: Callable[[Listing, str], None] | None = None) -> None:
        self.client = client
        self.name, self.label, self.search_url = name, label, url
        self._parse = parse
        self._enrich_one = enrich_one

    def fetch(self) -> list[Listing]:
        return self._parse(self.client.get_text(self.search_url))

    def enrich(self, listings: list[Listing]) -> None:
        if self._enrich_one is None:
            return
        for listing in listings:
            try:
                self._enrich_one(listing, self.client.get_text(listing.url))
            except Exception as e:  # en trasig annonssida ska inte stoppa körningen
                log.warning("%s: kunde inte läsa detaljer för %s: %s", self.label, listing.url, e)


def landlord_sources(client: PoliteClient) -> list[HtmlListSource]:
    S = HtmlListSource
    return [
        S(client, name="alvar", label="Alvar Petterssons", url="https://www.alvarpetterssons.se/hyresledigt/",
          parse=parse_alvar),
        S(client, name="behrn", label="Behrn", url="https://behrn.se/hyresledigt/", parse=parse_behrn),
        S(client, name="gortz", label="Görtz", url="https://gortzfastigheter.se/hyresledigt/", parse=parse_gortz),
        S(client, name="op", label="OP fastigheter", url="https://www.opfastigheter.se/bostader/", parse=parse_op),
        S(client, name="pgj", label="PG Jönsson", url="https://www.pgj.se/sok-bostad-p-plats/", parse=parse_pgj),
        S(client, name="ivarssons", label="Ivarssons", url="https://ivarssons.com/?category__=hyreslagenheter",
          parse=parse_ivarssons),
        S(client, name="aqv", label="Carlsson & Åqvist", url="https://aqv.se/hyresledigt/",
          parse=parse_aqv, enrich_one=enrich_aqv),
    ]
