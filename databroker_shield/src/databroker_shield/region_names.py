"""German names for the places upstream lists, and the order the region picker offers them.

Upstream names its places in English; the panel shows them in German.
"""

from collections.abc import Mapping

NAMES: Mapping[str, str] = {
    "albania": "Albanien",
    "argentina": "Argentinien",
    "australia": "Australien",
    "bahamas": "Bahamas",
    "barbados": "Barbados",
    "belize": "Belize",
    "bosnia_herzegovina": "Bosnien und Herzegowina",
    "brazil": "Brasilien",
    "california": "Kalifornien (USA)",
    "canada_other": "Kanada außer Québec",
    "chile": "Chile",
    "colombia": "Kolumbien",
    "colorado": "Colorado (USA)",
    "connecticut": "Connecticut (USA)",
    "costa_rica": "Costa Rica",
    "delaware": "Delaware (USA)",
    "dominican_republic": "Dominikanische Republik",
    "ecuador": "Ecuador",
    "el_salvador": "El Salvador",
    "eu": "EU, Norwegen, Island und Liechtenstein",
    "guatemala": "Guatemala",
    "guyana": "Guyana",
    "honduras": "Honduras",
    "hong_kong": "Hongkong",
    "india": "Indien",
    "indiana": "Indiana (USA)",
    "iowa": "Iowa (USA)",
    "israel": "Israel",
    "jamaica": "Jamaika",
    "japan": "Japan",
    "kentucky": "Kentucky (USA)",
    "kosovo": "Kosovo",
    "maryland": "Maryland (USA)",
    "mexico": "Mexiko",
    "minnesota": "Minnesota (USA)",
    "moldova": "Moldau",
    "montana": "Montana (USA)",
    "montenegro": "Montenegro",
    "nebraska": "Nebraska (USA)",
    "new_hampshire": "New Hampshire (USA)",
    "new_jersey": "New Jersey (USA)",
    "new_zealand": "Neuseeland",
    "nicaragua": "Nicaragua",
    "north_macedonia": "Nordmazedonien",
    "oregon": "Oregon (USA)",
    "other": "Anderes Land",
    "panama": "Panama",
    "paraguay": "Paraguay",
    "peru": "Peru",
    "philippines": "Philippinen",
    "quebec": "Québec (Kanada)",
    "rhode_island": "Rhode Island (USA)",
    "serbia": "Serbien",
    "singapore": "Singapur",
    "south_africa": "Südafrika",
    "south_korea": "Südkorea",
    "suriname": "Suriname",
    "switzerland": "Schweiz",
    "taiwan": "Taiwan",
    "tennessee": "Tennessee (USA)",
    "texas": "Texas (USA)",
    "trinidad_tobago": "Trinidad und Tobago",
    "turkey": "Türkei",
    "uk": "Vereinigtes Königreich",
    "ukraine": "Ukraine",
    "uruguay": "Uruguay",
    "us_other": "Anderer Bundesstaat (USA)",
    "utah": "Utah (USA)",
    "virginia": "Virginia (USA)",
}
"""Each place's German name by its upstream code. A place a later sync adds shows
upstream's English label until it gets a German name here."""

HINTS: Mapping[str, str] = {
    "eu": "Alle EU-Länder, etwa Deutschland, Österreich, Frankreich",
}
"""A line under a place in the picker, so a person finds their own country."""


def name(code: str, label: str) -> str:
    """The name the panel shows for a place: German, or upstream's label if there is none."""
    return NAMES.get(code, label)


def picker_order(code: str, label: str) -> tuple[bool, bool, str]:
    """The EU first, then by name, the catch-all "other US state" last."""
    return code != "eu", code == "us_other", name(code, label).casefold()
