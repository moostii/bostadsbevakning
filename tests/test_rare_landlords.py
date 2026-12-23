"""Hyresvärdar som sällan har något ledigt (Karaffen, In Frigore, Egeryds, Kornboden, JE bygg,
O Petterssons, Topflat). Tomma sidor ska ge [] utan fel; ändrad layout ska ge fel."""
from pathlib import Path

import pytest

from bevakning.sources import landlords as L

FIX = Path(__file__).parent / "fixtures"


def page(name):
    return (FIX / f"{name}.html").read_text(encoding="utf-8")


def test_karaffen_list_only_properties_with_homes():
    urls = L.parse_karaffen_list(page("karaffen"))
    assert len(urls) == 6  # lokaler och parkering hoppas över
    assert "https://karaffen.com/fastighet/ekersgatan-21/" in urls
    assert not any("parkering" in u or "drottninggatan" in u for u in urls)


def test_karaffen_property():
    [l] = L.parse_karaffen_property(page("karaffen_property"), "https://karaffen.com/fastighet/ekersgatan-21/")
    assert (l.id, l.address, l.rooms, l.size_m2, l.rent_sek, l.move_in) == (
        "karaffen:ekersgatan-21-1101", "Ekersgatan 21", 2, 57, 8897, "1/4")


def test_karaffen_source_follows_property_links():
    class Client:
        def get_text(self, url):
            return page("karaffen") if url.endswith("/hyresledigt/") else page("karaffen_property")
    src = L.KaraffenSource(Client())
    listings = src.fetch()
    assert len(listings) == 6 and all(l.source == "karaffen" for l in listings)


def test_infrigore_empty_and_rows():
    assert L.parse_infrigore(page("infrigore")) == []
    rows = ('<tr><td>2 rok</td><td>61 m²</td><td>9 450 kr</td><td>2027-03-01</td><td>2</td><td>1201</td>'
            '<td>Fabriksgatan 12, Örebro</td></tr>'
            '<tr><td>3 rok</td><td>80 m²</td><td>11 000 kr</td><td>Omgående</td><td>1</td><td>1101</td>'
            '<td>Kungsgatan 1, Eskilstuna</td></tr>')
    html = page("infrigore").replace("<tbody>", "<tbody>" + rows, 1)
    [l] = L.parse_infrigore(html)  # Eskilstuna hoppas över
    assert (l.id, l.address, l.rooms, l.size_m2, l.rent_sek, l.move_in, l.landlord) == (
        "infrigore:1201", "Fabriksgatan 12", 2, 61, 9450, "2027-03-01", "In Frigore")


def test_egeryds_empty():
    assert L.parse_egeryds(page("egeryds")) == []


def test_egeryds_cards():
    # Lokalfliken har samma kort som lägenhetsfliken; byt typen för att få lägenhetskort.
    html = page("egeryds_premises").replace("<span>Lokal</span>", "<span>Lägenhet</span>").replace(
        "<li>Kontor</li>", "<li>2 rok</li>")
    listings = {l.id: l for l in L.parse_egeryds(html)}
    assert len(listings) == 5  # Eskilstuna hoppas över
    l = listings["egeryds:sodra-allen-25-15ff7cbe"]
    assert (l.address, l.area, l.rooms, l.size_m2, l.move_in) == ("Södra Allén 25", "Centrum", 2, 100, "2027-01-01")
    assert l.url == "https://annonser.egerydsfastigheter.se/objekt/sodra-allen-25-15ff7cbe"


def test_egeryds_counter_without_cards_is_error():
    html = page("egeryds").replace("0 lediga", "2 lediga", 1)
    with pytest.raises(ValueError):
        L.parse_egeryds(html)


def test_kornboden():
    assert L.parse_kornboden(page("kornboden")) == []  # Örebro: inget ledigt just nu
    listings = L.parse_kornboden(page("kornboden_strangnas"))  # samma mall, annan ort
    l = listings[0]
    assert (l.id, l.rooms, l.size_m2) == ("kornboden:sundbyvagen-28-814", 2, 64)
    assert l.url == "https://www.kornbodenfastigheter.se/lediga-lgh-strangnas/sundbyvagen-28-814"


