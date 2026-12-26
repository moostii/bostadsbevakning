"""Mindre hyresvärdar i Örebro med en egen "lediga lägenheter"-sida i vanlig HTML.

Varje parser läser en sida och kontrollerar först att sidans struktur (ett
"ankare") finns kvar. Saknas ankaret kastas ett fel → varning i ntfy. Finns
ankaret men inga annonser är det normalt (allow_empty) – små värdar har ofta
inget ledigt.
"""
from __future__ import annotations

import hashlib
import json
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


def page_hint(text: str) -> str:
    """Kort beskrivning av en sida som inte gick att tolka (titel + början), för felmeddelanden."""
    tree = HTMLParser(text or "")
    title = tree.css_first("title")
    body = tree.body
    if body is not None:
        for n in body.css("script, style, noscript"):
            n.decompose()
    snippet = _clean(body.text(separator=" ") if body is not None else text)[:120]
    return f"titel {_clean(title.text()) if title else '–'!r}, {len(text)} tecken: {snippet!r}"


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


def parse_prislista(html: str, *, name: str, landlord: str, page_url: str) -> list[Listing]:
    """Tabellen "prislista-table" (samma webbyrå bakom Görtz och In Frigore)."""
    tree = HTMLParser(html)
    _require(tree, "table#prislista-table", landlord)
    table = tree.css_first("table#prislista-table")
    headers = [_clean(th.text()).casefold() for th in table.css("thead th")]
    col = {h: i for i, h in enumerate(headers) if h}
    if not {"rum", "boarea", "hyra", "inflytt", "adress"} <= set(col):
        raise ValueError(f"{landlord}: oväntade kolumner {headers}")
    out = []
    for row in table.css("tbody tr"):
        cells = [_clean(td.text()) for td in row.css("td")]
        if len(cells) < len(col):
            continue
        status = cells[-1].casefold() if len(cells) > len(col) else ""
        if any(w in status for w in ("uthyrd", "kontrakt", "reserv")):
            continue
        address = cells[col["adress"]]
        if "," in address and not address.casefold().endswith("örebro"):
            continue  # annan ort (In Frigore har även Eskilstuna)
        address = re.sub(r",\s*Örebro$", "", address)
        lgh = (row.attributes.get("data-lghnr") or "").strip("_") or (
            cells[col["lgh nr"]] if "lgh nr" in col else address)
        out.append(Listing(
            id=f"{name}:{lgh}", source=name,
            url=row.attributes.get("data-permalink") or page_url,
            address=address, area=None, rooms=_rooms(cells[col["rum"]]),
            size_m2=_number(cells[col["boarea"]]), rent_sek=_rent(cells[col["hyra"]]),
            move_in=cells[col["inflytt"]] or None, apply_by=None, landlord=landlord,
            text=" ".join(cells),
        ))
    return out


def parse_gortz(html: str) -> list[Listing]:
    return parse_prislista(html, name="gortz", landlord="Görtz", page_url="https://gortzfastigheter.se/hyresledigt/")


def parse_infrigore(html: str) -> list[Listing]:
    return parse_prislista(html, name="infrigore", landlord="In Frigore",
                           page_url="https://infrigore.se/lediga-lagenheter-orebro/")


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


# ---------- hyresvärdar som sällan har något ledigt ----------
# Listorna är ofta tomma. Parsern kontrollerar då bara att sidans struktur finns kvar.
# Annonskorten tolkas generöst: det som inte går att läsa ut blir ⚠️ i notisen.

_SIZE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:m²|m2|kvm)", re.I)
_RENT_RE = re.compile(r"(\d[\d .]*\d)\s*(?::-|kr)", re.I)
_ADDR_RE = re.compile(r"\b[A-ZÅÄÖÉ][a-zåäöé]+(?:[ -][A-ZÅÄÖÉa-zåäöé][a-zåäöé.]+)*\s\d+(?:\s?[A-Z]\b)?")


