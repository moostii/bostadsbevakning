from pathlib import Path

import pytest

from bevakning.sources import landlords as L

FIX = Path(__file__).parent / "fixtures"


def page(name):
    return (FIX / f"{name}.html").read_text(encoding="utf-8")


def by_id(listings, lid):
    return next(l for l in listings if l.id == lid)


def test_alvar():
    listings = L.parse_alvar(page("alvar"))
    assert len(listings) == 12  # förråd, lokaler och parkering ingår inte
    l = by_id(listings, "alvar:lagenhet-1824-1")
    assert (l.address, l.area, l.rooms, l.size_m2, l.rent_sek, l.move_in) == (
        "Ekersgatan 14", "Centralt väster", 2, 58, 8965, "2027-01-01")
    assert by_id(listings, "alvar:lagenhet-1842-1").rooms == 1  # "1 rkv"
    assert by_id(listings, "alvar:lagenhet-1873-1").move_in == "Enligt ök"


def test_behrn_skips_students_and_premises():
    listings = L.parse_behrn(page("behrn"))
    assert len(listings) == 14
    assert not any("student" in l.address.casefold() for l in listings)
    l = by_id(listings, "behrn:storgatan-55-3")
    assert (l.rooms, l.size_m2, l.rent_sek, l.move_in) == (2, 52, 9508, "2027-02-01")


def test_gortz():
    listings = L.parse_gortz(page("gortz"))
    l = by_id(listings, "gortz:33A-1301")
    assert (l.address, l.rooms, l.size_m2, l.rent_sek, l.move_in) == ("Klostergatan 33A", 3, 80, 13776, "2027-04")
    assert l.url == "https://gortzfastigheter.se/bostad/klostergatan-33/"


def test_op():
    listings = L.parse_op(page("op"))
    assert len(listings) == 8
    l = by_id(listings, "op:138")
    assert (l.address, l.area, l.rooms, l.size_m2, l.rent_sek) == ("Folkungagatan 22", "Centrala väster", 2, 66, 8716)
    assert by_id(listings, "op:146").rooms == 1  # "1rok"


def test_pgj():
    listings = L.parse_pgj(page("pgj"))
    assert len(listings) == 23
    l = by_id(listings, "pgj:04-01-129")
    assert (l.address, l.area, l.rooms, l.size_m2, l.rent_sek, l.move_in) == (
        "Gamlagatan 10", "Centralt Norr", 2, 64, 10685, "2027-03-01")
    assert " " not in l.url and l.url.startswith("https://www.pgj.se/fastighet/04-01-129/")


def test_ivarssons_dot_thousands():
    listings = L.parse_ivarssons(page("ivarssons"))
    assert len(listings) == 11
    assert by_id(listings, "ivarssons:3-rok-rudbecksgatan-53").rent_sek > 10000   # "Hyra: 1x.xxx kr"
    l = by_id(listings, "ivarssons:2-rok-hertig-karls-alle-22")
    assert (l.address, l.rooms, l.size_m2, l.rent_sek) == ("Hertig Karls Allé 22", 2, 54, 7689)


def test_aqv_list_and_detail():
    listings = L.parse_aqv(page("aqv"))
    assert {l.address for l in listings} == {"Vallnäsvägen", "Kungsgatan 13"}
    l = by_id(listings, "aqv:kungsgatan-13-ledig-lagenhet-2-rum-och-kok")
    assert l.rooms == 2 and l.rent_sek is None
    L.enrich_aqv(l, page("aqv_detail"))
    assert (l.area, l.size_m2, l.rent_sek, l.move_in) == ("Centrala Örebro", 43, 9389, "1 mars")


@pytest.mark.parametrize("parse", [L.parse_alvar, L.parse_behrn, L.parse_gortz, L.parse_op, L.parse_pgj,
                                   L.parse_ivarssons, L.parse_aqv])
def test_unknown_layout_raises(parse):
    with pytest.raises(ValueError):
        parse("<html><body><h1>Sidan har flyttat</h1></body></html>")


def test_number_formats():
    assert L._number("8 965 kr/mån") == 8965
    assert L._number("10.525 kr") == 10525
    assert L._number("35,8 kvm") == 35.8
    assert L._number("Storlek: 72m²") == 72
    assert L._rooms("1 ½ rok") == 1.5 and L._rooms("2 rum och kök") == 2 and L._rooms("Förråd") is None


def test_sources_allow_empty():
    for src in L.landlord_sources(client=None):
        assert src.allow_empty and not src.is_aggregator
