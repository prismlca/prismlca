"""Which economic sector an activity belongs to: its ISIC Rev.4 section and its CPC product class.

Read from the ``classifications`` ecoinvent stores on every dataset, overridden by what the user set on a foreground
process. The contribution tree, the hotspot matrix and the stacked bars group and label by it; the canvas shows it.
"""
from __future__ import annotations


def classifier(aggregate_by: str | None):
    """Return a fn activity -> group key, for `aggregate_by` = 'geo' | 'isic' | 'cpc' | None.
    (The 'tag:<dim>' case never reaches here — contribution() handles it path-based upfront.)"""
    if aggregate_by == "geo":
        return lambda act: act.get("location") or "(no geo)"
    if aggregate_by == "isic":
        return lambda act: classify_activity(act)[0] or "(no ISIC)"
    if aggregate_by == "cpc":
        return lambda act: classify_activity(act)[1] or "(no CPC)"
    return None


# ISIC Rev.4 section letter → English name (used to colour/label the contribution tree).
ISIC_SECTION_NAMES = {
    "A": "Agriculture, forestry and fishing",
    "B": "Mining and quarrying",
    "C": "Manufacturing",
    "D": "Electricity, gas, steam and air conditioning",
    "E": "Water supply; sewerage and waste management",
    "F": "Construction",
    "G": "Wholesale and retail trade",
    "H": "Transportation and storage",
    "I": "Accommodation and food service",
    "J": "Information and communication",
    "K": "Financial and insurance",
    "L": "Real estate",
    "M": "Professional, scientific and technical",
    "N": "Administrative and support service",
    "O": "Public administration and defence",
    "P": "Education",
    "Q": "Human health and social work",
    "R": "Arts, entertainment and recreation",
    "S": "Other service activities",
    "T": "Household activities",
    "U": "Extraterritorial organizations",
}


def isic_section(division: int) -> str | None:
    """Map an ISIC Rev.4 division number (1–99) to its section letter (A–U)."""
    ranges = [
        (1, 3, "A"), (5, 9, "B"), (10, 33, "C"), (35, 35, "D"), (36, 39, "E"),
        (41, 43, "F"), (45, 47, "G"), (49, 53, "H"), (55, 56, "I"), (58, 63, "J"),
        (64, 66, "K"), (68, 68, "L"), (69, 75, "M"), (77, 82, "N"), (84, 84, "O"),
        (85, 85, "P"), (86, 88, "Q"), (90, 93, "R"), (94, 96, "S"), (97, 98, "T"),
        (99, 99, "U"),
    ]
    for lo, hi, sec in ranges:
        if lo <= division <= hi:
            return sec
    return None


def classify_activity(act) -> tuple[str, str, str]:
    """(ISIC section letter, CPC code, CPC name) from an ecoinvent activity's classifications.

    ecoinvent stores ``classifications`` as e.g. ('ISIC rev.4 ecoinvent', '2811:...') and
    ('CPC', '43310: ...'). Missing/odd entries degrade to empty strings.
    """
    isic, cpc, cpc_name = "", "", ""
    for cls in (act.get("classifications") or []):
        if not isinstance(cls, (list, tuple)) or len(cls) < 2:
            continue
        system, value = str(cls[0]).upper(), str(cls[1]).strip()
        if "ISIC" in system and not isic:
            num = ""
            for ch in value:
                if ch.isdigit():
                    num += ch
                else:
                    break
            if len(num) >= 2:
                isic = isic_section(int(num[:2])) or ""
        elif "CPC" in system and not cpc:
            parts = value.split(":", 1)
            cpc = parts[0].strip()
            cpc_name = parts[1].strip() if len(parts) > 1 else ""
    # PrismLCA overrides (set by the user on foreground activities) win over parsed classifications,
    # so a hand-built process can be classified for the ISIC/CPC stacked breakdown.
    ov_isic = act.get("prism_isic")
    if ov_isic:
        isic = str(ov_isic)
    ov_cpc = act.get("prism_cpc")
    if ov_cpc:
        cpc = str(ov_cpc)
        cpc_name = act.get("prism_cpc_name") or cpc_name
    return isic, cpc, cpc_name