def test_jebygg_list_and_enrich():
    listings = {l.id: l for l in L.parse_jebygg(page("jebygg"))}
    assert len(listings) == 11
    l = listings["jebygg:5702"]
    assert (l.address, l.rooms, l.rent_sek) == ("Skolgatan 16 B", 3, None)
    L.enrich_jebygg(l, page("jebygg_product"))
    assert (l.size_m2, l.rent_sek, l.move_in) == (86, 10173, "1 april-27")


def test_opettersson_empty_and_card():
    assert L.parse_opettersson(page("opettersson")) == []
    card = '<a href="/objekt/1">2 rok · Rudbecksgatan 14 · 58 kvm · 8 200 kr/mån</a>'
    html = page("opettersson")
    i = html.index("mt-12 grid")
    j = html.index(">", i) + 1
    [l] = L.parse_opettersson(html[:j] + card + html[j:])
    assert (l.address, l.rooms, l.size_m2, l.rent_sek) == ("Rudbecksgatan 14", 2, 58, 8200)
    assert l.url == "https://opetterssonfast.se/objekt/1"


def test_topflat():
    assert L.parse_topflat(page("topflat")) == []
    html = page("topflat").replace("Just nu har vi inga lediga lägenheter i Örebro.",
                                   "2rok på Storgatan 5, 55 kvm, 7 900 kr/mån.")
    [l] = L.parse_topflat(html)
    assert (l.address, l.rooms, l.size_m2, l.rent_sek, l.landlord) == ("Storgatan 5", 2, 55, 7900, "Topflat")


@pytest.mark.parametrize("parse", [L.parse_karaffen_list, L.parse_infrigore, L.parse_egeryds, L.parse_kornboden,
                                   L.parse_jebygg, L.parse_opettersson, L.parse_topflat])
def test_layout_change_is_error(parse):
    with pytest.raises(ValueError):
        parse("<html><body><p>Ny sajt</p></body></html>")


# ---------- Systrarna Hermansson, Örhus, Profinova ----------

def test_hermansson():
    import json
    data = json.loads((FIX / "hermansson_content.json").read_text(encoding="utf-8"))
    listings = {l.id: l for l in L.parse_hermansson(data)}
    assert len(listings) == 6  # Västerås hoppas över
    l = listings["hermansson:005-023"]
    assert (l.address, l.rooms, l.size_m2, l.rent_sek, l.move_in, l.landlord) == (
        "Södra Grev Rosengatan 8", 2, 75, 12175, "2027-04-01", "Systrarna Hermansson")
    assert l.url == "https://www.hermanssonfast.se/#objekt-005-023"
    assert listings["hermansson:008-028"].move_in == "2027-01-01 eller senare"
    assert L.parse_hermansson({"vacancies": []}) == []
    with pytest.raises(ValueError):
        L.parse_hermansson({"news": []})


def test_orhus():
    assert L.parse_orhus(page("orhus_ledigt")) == []
    html = page("orhus_ledigt").replace(
        "Just nu finns inga lediga objekt, men gör gärna en intresseanmälan med följande uppgifter:",
        "Ekersgatan 26: 2 rok, 62 kvm, 8 100 kr/mån. Ledig 1 mars.")
    listings = L.parse_orhus(html)
    assert listings and all(l.source == "orhus" for l in listings)
    l = listings[0]
    assert (l.address, l.rooms, l.size_m2, l.rent_sek) == ("Ekersgatan 26", 2, 62, 8100)


def test_profinova_mentions():
    assert L.parse_profinova(page("profinova")) == []
    html = page("profinova").replace("Vi förvaltar ett urval av mindre bostads- &amp; företagslokaler.",
                                     "Ledig lägenhet: 3 rok på Trädgårdsgatan 21, 78 kvm.")
    [l] = L.parse_profinova(html)
    assert (l.source, l.address, l.rooms, l.size_m2) == ("profinova", "Trädgårdsgatan 21", 3, 78)


@pytest.mark.parametrize("parse", [L.parse_orhus, L.parse_profinova])
def test_layout_change_is_error_2(parse):
    with pytest.raises(ValueError):
        parse("<html><body><p>Ny sajt</p></body></html>")
