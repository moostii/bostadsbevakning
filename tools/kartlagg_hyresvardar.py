"""Tillfällig kartläggning: hur publicerar varje hyresvärd lediga lägenheter?
Körs på GitHub Actions (grenen claude/…), aldrig på main. Max ~1 anrop/s per sajt."""
from __future__ import annotations

import re
import time
from urllib.parse import urljoin, urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

UA = "bostadsbevakning/0.1 (privat bevakning av lediga hyreslagenheter; max 1 anrop/s)"
SITES = [
    ("Boet bostad", "https://boetbostad.se/"),
    ("Lansa", "https://www.lansa.se/"),
    ("Stigsdotter", "https://stigsdotter-fastigheter.se/"),
    ("Behrn", "https://behrn.se/hyresledigt/"),
    ("JE bygg", "https://www.je-bygg.se/"),
    ("Holmströmsgruppen", "https://holmstromgruppen.se/"),
    ("K2A", "https://k2a.se/"),
    ("HomeQ", "https://www.homeq.se/"),
    ("Alvar Petterssons", "https://www.alvarpetterssons.se/"),
    ("Carlsson & Åqvist", "https://aqv.se/"),
    ("Görtz", "https://gortzfastigheter.se/"),
    ("Kornboden", "https://www.kornbodenfastigheter.se/"),
    ("Egeryds", "https://egerydsfastigheter.se/"),
    ("Husherren", "https://www.husherren.se/"),
    ("In Frigore", "https://infrigore.se/"),
    ("Ivarssons", "https://ivarssons.com/"),
    ("Karaffen", "https://karaffen.com/"),
    ("Melins", "https://www.melinsfastigheter.se/"),
    ("O Petterssons", "https://www.opetterssonfast.se/"),
    ("OP fastigheter", "https://www.opfastigheter.se/"),
    ("PG Jönsson", "https://www.pgj.se/"),
    ("Profinova", "https://www.profinova.se/"),
    ("Systrarna Hermansson", "https://www.hermanssonfast.se/"),
    ("Sjöborgs", "https://www.sjoborgsfastigheter.se/"),
    ("Södermalmstornet", "https://sodermalmstornet.se/"),
    ("Topflat", "https://topflat.se/"),
    ("Örhus", "https://orhus.se/"),
]
LINK_KEY = re.compile(r"ledig|hyresledig|lägenhet|lagenhet|bostäder|bostad|uthyrning|att hyra|sök|intresse|homeq|momentum|vitec|qasa", re.I)
VACANCY_KEY = re.compile(r"ledig|hyresledig|uthyrning|lediga|sök bostad|sok-bostad|att hyra|bostäder|lagenheter|lägenheter", re.I)
PLATFORMS = ["homeq", "momentum", "vitec", "qasa", "blocket", "bostadsportal", "hyresgastportal", "fastighetsagarna",
             "boplats", "wpcf7", "gravityform", "<iframe", "__next_data__", "wix.com", "squarespace", "sitevision",
             "episerver", "hemnet", "boappa", "ledigalagenheter", "objektvy", "momentum.se", "vitecnet"]
ROOMS = re.compile(r"\b\d\s*(?:rok|r\.o\.k|rum)\b", re.I)
RENT = re.compile(r"\d[\d\s]{2,}\s*(?:kr|:-)", re.I)
SIZE = re.compile(r"\b\d{2,3}\s*(?:m²|m2|kvm)\b", re.I)

client = httpx.Client(headers={"User-Agent": UA, "Accept-Language": "sv-SE"}, timeout=20, follow_redirects=True)


def get(url: str) -> httpx.Response:
    time.sleep(1.1)
    return client.get(url)


def counts(text: str) -> str:
    return f"rum/rok={len(ROOMS.findall(text))} hyra={len(RENT.findall(text))} yta={len(SIZE.findall(text))}"


def platforms(html: str) -> list[str]:
    low = html.lower()
    return [p for p in PLATFORMS if p in low]


def survey(name: str, url: str, browser) -> None:
    print(f"\n=== {name} — {url}")
    try:
        r = get(url)
    except Exception as e:
        print(f"  START: FEL {type(e).__name__}: {e}")
        return
    tree = HTMLParser(r.text)
    title = tree.css_first("title")
    print(f"  START: {r.status_code} {r.url} · {len(r.text)} B · titel: {(title.text(strip=True) if title else '')[:80]}")
    print(f"  plattformar: {platforms(r.text)} · {counts(tree.body.text(separator=' ') if tree.body else '')}")
    try:
        rb = get(urljoin(str(r.url), "/robots.txt"))
        dis = [l.strip() for l in rb.text.splitlines() if l.lower().startswith(("disallow", "user-agent"))][:10]
        print(f"  robots ({rb.status_code}): {dis}")
    except Exception as e:
        print(f"  robots: FEL {e}")
    host = urlsplit(str(r.url)).hostname
    links, cands = [], []
    for a in tree.css("a[href]"):
        href = urljoin(str(r.url), a.attributes.get("href") or "")
        text = " ".join((a.text(strip=True) or "").split())[:40]
        if href.startswith(("mailto:", "tel:")) or not (LINK_KEY.search(text) or LINK_KEY.search(href)):
            continue
        if (text, href) in links:
            continue
        links.append((text, href))
        if VACANCY_KEY.search(text + " " + href) and href.rstrip("/") != str(r.url).rstrip("/") and href not in cands:
            cands.append(href)
    for t, h in links[:12]:
        print(f"    länk: {t!r} → {h}")
    target = cands[0] if cands else str(r.url)
    for c in cands[:2]:
        try:
            rc = get(c)
            tc = HTMLParser(rc.text)
            body = tc.body.text(separator=" ") if tc.body else ""
            ifr = [i.attributes.get("src") for i in tc.css("iframe")][:3]
            m = ROOMS.search(body)
            snip = " ".join(body[max(0, m.start() - 120): m.start() + 120].split()) if m else ""
            print(f"  KANDIDAT {rc.status_code} {rc.url} · {counts(body)} · plattf {platforms(rc.text)} · iframes {ifr}")
            if snip:
                print(f"    utdrag: {snip[:240]}")
        except Exception as e:
            print(f"  KANDIDAT {c}: FEL {e}")
    # JS-renderat: syns fler annonser när sidan körs i en webbläsare? Vilka JSON-API:er anropas?
    try:
        page = browser.new_page(user_agent=UA)
        apis: list[str] = []
        page.on("response", lambda resp: apis.append(resp.url) if "json" in (resp.headers.get("content-type") or "") else None)
        page.goto(target, wait_until="networkidle", timeout=25000)
        text = page.inner_text("body")
        print(f"  RENDERAD {target} · {counts(text)}")
        for a in [u for u in apis if host and "google" not in u and "cookie" not in u.lower()][:6]:
            print(f"    json-anrop: {a[:160]}")
        page.close()
    except Exception as e:
        print(f"  RENDERAD: FEL {type(e).__name__}: {str(e)[:120]}")


def main() -> None:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            browser = p.chromium.launch(headless=True)
        for name, url in SITES:
            survey(name, url, browser)
        browser.close()


if __name__ == "__main__":
    main()