def _card(lines: list[str], *, name: str, landlord: str, url: str, key: str | None = None) -> Listing:
    """En annons ur fri text (annonskort, tabellrad)."""
    text = " · ".join(lines)
    m_size = _SIZE_RE.search(text)
    rents = [_rent(m.group(1)) for m in _RENT_RE.finditer(text)]
    rents = [r for r in rents if r and r >= 1000]
    m_addr = _ADDR_RE.search(text)
    move = re.search(r"(?:tillträde|inflytt|ledig från|ledig)\s*:?\s*([^·]+)", text, re.I)
    address = _clean(m_addr.group(0)) if m_addr else (lines[0] if lines else landlord)
    ident = key or hashlib.sha1(_clean(text).casefold().encode()).hexdigest()[:12]
    return Listing(
        id=f"{name}:{ident}", source=name, url=url, address=address, area=None,
        rooms=_rooms(text), size_m2=float(m_size.group(1).replace(",", ".")) if m_size else None,
        rent_sek=rents[0] if rents else None, move_in=_clean(move.group(1)) if move else None,
        apply_by=None, landlord=landlord, text=text,
    )


def parse_karaffen_list(html: str) -> list[str]:
    """Hyresledigt-sidan visar fastigheter med något ledigt; vi tar de som har bostad."""
    tree = HTMLParser(html)
    _require(tree, ".section-fastigheter", "Karaffen")
    urls = []
    for item in tree.css(".fastigheter-item"):
        if "bostad" not in (item.attributes.get("data-filtertyp") or "").split():
            continue
        a = item.css_first("a")
        if a and a.attributes.get("href"):
            urls.append(a.attributes["href"])
    return urls


def parse_karaffen_property(html: str, url: str) -> list[Listing]:
    tree = HTMLParser(html)
    title = tree.css_first("h1.entry-title")
    if title is None:
        raise ValueError(f"Karaffen: känner inte igen fastighetssidan {url}")
    street = _clean(title.text())
    slug = urlsplit(url).path.strip("/").rsplit("/", 1)[-1]
    out = []
    for item in tree.css(".hyresledigt-list .item"):
        lgh = _clean(item.css_first(".title").text()) if item.css_first(".title") else ""
        lines = [_clean(x) for p in item.css("p") for x in p.text(separator="\n").split("\n")]
        lines = [x for x in lines if x and x != "Intresseanmälan"]
        if not _is_home(" ".join(lines)) or not _rooms(" ".join(lines)):
            continue  # lokal/förråd i samma fastighet
        l = _card(lines, name="karaffen", landlord="Karaffen", url=url, key=f"{slug}-{lgh or len(out)}")
        l.address = street
        l.move_in = _labelled(lines, "Tillträde") or l.move_in
        l.rent_sek = _rent(_labelled(lines, "Hyra")) or l.rent_sek
        out.append(l)
    return out


def parse_jebygg(html: str) -> list[Listing]:
    """Lista med rubriker ("Skolgatan 16 B, 3 ROK i Örebro"); hyra och yta i enrich_jebygg()."""
    tree = HTMLParser(html)
    _require(tree, ".jet-woo-products", "JE bygg")
    out = []
    for item in tree.css(".jet-woo-products__item"):
        link = item.css_first(".jet-woo-product-title a")
        if link is None:
            continue
        title = _clean(link.text())
        if "student" in title.casefold() or not _is_home(title):
            continue
        address = re.split(r",|\s+\d+\s*ROK", title, maxsplit=1, flags=re.I)[0].strip()
        out.append(Listing(
            id=f"jebygg:{item.attributes.get('data-product-id') or title}", source="jebygg",
            url=link.attributes.get("href") or "", address=address, area=None, rooms=_rooms(title),
            size_m2=None, rent_sek=None, move_in=None, apply_by=None, landlord="JE bygg", text=title,
        ))
    return out


def enrich_jebygg(listing: Listing, html: str) -> None:
    tree = HTMLParser(html)
    body = tree.css_first("main") or tree.body
    lines = [_clean(x) for x in (body.text(separator="\n") if body else "").split("\n")]
    lines = [x for x in lines if x]
    def after(label: str) -> str | None:
        for i, x in enumerate(lines[:-1]):
            if x.casefold().rstrip(":") == label.casefold():
                return lines[i + 1]
        return None
    listing.size_m2 = _number(after("Yta")) or listing.size_m2
    listing.rent_sek = _rent(after("Månadshyra")) or listing.rent_sek
    listing.move_in = after("Inflytt") or listing.move_in
    listing.rooms = _rooms(after("Antal rum")) or listing.rooms
    listing.text = " ".join([listing.text or "", *lines[:80]])


