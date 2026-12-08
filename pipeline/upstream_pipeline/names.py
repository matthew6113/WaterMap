"""Turn SDWIS facility names into the water body they probably refer to.

Facility names are free text typed by state staff: "INTAKE 1 - LK ALAN HENRY",
"MISSISSIPPI RIVER INTAKE", "CRMWA LAKE MEREDITH", "RAW WATER PS #2". We strip
noise, expand abbreviations and keep the part that names a river or lake.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

ABBREVIATIONS = {
    "R": "RIVER", "RIV": "RIVER", "RVR": "RIVER", "RV": "RIVER",
    "CR": "CREEK", "CRK": "CREEK", "CK": "CREEK",
    "LK": "LAKE", "LKE": "LAKE",
    "RES": "RESERVOIR", "RESV": "RESERVOIR", "RESVR": "RESERVOIR", "RSVR": "RESERVOIR", "RSV": "RESERVOIR",
    "FK": "FORK", "FRK": "FORK", "BR": "BRANCH", "BRCH": "BRANCH",
    "N": "NORTH", "S": "SOUTH", "E": "EAST", "W": "WEST", "NO": "NORTH", "SO": "SOUTH",
    "MT": "MOUNT", "MTN": "MOUNTAIN", "ST": "SAINT", "STE": "SAINTE", "FT": "FORT",
    "SPGS": "SPRINGS", "SPG": "SPRING", "SPR": "SPRING",
    "PD": "POND", "IMP": "IMPOUNDMENT",
}

# Words that describe plumbing, not water bodies.
NOISE = {
    "INTAKE", "INTAKES", "INTK", "RAW", "WATER", "WTR", "PS", "PUMP", "PUMPS", "PUMPING", "STATION", "STA",
    "WTP", "PLANT", "PLT", "TREATMENT", "FILTER", "FILTRATION", "SW", "GW", "SOURCE", "SUPPLY", "SUP",
    "INLET", "OUTLET", "TOWER", "STRUCTURE", "HEADWORKS", "INFLUENT", "EFFLUENT", "BLEND", "BLENDED", "NO",
    "NUMBER", "NUM", "PRIMARY", "SECONDARY", "BACKUP", "EMERGENCY", "MAIN", "NEW", "OLD", "UPPER", "LOWER",
    "AT", "THE", "OF", "AND", "FROM", "TO", "IN", "ON", "NEAR", "NR", "BY", "VIA", "DIVERSION", "DIV",
    "INFILTRATION", "GALLERY", "COLLECTOR", "WELL", "WELLS", "SPRINGS", "PIPELINE", "LINE", "CONNECTION",
    "INTERCONNECT", "INTERCONNECTION", "METER", "PURCHASED", "PURCH", "TREATED", "UNTREATED", "SURFACE",
    "INACTIVE", "ACTIVE", "DESTROYED", "ABANDONED", "PLUGGED", "SEASONAL", "AUX", "AUXILIARY", "SYSTEM",
    "CITY", "TOWN", "VILLAGE", "COUNTY", "CO", "MUNICIPAL", "MUD", "WSC", "SUD", "PUD", "DISTRICT", "DIST",
    "AUTHORITY", "AUTH", "UTILITY", "UTILITIES", "DEPT", "DEPARTMENT", "MG", "MGD", "GPM", "CFS",
    "SWTP", "WTF", "WFP", "FP", "RW", "TAP", "LAB", "SAMPLE", "SAMPLING", "OUTFALL", "FOR",
}

# Words that say what kind of water body it is but don't identify it.
GENERIC = {
    "RIVER", "CREEK", "LAKE", "LAKES", "RESERVOIR", "POND", "FORK", "BRANCH", "RUN", "BROOK", "STREAM",
    "NORTH", "SOUTH", "EAST", "WEST", "MIDDLE", "BAYOU", "SLOUGH", "CANAL", "DITCH", "AQUEDUCT", "TUNNEL",
    "SPRING", "IMPOUNDMENT", "BAY", "HARBOR", "SOUND", "INLET", "BASIN", "DAM", "FORKS", "LITTLE", "BIG",
}

LAKE_WORDS = {"LAKE", "LAKES", "RESERVOIR", "POND", "IMPOUNDMENT", "DAM"}
RIVER_WORDS = {"RIVER", "CREEK", "FORK", "BRANCH", "RUN", "BROOK", "STREAM", "BAYOU", "SLOUGH"}


@dataclass(frozen=True)
class ParsedName:
    raw: str
    text: str  # cleaned, e.g. "LAKE ALAN HENRY"
    distinctive: frozenset[str]  # e.g. {"ALAN", "HENRY"}
    hint: str | None  # "lake", "river", "canal" or None

    @property
    def useful(self) -> bool:
        return bool(self.distinctive)


def tokenize(name: str) -> list[str]:
    s = name.upper().replace("&", " AND ")
    s = re.sub(r"[#.,;:()/\\\-_'\"*]+", " ", s)
    toks = []
    for t in s.split():
        if re.search(r"\d", t) or re.fullmatch(r"[IVX]+", t):
            continue  # IDs and numbers like 1, 2A, DEL18, 900MG, II
        toks.append(ABBREVIATIONS.get(t, t))
    return toks


def parse_facility_name(name: str, aliases: dict[str, str] | None = None) -> ParsedName:
    raw = name or ""
    up = raw.upper().strip()
    if aliases:
        for k, v in aliases.items():
            if k in up:
                up = up.replace(k, v)
    toks = [t for t in tokenize(up) if t not in NOISE]
    text = " ".join(toks)
    distinctive = frozenset(t for t in toks if t not in GENERIC and len(t) > 1)
    words = set(toks)
    hint = "lake" if words & LAKE_WORDS else "river" if words & RIVER_WORDS else (
        "canal" if words & {"CANAL", "AQUEDUCT", "DITCH"} else None)
    return ParsedName(raw=raw, text=text, distinctive=distinctive, hint=hint)


def normalize_feature_name(name: str) -> tuple[str, frozenset[str]]:
    toks = tokenize(name or "")
    return " ".join(toks), frozenset(t for t in toks if t not in GENERIC and t not in NOISE and len(t) > 1)


def _lake_words_as_one(text: str) -> str:
    """ "EL CAPITAN RESERVOIR" and "El Capitan Lake" are the same water."""
    return " ".join("LAKE" if t in LAKE_WORDS else t for t in text.split())


def similarity(parsed: ParsedName, feature_name: str) -> float:
    """0..100. Requires the identifying words to agree, not just "RIVER" or "LAKE"."""
    if not parsed.useful:
        return 0.0
    ftext, fdist = normalize_feature_name(feature_name)
    if not fdist:
        return 0.0
    # Words that agree, allowing small typos in longer words ("MEREDTH" ~ "MEREDITH") and
    # clipped words ("AMER RIVER" ~ "AMERICAN RIVER", "HILL RES" ~ "HILLVIEW RESERVOIR").
    fixed: dict[str, str] = {}
    clipped = 0
    for a in parsed.distinctive:
        if a in fdist:
            fixed[a] = a
            continue
        if len(a) >= 5:
            b = max(fdist, key=lambda b: fuzz.ratio(a, b))
            if fuzz.ratio(a, b) >= 88:
                fixed[a] = b
                continue
        if len(a) >= 3:
            longer = [b for b in fdist if len(b) >= len(a) + 2 and b.startswith(a)]
            if len(longer) == 1:
                fixed[a] = longer[0]
                clipped += 1
    if not fixed:
        return 0.0
    dist = {fixed.get(t, t) for t in parsed.distinctive}
    # Compare the generic words too ("RIVER" vs "LAKE"), but not words the feature doesn't have
    # at all ("LOCH RAVEN (BALTIMORE PIPE)" is still Loch Raven Reservoir).
    text = " ".join(fixed.get(t, t) for t in parsed.text.split() if t in fixed or t not in parsed.distinctive)
    core = fuzz.token_set_ratio(" ".join(sorted(dist)), " ".join(sorted(fdist)))
    full = fuzz.token_set_ratio(_lake_words_as_one(text), _lake_words_as_one(ftext))
    # The feature's identifying words should all appear in the facility name.
    coverage = len(set(fixed.values())) / len(fdist)
    # A clipped word is weaker evidence: enough near the utility, not for a long-range match.
    return min(core, full) * (0.7 + 0.3 * coverage) * (0.86 ** clipped)
