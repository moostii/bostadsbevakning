"""Registrerade källor. Lägg till en ny hyresvärd genom att skriva en modul med
samma gränssnitt som `base.Source` och lägga till en rad i `default_sources`."""
from __future__ import annotations

from ..http import PoliteClient
from .base import Source


def default_sources(client: PoliteClient) -> list[Source]:
    from .boio import BoioSource
    from .homeq import HomeqSource
    from .landlords import landlord_sources
    from .momentum import k2a, melins
    from .obo import OboSource
    from .realportal import husherren, sjoborgs

    return [
        # Aggregatorer (hyresvärdens egen källa vinner vid dubbletter)
        BoioSource(client),     # bl.a. Heimstaden, Länsgården, Botrygg, Lundbergs, FinFast
        HomeqSource(client),    # bl.a. Lansa, Stigsdotter, Södermalmstornet, Boet
        # Momentum (webbläsare)
        OboSource(),
        melins(),
        k2a(),
        # Realportal
        husherren(client),
        sjoborgs(client),
        # Egna listor: Alvar Petterssons, Behrn, Görtz, OP, PG Jönsson, Ivarssons, Carlsson & Åqvist
        *landlord_sources(client),
    ]