def parse_kornboden(html: str) -> list[Listing]:
    """Squarespace-blogg: varje ledig lägenhet är ett inlägg under /lediga-lgh-orebro/."""
    tree = HTMLParser(html)
    _require(tree, ".blog-list", "Kornboden")
    out = []
    for art in tree.css(".blog-list article"):
        link = art.css_first(".blog-title a")
        if link is None:
            continue
        href = link.attributes.get("href") or ""
        lines = [_clean(link.text())]
        excerpt = art.css_first(".blog-excerpt")
        if excerpt:
            lines.append(_clean(excerpt.text()))
        cats = [_clean(c.text()) for c in art.css(".blog-meta-primary .blog-categories")]
        if cats and "lägenhet" not in " ".join(cats).casefold():
            continue
        title = lines[0]  # "2:a - Sundbyvägen 28, Strängnäs"
        l = _card(lines + cats, name="kornboden", landlord="Kornboden",
                  url=urljoin("https://www.kornbodenfastigheter.se/", href),
                  key=urlsplit(href).path.strip("/").rsplit("/", 1)[-1])
        m = re.match(r"\s*(\d+(?:[.,]5)?)\s*:\s*[ao]\b", title)
        if m:
            l.rooms = float(m.group(1).replace(",", "."))
        parts = re.split(r"\s+[–-]\s+", title, maxsplit=1)
        if len(parts) == 2:
            l.address = re.sub(r",\s*Örebro$", "", parts[1].strip())
        out.append(l)
    return out


def parse_egeryds(html: str) -> list[Listing]:
    """annonser.egerydsfastigheter.se – lägenhetsfliken. Räknaren "N lediga" används som kontroll."""
    tree = HTMLParser(html)
    nav = tree.css_first("nav[aria-label='Typ av objekt']")
    m = re.search(r"Lägenheter\D{0,20}?(\d+)\s*lediga", _clean(nav.text())) if nav else None
    if m is None:
        raise ValueError("Egeryds: hittade inte flikarna/antalet lediga lägenheter (layoutändring?)")
    expected = int(m.group(1))
    out, total = [], 0
    for art in tree.css("main article"):
        badge, link = art.css_first("p"), art.css_first("h3 a")
        if badge is None or link is None:
            continue
        kind_city = [_clean(sp.text()) for sp in badge.iter() if sp.tag == "span"]  # ["Lägenhet", "· , Örebro"]
        if not kind_city or kind_city[0].casefold() != "lägenhet":
            continue
        total += 1
        if "örebro" not in " ".join(kind_city[1:]).casefold():
            continue  # Karlskoga/Eskilstuna
        addr_p = link.parent.next
        while addr_p is not None and addr_p.tag != "p":
            addr_p = addr_p.next
        address, _, area = _clean(addr_p.text() if addr_p else "").partition(",")
        facts = [_clean(li.text()) for li in art.css("ul li")]
        lines = [_clean(x) for x in art.text(separator="\n").split("\n")]
        lines = [x for x in lines if x and x not in {",", "·"}]
        href = link.attributes.get("href") or ""
        l = _card(lines, name="egeryds", landlord="Egeryds",
                  url=urljoin("https://annonser.egerydsfastigheter.se/", href), key=href.rsplit("/", 1)[-1] or None)
        l.address = address.strip() or l.address
        l.area = area.strip() or None
        l.rooms = _rooms(" ".join(facts)) or l.rooms
        when = art.css_first("p span.whitespace-nowrap")
        l.move_in = _clean(when.text()) if when else l.move_in
        out.append(l)
    if expected and not total:
        raise ValueError(f"Egeryds: sidan säger {expected} lediga men inga annonser kändes igen")
    return out


