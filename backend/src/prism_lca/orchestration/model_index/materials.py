"""The material class of an input, from its CPC code — a table of code prefixes, never a list of words in dataset
names.

CPC (UN Central Product Classification, v2.1) is hierarchical: the first digit is the section, the first two the
division, three the group. A class is the longest prefix in :data:`CLASSES` that the code starts with. An input
without a CPC code has no class (unknown in a filter), which is different from a class we do not name ("other").
"""
from __future__ import annotations

#: CPC prefix → material class. Longest prefix wins.
CLASSES: dict[str, str] = {
    "0": "agricultural",          # products of agriculture, forestry and fishery
    "03": "wood",                 # forestry and logging products
    "11": "fuel", "12": "fuel", "13": "fuel", "33": "fuel",   # coal, oil and gas, uranium, refined petroleum
    "14": "metal",                # metal ores
    "15": "mineral", "16": "mineral",                         # stone, sand, clay; other minerals
    "17": "energy", "171": "electricity", "173": "heat",      # electricity, gas, steam
    "18": "water",
    "21": "food", "22": "food", "23": "food", "24": "food",   # food products and beverages
    "26": "textile", "27": "textile", "28": "textile", "29": "leather",
    "31": "wood",                 # products of wood and cork
    "32": "paper",                # pulp, paper and paperboard, printed matter
    "34": "chemical", "35": "chemical",
    "347": "plastic",             # plastics in primary forms
    "348": "rubber",              # synthetic rubber
    "36": "plastic",              # rubber and plastics products …
    "361": "rubber", "362": "rubber",                         # … of which rubber
    "37": "mineral", "371": "glass",                          # glass; other non-metallic mineral products
    "39": "waste",                # wastes and scraps
    "41": "metal", "42": "metal",  # basic metals; fabricated metal products
    "64": "transport", "65": "transport", "66": "transport",  # passenger and freight transport
}

_BY_LENGTH = sorted(CLASSES, key=len, reverse=True)


def material_of(cpc: str | None) -> str | None:
    """The class of a CPC code, ``other`` for a code no prefix covers, None without a code."""
    code = (cpc or "").strip()
    if not code or not code[0].isdigit():
        return None
    for prefix in _BY_LENGTH:
        if code.startswith(prefix):
            return CLASSES[prefix]
    return "other"


def names() -> list[str]:
    """Every class a filter can name."""
    return sorted({*CLASSES.values(), "other"})
