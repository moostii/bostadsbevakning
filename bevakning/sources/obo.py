"""ÖrebroBostäder (ÖBO) – minasidor.obo.se/market/… (Momentum, se momentum.py)."""
from __future__ import annotations

from ..models import Listing
from .momentum import MomentumSource, is_list_response as _is_list_response, parse_apply_by  # noqa: F401
from .momentum import parse_objects as _parse_objects, rooms_from_text as _rooms  # noqa: F401

SITE = "https://minasidor.obo.se"
# Marknader (URL-id -> namn). Senior-, student- och ungdomsbostäder har särskilda krav och ingår inte.
MARKETS = {
    "residential": "Bostad",
    "VJKbFxvkM99GGWCvwXyhWYCX": "Poängfritt – Snabbvalet",
}


def parse_objects(data: dict, market: str) -> list[Listing]:
    return _parse_objects(data, market, name="obo", site=SITE, landlord="ÖBO")


class OboSource(MomentumSource):
    def __init__(self, markets: dict[str, str] | None = None, **kw) -> None:
        super().__init__(name="obo", label="ÖBO", site=SITE, landlord="ÖBO", markets=markets or MARKETS, **kw)