def parse_opettersson(html: str) -> list[Listing]:
    tree = HTMLParser(html)
    section = tree.css_first("section#lediga")
    grid = section.css_first("div.grid") if section else None
    if grid is None:
        raise ValueError("O Petterssons: hittade inte avsnittet Lediga objekt (layoutändring?)")
    out = []
    for card in grid.iter():
        lines = [_clean(x) for x in card.text(separator="\n").split("\n")]
        lines = [x for x in lines if x]
        if not lines or not _is_home(" ".join(lines)):
            continue
        a = card if card.tag == "a" else card.css_first("a")
        href = a.attributes.get("href") if a is not None else None
        out.append(_card(lines, name="opettersson", landlord="O Petterssons",
                         url=urljoin("https://opetterssonfast.se/", href or "#lediga")))
    return out


def parse_topflat(html: str) -> list[Listing]:
    """Tabellraden "Lägenheter i Örebro:" säger antingen "inga lediga" eller beskriver lägenheten."""
    tree = HTMLParser(html)
    for row in tree.css("tr"):
        cells = [_clean(td.text()) for td in row.css("td")]
        if len(cells) >= 2 and cells[0].casefold().startswith("lägenheter i örebro"):
            desc = cells[1]
            if re.search(r"inga lediga", desc, re.I):
                return []
            lines = [c for c in cells[1:] if c and c != "." and c != "Intresseanmälan"]
            return [_card(lines, name="topflat", landlord="Topflat", url="https://topflat.se/")]
    raise ValueError("Topflat: hittade inte raden \"Lägenheter i Örebro\" (layoutändring?)")


# ---------- Systrarna Hermansson, Örhus, Profinova ----------

HERMANSSON = "https://www.hermanssonfast.se/"


def parse_hermansson(data: object) -> list[Listing]:
    """content.json – samma fil som hermanssonfast.se själv laddar för att visa "Lediga lägenheter"."""
    if not isinstance(data, dict) or not isinstance(data.get("vacancies"), list):
        raise ValueError("Systrarna Hermansson: content.json saknar listan 'vacancies' (layoutändring?)")
    out = []
    for v in data["vacancies"]:
        if not isinstance(v, dict) or not v.get("id") or (v.get("city") or "").casefold() != "örebro":
            continue
        kind = " ".join(str(x) for x in (v.get("type"), v.get("kind")) if x)
        if not _is_home(kind):
            continue
        access = v.get("access")
        move_in = "Snarast" if access == "now" else (f"{access} eller senare" if access and v.get("later") else access)
        rooms = v.get("rooms")
        out.append(Listing(
            id=f"hermansson:{v['id']}", source="hermansson",
            url=f"{HERMANSSON}#objekt-{str(v['id']).lower()}",
            address=_clean(v.get("address") or ""), area=None,
            rooms=float(rooms) if isinstance(rooms, (int, float)) else _rooms(kind),
            size_m2=_number(str(v.get("area") or "")), rent_sek=v.get("rent") if isinstance(v.get("rent"), int) else None,
            move_in=move_in, apply_by=None, landlord="Systrarna Hermansson",
            text=" ".join([kind, *(str(n) for n in v.get("notes") or []), str(v.get("rentNote") or "")]),
        ))
    return out


class HermanssonSource:
    name = "hermansson"
    label = "Systrarna Hermansson"
    is_aggregator = False
    allow_empty = True
    search_url = f"{HERMANSSON}#lediga-objekt"

    def __init__(self, client: PoliteClient) -> None:
        self.client = client

    def fetch(self) -> list[Listing]:
        text = self.client.get_text(f"{HERMANSSON}content.json")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise ValueError(f"Systrarna Hermansson: content.json var inte JSON – fick {page_hint(text)}") from None
        return parse_hermansson(data)

    def enrich(self, listings: list[Listing]) -> None:
        pass


_BOILERPLATE = re.compile(r"intresseanmälan|kontakta oss|frågor till oss|info@", re.I)


