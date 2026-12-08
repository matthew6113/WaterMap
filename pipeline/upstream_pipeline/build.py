"""Build the site's data directory from staged inputs."""

from __future__ import annotations

import json
import shutil
import time
from collections import Counter
from datetime import UTC, datetime

import geopandas as gpd
import pandas as pd

from .common import OUT, log, staged
from .curated import load_curated
from .estimate import Estimator
from .export import LOOKUP_Z, write_lookup, write_points, write_service_area_tiles, write_states
from .search_index import build_search, write_json

SOURCES = [
    {"name": "EPA Safe Drinking Water Information System (ECHO SDWA download)",
     "url": "https://echo.epa.gov/tools/data-downloads/sdwa-download-summary", "license": "Public domain (US Government)"},
    {"name": "EPA ORD Community Water System Service Area Boundaries",
     "url": "https://github.com/USEPA/ORD_SAB_Model", "license": "Public domain (US Government)"},
    {"name": "EPA ORD water system buyer–seller table", "url": "https://github.com/USEPA/ORD_SAB_Model",
     "license": "Public domain (US Government)"},
    {"name": "NHDPlus Version 2.1 (EPA/USGS)", "url": "https://www.epa.gov/waterdata/nhdplus-national-data",
     "license": "Public domain (US Government)"},
    {"name": "USGS Principal Aquifers of the United States", "url": "https://www.sciencebase.gov/catalog/item/63140610d34e36012efa385d",
     "license": "Public domain (US Government)"},
    {"name": "US Census Bureau gazetteer and cartographic boundary files", "url": "https://www.census.gov/geographies/reference-files.html",
     "license": "Public domain (US Government)"},
]


def _strip_private(obj):
    if isinstance(obj, dict):
        return {k: _strip_private(v) for k, v in obj.items() if not k.startswith("_")}
    if isinstance(obj, list):
        return [_strip_private(v) for v in obj]
    return obj


