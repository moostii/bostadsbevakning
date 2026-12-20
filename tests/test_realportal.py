from pathlib import Path

import pytest

from bevakning.sources import realportal

FIX = Path(__file__).parent / "fixtures"
HUSHERREN = (FIX / "realportal_husherren.html").read_text(encoding="utf-8")
SJOBORGS = (FIX / "realportal_sjoborgs.html").read_text(encoding="utf-8")
KW = dict(name="husherren", base="https://husherren.realportal.nu", landlord="Husherren")


def by_id(listings, lid):
    return next(l for l in listings if l.id == lid)


def test_realportal_parse_table():
    listings, last_page = realportal.parse_page(HUSHERREN, **KW)
    assert len(listings) == 10 and last_page == 5
    l = by_id(listings, "husherren:630-1")
    assert l.address == "Manillagatan 21 A"
    assert l.area == "Öster"
    assert l.rooms == 1 and l.size_m2 == 38 and l.rent_sek == 6962
    assert l.move_in == "2027-03-01"
    assert l.landlord == "Husherren"
    assert l.url == ("https://husherren.realportal.nu/common/portal.php?menuid=109&pageid=117"
                     "&template=bootstrap&hoid=630&raknare=1")


def test_realportal_move_in_variants():
    listings, _ = realportal.parse_page(HUSHERREN, **KW)
    assert by_id(listings, "husherren:124-1").move_in == "Omgående"   # "Omgående - 2026-12-31"
    assert by_id(listings, "husherren:2985-1").area is None           # tomt områdesfält


def test_realportal_city_area_matches_config():
    listings, last_page = realportal.parse_page(SJOBORGS, name="sjoborgs", base="https://farao.realportal.nu",
                                                landlord="Sjöborgs")
    assert last_page == 4
    assert by_id(listings, "sjoborgs:45-5").area == "Örebro - Väster"


def _row(typ="2 rok", city="%C3%96REBRO"):
    link = "<a href='/common/portal.php?menuid=109&pageid=117&hoid=9&raknare=1'>{}</a>"
    return (f"<tr><td>{typ}</td><td>{link.format(2)}</td><td>{link.format('60 m')}</td>"
            f"<td>{link.format('Gatan 1')}</td><td>{link.format('City')}</td><td>8 000,00</td><td>2</td>"
            f"<td>Omgående</td><td><a href='https://www.google.com/maps/search/?api=1&query=Gatan%2B1%2B70000%2B{city}'>"
            f"karta</a></td></tr>")


def _page(rows):
    heads = "".join(f"<th>{h}</th>" for h in
                    ["Typ", "Rum", "Area", "Adress", "Område", "Periodhyra", "Våning", "Tillgänglig", "Karta"])
    return (f"<div id='lediga-table-container'><table class='datatable table'><thead><tr>{heads}</tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div>")


def test_realportal_skips_other_towns_and_storage():
    listings, last_page = realportal.parse_page(
        _page([_row(), _row(city="KUMLA"), _row(typ="Förråd")]), **KW)
    assert len(listings) == 1 and last_page == 1
    assert listings[0].rooms == 2 and listings[0].rent_sek == 8000


def test_realportal_half_rooms():
    listings, _ = realportal.parse_page(_page([_row(typ="1 ½ Rok")]), **KW)
    assert listings[0].rooms == 1.5


def test_realportal_empty_table_is_ok_but_missing_table_raises():
    assert realportal.parse_page(_page([]), **KW) == ([], 1)
    with pytest.raises(ValueError):
        realportal.parse_page("<html><body>Underhåll</body></html>", **KW)