def parse_orhus(html: str) -> list[Listing]:
    """orhus.se/ledigt/: rubriken "Lediga lägenheter i Örebro" följs av "Just nu finns inga lediga objekt"
    eller av lägenheterna. Varje stycke under rubriken blir en annons."""
    tree = HTMLParser(html)
    head = next((h for h in tree.css("h1, h2, h3") if "lediga lägenheter" in h.text().casefold()), None)
    if head is None:
        raise ValueError("Örhus: hittade inte rubriken \"Lediga lägenheter i Örebro\" (layoutändring?)")
    paras = [_clean(p.text()) for p in head.parent.css("p, li")]
    if any("inga lediga" in x.casefold() for x in paras):
        return []
    return [_card([x], name="orhus", landlord="Örhus", url="https://orhus.se/ledigt/")
            for x in paras if x and not _BOILERPLATE.search(x)]


def parse_mentions(html: str, *, name: str, landlord: str, url: str, must_contain: str) -> list[Listing]:
    """Sidor utan lista: varje textrad som nämner "ledig" blir en "annons". Nya rader ger notis."""
    tree = HTMLParser(html)
    body = tree.body
    if body is None or must_contain.casefold() not in body.text().casefold():
        raise ValueError(f"{landlord}: känner inte igen sidan (layoutändring?)")
    for n in body.css("script, style, noscript, form, nav, header, footer"):
        n.decompose()
    lines = [_clean(x) for x in body.text(separator="\n").split("\n")]
    hits = [x for x in dict.fromkeys(lines) if re.search(r"\bledig", x, re.I) and len(x) > 20]
    return [_card([x], name=name, landlord=landlord, url=url) for x in hits if _is_home(x)]


def parse_profinova(html: str) -> list[Listing]:
    return parse_mentions(html, name="profinova", landlord="Profinova", url="https://www.profinova.se/",
                          must_contain="Profinova")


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
        html = self.client.get_text(self.search_url)
        try:
            return self._parse(html)
        except ValueError as e:
            raise ValueError(f"{e} – fick {page_hint(html)}") from None

    def enrich(self, listings: list[Listing]) -> None:
        if self._enrich_one is None:
            return
        for listing in listings:
            try:
                self._enrich_one(listing, self.client.get_text(listing.url))
            except Exception as e:  # en trasig annonssida ska inte stoppa körningen
                log.warning("%s: kunde inte läsa detaljer för %s: %s", self.label, listing.url, e)


class KaraffenSource(HtmlListSource):
    """Listan visar fastigheter; lägenheterna står på varje fastighetssida."""

    def __init__(self, client: PoliteClient) -> None:
        super().__init__(client, name="karaffen", label="Karaffen", url="https://karaffen.com/hyresledigt/",
                         parse=parse_karaffen_list)  # type: ignore[arg-type]

    def fetch(self) -> list[Listing]:
        out: list[Listing] = []
        html = self.client.get_text(self.search_url)
        try:
            urls = parse_karaffen_list(html)
        except ValueError as e:
            raise ValueError(f"{e} – fick {page_hint(html)}") from None
        for url in urls:
            out += parse_karaffen_property(self.client.get_text(url), url)
        return out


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
        # Har sällan något ledigt
        KaraffenSource(client),
        S(client, name="infrigore", label="In Frigore", url="https://infrigore.se/lediga-lagenheter-orebro/",
          parse=parse_infrigore),
        S(client, name="egeryds", label="Egeryds", url="https://annonser.egerydsfastigheter.se/",
          parse=parse_egeryds),
        S(client, name="kornboden", label="Kornboden", url="https://www.kornbodenfastigheter.se/lediga-lgh-orebro",
          parse=parse_kornboden),
        S(client, name="jebygg", label="JE bygg", url="https://www.je-bygg.se/lediga-lagenheter-i-orebro/",
          parse=parse_jebygg, enrich_one=enrich_jebygg),
        S(client, name="opettersson", label="O Petterssons", url="https://opetterssonfast.se/",
          parse=parse_opettersson),
        S(client, name="topflat", label="Topflat", url="https://topflat.se/", parse=parse_topflat),
        HermanssonSource(client),  # type: ignore[list-item]
        S(client, name="orhus", label="Örhus", url="https://orhus.se/ledigt/", parse=parse_orhus),
        S(client, name="profinova", label="Profinova", url="https://www.profinova.se/", parse=parse_profinova),
    ]
