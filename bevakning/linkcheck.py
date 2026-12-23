"""Länkkoll: laddar varje hyresvärds hemsida en gång och visar om den svarar.

Körs manuellt: Actions → Länkkoll → Run workflow (eller `python -m bevakning.linkcheck`).
Kolumnen "Bevakas via" säger var bevakningen läser hyresvärdens lediga lägenheter.
"""
from __future__ import annotations

import os

import httpx

from .http import USER_AGENT

# (hyresvärd, hemsida, bevakas via)
LANDLORDS = [
    ("Alvar Petterssons", "https://www.alvarpetterssons.se/", "egen lista"),
    ("Asplunds fastigheter", "https://asplundsfastigheter.se/", "Boio"),
    ("Behrn Fastigheter", "https://behrn.se/hyresledigt/", "egen lista"),
    ("Boet bostad", "https://boetbostad.se/", "HomeQ"),
    ("Botrygg", "https://www.botrygg.se/", "Boio"),
    ("Carlsson & Åqvist", "https://aqv.se/", "egen lista"),
    ("Görtz Fastigheter", "https://gortzfastigheter.se/", "egen lista"),
    ("Kornboden Fastigheter", "https://www.kornbodenfastigheter.se/", "egen lista"),
    ("Egeryds", "https://egerydsfastigheter.se/", "egen lista (annonser.egerydsfastigheter.se)"),
    ("FinFast", "https://finfast.se/", "Boio"),
    ("Holmströmsgruppen", "https://holmstromgruppen.se/", "– ingen bostadsinfo på sajten"),
    ("Husherren", "https://www.husherren.se/", "Realportal"),
    ("In Frigore", "https://infrigore.se/", "egen lista"),
    ("Ivarssons Fastigheter", "https://ivarssons.com/", "egen lista"),
    ("JE bygg", "https://www.je-bygg.se/", "egen lista"),
    ("Karaffen", "https://karaffen.com/", "egen lista"),
    ("K2A Örebro", "https://k2a.se/", "Momentum (minasidor.k2a.se)"),
    ("Lansa Fastigheter", "https://www.lansa.se/", "HomeQ"),
    ("LG Söderberg", "https://www.soderberg.se/", "Boio"),
    ("Lundbergs fastigheter", "https://www.lundbergsfastigheter.se/", "Boio"),
    ("Länsgården", "https://nybostad.lansgarden.se/", "Boio"),
    ("Melins", "https://www.melinsfastigheter.se/", "Momentum (minasidor.melinsfastigheter.se)"),
    ("O Petterssons", "https://www.opetterssonfast.se/", "egen lista"),
    ("OP fastigheter", "https://www.opfastigheter.se/", "egen lista"),
    ("PG Jönsson", "https://www.pgj.se/", "egen lista"),
    ("Profinova", "https://www.profinova.se/intresseanmalan/", "sidbevakning (startsidan)"),
    ("Ragnarssons", "https://www.ragnfast.se/", "Boio"),
    ("Systrarna Hermansson", "https://www.hermanssonfast.se/", "egen lista (content.json)"),
    ("Sjöborgs", "https://www.sjoborgsfastigheter.se/", "Realportal"),
    ("Stigsdotter", "https://stigsdotter-fastigheter.se/", "HomeQ"),
    ("Södermalmstornet", "https://sodermalmstornet.se/", "HomeQ"),
    ("Topflat", "https://topflat.se/", "egen lista"),
    ("Örhus", "https://orhus.se/", "egen lista (orhus.se/ledigt/)"),
    ("Heimstaden", "https://heimstaden.com/se/", "Boio"),
]

HINTS = ("lediga lägenheter", "hyresledigt", "lediga objekt", "intresseanmälan", "homeq", "boio",
         "momentum", "realportal", "minasidor")


def check(client: httpx.Client, url: str) -> tuple[str, str]:
    try:
        r = client.get(url)
    except httpx.HTTPError as e:
        return "FEL", f"{type(e).__name__}: {e}"[:120]
    text = r.text.casefold()
    hints = [h for h in HINTS if h in text]
    moved = "" if str(r.url).rstrip("/") == url.rstrip("/") else f" → {r.url}"
    status = "OK" if r.status_code < 400 else "FEL"
    return status, f"HTTP {r.status_code}{moved}; nämner: {', '.join(hints) or '–'}"


def main() -> int:
    rows, bad = [], 0
    with httpx.Client(timeout=30, follow_redirects=True,
                      headers={"User-Agent": USER_AGENT, "Accept-Language": "sv-SE"}) as client:
        for name, url, via in LANDLORDS:
            status, detail = check(client, url)
            bad += status != "OK"
            rows.append(f"| {status} | {name} | {url} | {via} | {detail} |")
            print(f"{status:3} {name}: {detail}  [{via}]", flush=True)
    table = "\n".join(["| | Hyresvärd | Länk | Bevakas via | Svar |", "|---|---|---|---|---|", *rows])
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"## Länkkoll: {len(rows) - bad} av {len(rows)} svarar\n\n{table}\n")
    print(f"\n{len(rows) - bad} av {len(rows)} svarar.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
