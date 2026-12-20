import json
from pathlib import Path

from bevakning.sources import momentum

FIX = Path(__file__).parent / "fixtures"
MELINS = json.loads((FIX / "melins_residential.json").read_text(encoding="utf-8"))
K2A = json.loads((FIX / "k2a_residential.json").read_text(encoding="utf-8"))


def by_id(listings, lid):
    return next(l for l in listings if l.id == lid)


def test_melins_only_orebro_and_clean_fields():
    listings = momentum.melins().parse(MELINS, "residential")
    assert {l.id for l in listings} == {"melins:AN-2205", "melins:AN-2201", "melins:AN-2187", "melins:AN-2172"}
    l = by_id(listings, "melins:AN-2205")
    assert l.address == "Skolmästaregatan 3 B"      # VERSALER -> Normal stavning
    assert l.area is None                          # "Melins"/"Örebro" säger inget om stadsdel
    assert l.rooms == 2 and l.size_m2 == 60 and l.rent_sek == 7010
    assert l.move_in is not None
    assert l.apply_by is None                      # 9999-12-31 = tills vidare
    assert l.landlord == "Melins"
    assert l.url == "https://minasidor.melinsfastigheter.se/market/residential/W88grMMxHbhHgrqhH6hyDvQM"


def test_k2a_filters_other_cities_and_company_area():
    listings = momentum.k2a().parse(K2A, "residential")
    assert len(listings) == 3
    assert all(l.area is None and l.landlord == "K2A" for l in listings)
    assert {l.address for l in listings} == {"Karlsdalsallén 29", "Termikgatan 33"}
    # K2A saknar roomsDisplayName – antal rum tas från "1 RK"
    assert all(l.rooms is not None for l in listings)
    assert all(l.id.startswith("k2a:") for l in listings)


def test_ms_date_far_future_is_none():
    assert momentum.ms_date("/Date(253402210800000)/") is None
    assert momentum.ms_date("/Date(1801782000000)/") == "2027-02-05"


def test_area_keeps_real_district():
    loc = {"area": {"displayName": "Norrby"}, "areaPath": [{"displayName": "Norr"}, {"displayName": "Örebro"}]}
    assert momentum._area(loc, "ÖBO") == "Norrby, Norr"
    assert momentum._area({"area": {"displayName": "Melins"}, "areaPath": [{"displayName": "Hallsberg"}]},
                          "Melins") == "Hallsberg"


def test_rooms_fallbacks():
    assert momentum._rooms({"roomsDisplayName": "2 rum och kök"}) == 2
    assert momentum._rooms({"rooms": 3.0}) == 3
    assert momentum._rooms({"shortRoomsDisplayName": "1,5 RK"}) == 1.5
    assert momentum._rooms({}) is None
