import json
from pathlib import Path

import pytest

from bevakning.config import Config
from bevakning.filters import match
from bevakning.sources import homeq

FIX = Path(__file__).parent / "fixtures"
DATA = json.loads((FIX / "homeq_search.json").read_text(encoding="utf-8"))


def by_id(listings, lid):
    return next(l for l in listings if l.id == lid)


def test_homeq_parse_central_listing():
    listings = homeq.parse_search(DATA)
    l = by_id(listings, "homeq:300309")
    assert l.source == "homeq"
    assert l.address == "Ekersgatan 21"
    assert l.area == "Centrum"
    assert l.rooms == 2 and l.size_m2 == 57 and l.rent_sek == 8897
    assert l.move_in is not None
    assert l.url.startswith("https://www.homeq.se/lagenhet/300309-2rum-")
    assert "%C3%B6" in l.url  # ö är URL-kodat
    assert l.text == "Ekersgatan 21"


def test_homeq_skips_projects_and_students():
    listings = homeq.parse_search(DATA)
    ids = {l.id for l in listings}
    assert "homeq:1341" not in ids        # projekt
    assert "homeq:297433" not in ids      # studentbostad
    assert len(listings) == 110


def test_homeq_outside_centre_gets_distance_area():
    listings = homeq.parse_search(DATA)
    brevens = by_id(listings, "homeq:235262")
    assert brevens.area.startswith("Brevens bruk (") and brevens.area.endswith("km från Stortorget)")
    kornell = by_id(listings, "homeq:296277")
    assert kornell.area.startswith("Örebro (") and "," in kornell.area


def test_homeq_area_filter_without_warning_marker():
    cfg = Config(areas=["Centrum", "Centralt", "City"], min_rooms=2, max_rent_sek=10000)
    listings = homeq.parse_search(DATA)
    ok_central, markers = match(by_id(listings, "homeq:300309"), cfg)
    assert ok_central and markers == []
    assert match(by_id(listings, "homeq:296277"), cfg) == (False, [])


def test_homeq_short_lease_in_text():
    x = dict(DATA["results"][0], is_short_lease=True)
    l = homeq.parse_search({"results": [x]})[0]
    assert "korttidskontrakt" in l.text


def test_homeq_bad_response_raises():
    with pytest.raises(ValueError):
        homeq.parse_search({"error": "x"})


def test_km_from_centre_is_reasonable():
    assert homeq.km_from_centre(*homeq.STORTORGET) == 0
    assert 0.5 < homeq.km_from_centre(59.2778, 15.2033) < 1.0