def build(*, skip_basins: bool = False, only: list[str] | None = None) -> None:
    t0 = time.time()
    out = OUT / "data"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    systems = pd.read_parquet(staged("sdwa_systems.parquet"))
    facilities = pd.read_parquet(staged("sdwa_facilities.parquet"))
    areas = gpd.read_parquet(staged("service_areas.parquet")).to_crs(4326)
    quarter = staged("sdwa_quarter.txt").read_text().strip()

    hydro = None
    if staged("nhd_flowlines.parquet").exists():
        from .hydro import Hydro

        hydro = Hydro()
    else:
        log.warning("no NHD data staged: surface sources won't be located and there will be no traces")

    est = Estimator(
        systems=systems, facilities=facilities, areas=areas,
        buyers_sellers=pd.read_parquet(staged("buyers_sellers.parquet")),
        aquifers=gpd.read_parquet(staged("aquifers.parquet")).to_crs(4326),
        places=pd.read_parquet(staged("places.parquet")),
        geo_areas=pd.read_parquet(staged("sdwa_geo_areas.parquet")),
        hydro=hydro, curated=load_curated(), quarter=quarter,
    )
    log.info("estimator ready in %.0fs", time.time() - t0)

    pwsids = only or systems["PWSID"].tolist()
    records: dict[str, dict] = {}
    for k, p in enumerate(pwsids):
        rec = est.record(p)
        if rec is not None:
            rec["_areaKm2"] = float(est.area_km2.get(p, 0.0))
            records[p] = rec
        if k and k % 10000 == 0:
            log.info("estimated %d systems", k)
    log.info("estimated %d systems in %.0fs; %d traces requested", len(records), time.time() - t0, len(est.traces))

    traces: dict[str, dict] = {}
    if hydro is not None:
        for k, c in enumerate(sorted(est.traces)):
            t = hydro.trace(c, with_basin=not skip_basins)
            # A couple of miles up an unnamed creek says nothing useful (Kensico is fed by aqueducts).
            if t and t["miles"] >= 1 and (t["river"] != "Unnamed stream" or t["miles"] >= 10):
                traces[str(c)] = t
            if k and k % 500 == 0:
                log.info("traced %d of %d", k, len(est.traces))
        for t in traces.values():
            write_json(out / "traces" / f"{t['id']}.json", t)
    # Drop references to traces we couldn't build (shared source dicts are fixed everywhere at once).
    dropped = 0
    for rec in records.values():
        for s in rec["sources"] + [x for sl in rec["sellers"] for x in sl["sources"]]:
            if "trace" in s and s["trace"] not in traces:
                del s["trace"]
                dropped += 1
    log.info("wrote %d traces (%d source references dropped)", len(traces), dropped)

    for p, rec in records.items():
        write_json(out / "systems" / p[:2] / f"{p}.json", _strip_private(rec))

    lookup = write_lookup(areas, records, out)
    npoints = write_points(records, out)
    st = gpd.read_parquet(staged("states.parquet"))
    nstates = write_states(records, dict(zip(st["STUSPS"], st["NAME"])), out)
    search = build_search(pd.read_parquet(staged("zcta.parquet")), pd.read_parquet(staged("places.parquet")), systems, out)
    rivers = {}
    if hydro is not None:
        from .overview import build_rivers

        rivers = build_rivers(hydro, out / "rivers.bin")
    tiles = write_service_area_tiles(areas, records, out, OUT / "work")

    counts = {"systems": len(records), "traces": len(traces), "sourcePoints": npoints, "states": nstates,
              "lookupShards": lookup["shards"], **search, **{f"rivers_{k}": v for k, v in rivers.items()}}
    manifest = {
        "version": f"{quarter}-{datetime.now(UTC):%Y%m%d}",
        "built": datetime.now(UTC).isoformat(timespec="seconds"),
        "quarter": quarter,
        "lookupZoom": LOOKUP_Z,
        "counts": counts,
        "serviceAreaTiles": tiles,
        "sources": SOURCES,
    }
    write_json(out / "manifest.json", manifest)
    (OUT / "report.md").write_text(report(records, est.stats, counts, lookup))
    (OUT / "stats.json").write_text(json.dumps(dict(est.stats), indent=1))
    log.info("build complete in %.0fs: %s", time.time() - t0, counts)


def report(records: dict[str, dict], stats: dict, counts: dict, lookup: dict) -> str:
    conf_pop: Counter = Counter()
    conf_n: Counter = Counter()
    method_n: Counter = Counter()
    total_pop = 0
    for rec in records.values():
        own = [s for s in rec["sources"] if s["relation"] == "own"]
        surf = [s for s in own if s["kind"] in ("river", "reservoir", "other")]
        if not surf:
            continue
        best = min(s["confidence"] for s in surf)
        conf_pop[best] += rec["population"]
        conf_n[best] += 1
        total_pop += rec["population"]
        for s in surf:
            method_n[s["method"]] += 1
    lines = ["# Upstream data build", "", "## Counts", ""]
    lines += [f"- {k}: {v:,}" for k, v in counts.items()]
    lines += [f"- largest lookup shard: {lookup['biggestShardBytes'] / 1e3:.0f} KB", ""]
    lines += ["## Surface-water systems by best confidence", "", "| confidence | systems | population | share of pop |",
              "|---|---:|---:|---:|"]
    for c in "ABCD":
        share = conf_pop[c] / total_pop if total_pop else 0
        lines.append(f"| {c} | {conf_n[c]:,} | {conf_pop[c]:,} | {share:.1%} |")
    lines += ["", "## Surface sources by method", ""] + [f"- {k}: {v:,}" for k, v in method_n.most_common()]
    lines += ["", "## Estimator stats", ""] + [f"- {k}: {v:,}" for k, v in sorted(stats.items())]
    return "\n".join(lines) + "\n"
