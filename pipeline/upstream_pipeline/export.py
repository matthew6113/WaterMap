"""Write the static data the site reads (see src/types/data.ts)."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import shapely
import shapely.geometry

from .common import log
from .search_index import write_json

LOOKUP_Z = 9


def tile_range(b: tuple[float, float, float, float], z: int) -> tuple[range, range]:
    n = 2**z

    def tx(lon: float) -> int:
        return min(n - 1, max(0, math.floor((lon + 180) / 360 * n)))

    def ty(lat: float) -> int:
        lat = max(-85.0, min(85.0, lat))
        r = math.radians(lat)
        return min(n - 1, max(0, math.floor((1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * n)))

    return range(tx(b[0]), tx(b[2]) + 1), range(ty(b[3]), ty(b[1]) + 1)


def tile_box(x: int, y: int, z: int) -> shapely.Geometry:
    n = 2**z

    def lat(yy: int) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))

    return shapely.box(x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y))


def geojson(g: shapely.Geometry, grid: float = 1e-5) -> dict | None:
    g = shapely.set_precision(g, grid)
    if g.is_empty:
        return None
    if g.geom_type == "GeometryCollection":
        polys = [p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")]
        if not polys:
            return None
        g = shapely.union_all(polys)
    if g.geom_type not in ("Polygon", "MultiPolygon"):
        return None
    return shapely.geometry.mapping(g)


def drop_slivers(g: shapely.Geometry, min_area: float = 2e-6) -> shapely.Geometry:
    """Remove polygon parts and holes smaller than about 2 hectares (parcel-edge noise)."""
    parts = []
    for p in shapely.get_parts(g):
        if p.geom_type != "Polygon" or p.area < min_area:
            continue
        holes = [r for r in p.interiors if shapely.Polygon(r).area >= min_area]
        parts.append(shapely.Polygon(p.exterior, holes))
    if not parts:
        return g
    return parts[0] if len(parts) == 1 else shapely.MultiPolygon(parts)


def write_lookup(areas: gpd.GeoDataFrame, records: dict[str, dict], out: Path) -> dict:
    shards: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for pwsid, geom in zip(areas["PWSID"], areas.geometry.values):
        rec = records.get(pwsid)
        if rec is None or geom is None or geom.is_empty:
            continue
        g = shapely.make_valid(shapely.simplify(drop_slivers(geom), 0.0003, preserve_topology=True))
        xs, ys = tile_range(g.bounds, LOOKUP_Z)
        base = {
            "p": pwsid,
            "s": rec["state"],
            "n": rec["name"],
            "m": 1 if rec["boundary"] == "modeled" else 0,
            "w": 1 if rec["wholesaler"] and rec["population"] < 1000 else 0,
            "a": round(rec.get("_areaKm2", 0.0), 3),
        }
        for x in xs:
            for y in ys:
                tb = tile_box(x, y, LOOKUP_Z)
                if not g.intersects(tb):
                    continue
                part = g if tb.contains(g) else shapely.intersection(g, tb)
                gj = geojson(part, 1e-4)
                if gj:
                    shards[(x, y)].append({**base, "g": gj})
    size = 0
    biggest = 0
    for (x, y), systems in shards.items():
        n = write_json(out / "lookup" / str(LOOKUP_Z) / str(x) / f"{y}.json", {"z": LOOKUP_Z, "x": x, "y": y, "systems": systems})
        size += n
        biggest = max(biggest, n)
    log.info("lookup: %d shards, %.1f MB, biggest %.0f KB", len(shards), size / 1e6, biggest / 1e3)
    return {"shards": len(shards), "bytes": size, "biggestShardBytes": biggest}


PRIMARY_KINDS = {
    "SW": ("river", "reservoir", "other"),
    "GW": ("groundwater", "spring"),
    "GU": ("groundwater", "spring", "river", "reservoir"),
}


def main_source(rec: dict) -> dict | None:
    """The utility's own source that best matches EPA's primary-source code."""
    own = [s for s in rec["sources"] if s["relation"] == "own"]
    # Hand-checked sources are listed main source first (SAWS: the Edwards Aquifer, though EPA
    # codes it as mostly bought surface water).
    curated = [s for s in own if s["confidence"] == "A"]
    if curated:
        return curated[0]
    primary = rec.get("primarySource", "")
    if primary.endswith("P"):
        return None  # mostly bought water
    if not own:
        return None
    preferred = PRIMARY_KINDS.get(primary, ())
    rank = {"A": 0, "B": 1, "C": 2, "D": 3}
    return min(own, key=lambda s: (s["kind"] not in preferred, s["availability"] != "permanent",
                                   rank[s["confidence"]], -s["facilityCount"]))


def write_points(records: dict[str, dict], out: Path, min_pop: int = 1000) -> int:
    rows = []
    for rec in records.values():
        pop = max(rec["population"], rec.get("sellsTo", {}).get("population", 0))
        if pop < min_pop:
            continue
        s = main_source(rec)
        if s is not None:
            rows.append([s["point"][0], s["point"][1], s["kind"], pop, rec["pwsid"], rec["name"]])
        elif rec.get("hub") and any(x["relation"] == "purchased" for x in rec["sources"]):
            rows.append([round(rec["hub"][0], 2), round(rec["hub"][1], 2), "purchased", pop, rec["pwsid"], rec["name"]])
    rows.sort(key=lambda r: -r[3])
    write_json(out / "sources_points.json", rows)
    return len(rows)


def write_states(records: dict[str, dict], state_names: dict[str, str], out: Path) -> int:
    by: dict[str, list[dict]] = defaultdict(list)
    for rec in records.values():
        by[rec["state"]].append(rec)
    for st, recs in by.items():
        recs.sort(key=lambda r: -r["population"])
        kinds = Counter()
        rows = []
        for r in recs:
            s = main_source(r)
            k = s["kind"] if s else ("purchased" if any(x["relation"] == "purchased" for x in r["sources"]) else "other")
            kinds[k] += r["population"]
            rows.append({"p": r["pwsid"], "n": r["name"], "pop": r["population"], "k": k,
                         "s": s["name"] if s else (r["sellers"][0]["name"] if r["sellers"] else ""),
                         "c": (r.get("cities") or [""])[0]})
        write_json(out / "states" / f"{st}.json", {
            "state": st, "name": state_names.get(st, st), "population": sum(r["population"] for r in recs),
            "byKind": dict(kinds), "systems": rows,
        })
    write_json(out / "states" / "index.json", sorted(
        [{"state": st, "name": state_names.get(st, st), "systems": len(r), "population": sum(x["population"] for x in r)}
         for st, r in by.items()], key=lambda d: d["name"]))
    return len(by)


def write_service_area_tiles(areas: gpd.GeoDataFrame, records: dict[str, dict], out: Path, work: Path) -> bool:
    exe = shutil.which("tippecanoe")
    if not exe:
        log.warning("tippecanoe not found; skipping service_areas.pmtiles")
        return False
    work.mkdir(parents=True, exist_ok=True)
    src = work / "service_areas.geojsonseq"
    with src.open("w") as f:
        for pwsid, geom in zip(areas["PWSID"], areas.geometry.values):
            rec = records.get(pwsid)
            if rec is None or geom is None or geom.is_empty:
                continue
            gj = geojson(geom, 1e-5)
            if gj:
                f.write(json.dumps({"type": "Feature", "properties": {"p": pwsid, "m": 1 if rec["boundary"] == "modeled" else 0},
                                    "geometry": gj}, separators=(",", ":")) + "\n")
    dest = out / "service_areas.pmtiles"
    cmd = [exe, "-o", str(dest), "-l", "service_areas", "-Z3", "-z11", "--force", "-P",
           "--drop-densest-as-needed", "--coalesce-smallest-as-needed", "--simplification=4", str(src)]
    subprocess.run(cmd, check=True)
    log.info("service_areas.pmtiles %.1f MB", dest.stat().st_size / 1e6)
    return True
