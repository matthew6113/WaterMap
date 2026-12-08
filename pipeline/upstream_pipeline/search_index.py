"""Static search indexes: ZIP code centers and place names (Census gazetteers)."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd

from .estimate import LSAD, place_key


def write_json(path: Path, obj) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    path.write_text(data)
    return len(data)


def build_search(zcta: pd.DataFrame, places: pd.DataFrame, systems: pd.DataFrame, out: Path) -> dict:
    zips: dict[str, dict[str, list[float]]] = defaultdict(dict)
    for z, lat, lon in zip(zcta["zip"], zcta["lat"], zcta["lon"]):
        z = str(z).zfill(5)
        zips[z[:3]][z] = [round(float(lon), 4), round(float(lat), 4)]
    for pre, d in zips.items():
        write_json(out / "search" / "zip" / f"{pre}.json", d)

    # Rank places by the population of the utility named after them (the gazetteer has no population).
    pop: dict[tuple[str, str], int] = {}
    for st, city, p in zip(systems["STATE_CODE"], systems["CITY_NAME"], systems["POPULATION_SERVED_COUNT"]):
        if isinstance(city, str) and isinstance(st, str):
            k = (st, place_key(city))
            pop[k] = max(pop.get(k, 0), int(p or 0) if pd.notna(p) else 0)
    rows: dict[str, list] = defaultdict(list)
    for st, name, lat, lon, aland in zip(places["state"], places["name"], places["lat"], places["lon"], places["aland"]):
        clean = LSAD.sub("", str(name)).strip()
        clean = re.sub(r"\s*\(balance\)$", "", clean)
        key = re.sub(r"[^a-z]", "", clean.lower())
        if not key:
            continue
        p = pop.get((st, place_key(str(name))), 0)
        rows[key[0]].append([clean, st, round(float(lon), 4), round(float(lat), 4), p, float(aland or 0)])
    n = 0
    for letter, rs in rows.items():
        rs.sort(key=lambda r: (-r[4], -r[5]))
        write_json(out / "search" / "places" / f"{letter}.json", [r[:5] for r in rs])
        n += len(rs)
    return {"zipPrefixes": len(zips), "places": n}
