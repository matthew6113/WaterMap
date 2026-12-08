"""Phase 0 probe: confirm every upstream data source before the real build.

Runs in GitHub Actions (open internet). Writes a Markdown + JSON report that the
workflow publishes as a release asset, so the results can be read without access
to Actions logs.

    python -m upstream_pipeline.probe --out probe-out
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

UA = {"User-Agent": "upstream-watermap-pipeline/0.1 (+https://github.com/matthew6113/WaterMap)"}

HEAD_URLS = {
    "sdwa_zip": "https://echo.epa.gov/files/echodownloads/SDWA_latest_downloads.zip",
    "epa_sab_page": "https://www.epa.gov/ground-water-and-drinking-water/public-water-system-service-areas",
    "gnis_domestic": "https://prd-tnm.s3.amazonaws.com/StagedProducts/GeographicNames/DomesticNames/DomesticNames_National_Text.zip",
    "hydrorivers_na": "https://data.hydrosheds.org/file/HydroRIVERS/HydroRIVERS_v10_na_shp.zip",
    "census_zcta_gaz": "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_zcta_national.zip",
    "census_place_gaz": "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip",
    "census_states_20m": "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_20m.zip",
    "nhdplus_national": "https://dmap-data-commons-ow.s3.amazonaws.com/NHDPlusV21/Data/NationalData/NHDPlusV21_NationalData_Seamless_Geodatabase_Lower48_07.7z",
    "geoconnex_pws": "https://reference.geoconnex.us/collections/pws?f=json",
    "geoconnex_mainstems": "https://reference.geoconnex.us/collections/mainstems?f=json",
    "sab_featureserver": "https://services.arcgis.com/cJ9YHowT8TU7DUyn/ArcGIS/rest/services/Water_System_Boundaries/FeatureServer?f=json",
}

SCIENCEBASE_ITEMS = {
    "principal_aquifers": "63140610d34e36012efa385d",
}

GOLDEN_NAME_PATTERNS = {
    "LADWP": r"LOS ANGELES.*(DEPT|DWP|CITY)",
    "MWD": r"METROPOLITAN WATER DIST",
    "NEW_ORLEANS": r"NEW ORLEANS",
    "LUBBOCK": r"LUBBOCK",
    "CRMWA": r"CANADIAN RIVER",
    "NYC": r"NEW YORK CITY|NYC",
}

KEY_CODE_COLUMNS = [
    "FACILITY_TYPE_CODE",
    "WATER_TYPE_CODE",
    "AVAILABILITY_CODE",
    "FACILITY_ACTIVITY_CODE",
    "IS_SOURCE_IND",
    "PRIMARY_SOURCE_CODE",
    "PWS_TYPE_CODE",
    "PWS_ACTIVITY_CODE",
    "IS_WHOLESALER_IND",
    "OWNER_TYPE_CODE",
    "SELLER_TREATMENT_CODE",
]


class Report:
    def __init__(self) -> None:
        self.md: list[str] = []
        self.data: dict[str, Any] = {}

    def h(self, text: str) -> None:
        self.md.append(f"\n## {text}\n")
        print(f"== {text}", flush=True)

    def line(self, text: str) -> None:
        self.md.append(text)
        print(text, flush=True)

    def code(self, text: str) -> None:
        self.md.append("```\n" + text.rstrip() + "\n```")
        print(text, flush=True)


def head(client: httpx.Client, url: str) -> dict[str, Any]:
    try:
        r = client.head(url, follow_redirects=True, timeout=60)
        if r.status_code in (403, 405) or "content-length" not in r.headers:
            r = client.get(url, follow_redirects=True, timeout=60, headers={"Range": "bytes=0-0"})
        size = r.headers.get("content-length")
        if "content-range" in r.headers:
            size = r.headers["content-range"].split("/")[-1]
        return {
            "status": r.status_code,
            "final_url": str(r.url),
            "size": int(size) if size and size.isdigit() else None,
            "content_type": r.headers.get("content-type"),
            "last_modified": r.headers.get("last-modified"),
        }
    except Exception as e:  # noqa: BLE001 - probe reports every failure
        return {"error": repr(e)}


def cors(client: httpx.Client, url: str) -> str | None:
    try:
        r = client.get(url, headers={"Origin": "https://matthew6113.github.io"}, timeout=60)
        return r.headers.get("access-control-allow-origin")
    except Exception as e:  # noqa: BLE001
        return f"error: {e!r}"


def download(client: httpx.Client, url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    with client.stream("GET", url, follow_redirects=True, timeout=600) as r:
        r.raise_for_status()
        with dest.open("wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    return dest


def probe_sdwa(client: httpx.Client, rep: Report, cache: Path) -> None:
    rep.h("ECHO SDWA bulk download")
    t = time.time()
    zpath = download(client, HEAD_URLS["sdwa_zip"], cache / "SDWA_latest_downloads.zip")
    rep.line(f"Downloaded {zpath.stat().st_size / 1e6:.1f} MB in {time.time() - t:.0f}s")
    zf = zipfile.ZipFile(zpath)
    rep.code("\n".join(f"{i.filename}\t{i.file_size / 1e6:.1f} MB" for i in zf.infolist()))
    sdwa: dict[str, Any] = {"files": {}}
    systems_rows: list[dict[str, str]] = []
    for info in zf.infolist():
        if not info.filename.lower().endswith(".csv"):
            continue
        with zf.open(info) as raw:
            text = io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
            reader = csv.DictReader(text)
            cols = reader.fieldnames or []
            sample: list[dict[str, str]] = []
            counts: dict[str, dict[str, int]] = {c: {} for c in KEY_CODE_COLUMNS if c in cols}
            scan_limit = 3_000_000 if "VIOLATION" not in info.filename.upper() else 50_000
            n = 0
            for row in reader:
                if n < 3:
                    sample.append(row)
                for c, cnt in counts.items():
                    v = row.get(c) or ""
                    cnt[v] = cnt.get(v, 0) + 1
                if "PUB_WATER_SYSTEMS" in info.filename.upper():
                    systems_rows.append(
                        {k: row.get(k, "") for k in ("PWSID", "PWS_NAME", "PWS_TYPE_CODE", "PWS_ACTIVITY_CODE",
                                                      "POPULATION_SERVED_COUNT", "PRIMARY_SOURCE_CODE",
                                                      "IS_WHOLESALER_IND", "STATE_CODE", "SUBMISSIONYEARQUARTER")}
                    )
                n += 1
                if n >= scan_limit:
                    break
        rep.line(f"\n### {info.filename} (scanned {n:,} rows)")
        rep.code(", ".join(cols))
        if sample:
            rep.code(json.dumps(sample[:2], indent=1)[:3000])
        for c, vc in counts.items():
            top = sorted(vc.items(), key=lambda kv: -kv[1])[:40]
            rep.line(f"- `{c}`: " + ", ".join(f"{k or '∅'}={v:,}" for k, v in top))
        sdwa["files"][info.filename] = {"columns": cols, "rows_scanned": n, "counts": counts}

    rep.h("Golden-case PWSID candidates (community systems, active)")
    for key, pat in GOLDEN_NAME_PATTERNS.items():
        rx = re.compile(pat)
        hits = [
            r for r in systems_rows
            if rx.search(r["PWS_NAME"].upper()) and r["PWS_ACTIVITY_CODE"] == "A"
        ]
        hits.sort(key=lambda r: -int(r["POPULATION_SERVED_COUNT"] or 0))
        rep.code(f"{key}:\n" + "\n".join(json.dumps(h) for h in hits[:8]))
    sdwa["quarters"] = sorted({r["SUBMISSIONYEARQUARTER"] for r in systems_rows})[-4:]
    rep.data["sdwa"] = sdwa

    # Facilities of the golden systems, so name matching can be designed against real names.
    golden_ids: set[str] = set()
    for key, pat in GOLDEN_NAME_PATTERNS.items():
        rx = re.compile(pat)
        best = sorted(
            (r for r in systems_rows if rx.search(r["PWS_NAME"].upper()) and r["PWS_ACTIVITY_CODE"] == "A"
             and r["PWS_TYPE_CODE"] == "CWS"),
            key=lambda r: -int(r["POPULATION_SERVED_COUNT"] or 0),
        )[:2]
        golden_ids.update(r["PWSID"] for r in best)
    fac_name = next((i.filename for i in zf.infolist() if "FACILITIES" in i.filename.upper()), None)
    if fac_name:
        rep.h("Facilities of golden systems")
        with zf.open(fac_name) as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline=""))
            rows = [r for r in reader if r.get("PWSID") in golden_ids]
        latest = max((r.get("SUBMISSIONYEARQUARTER", "") for r in rows), default="")
        rows = [r for r in rows if r.get("SUBMISSIONYEARQUARTER", "") == latest]
        keep = ("PWSID", "FACILITY_ID", "FACILITY_NAME", "FACILITY_TYPE_CODE", "WATER_TYPE_CODE",
                "AVAILABILITY_CODE", "FACILITY_ACTIVITY_CODE", "IS_SOURCE_IND", "SELLER_PWSID",
                "SELLER_PWS_NAME", "SELLER_TREATMENT_CODE")
        lines = [
            "\t".join(r.get(k, "") for k in keep)
            for r in rows
            if r.get("IS_SOURCE_IND") == "Y" or r.get("FACILITY_TYPE_CODE") in ("CC", "IN", "RS", "WL", "SP", "NP", "IG")
        ]
        rep.code("\t".join(keep) + "\n" + "\n".join(lines[:400]))


def probe_sciencebase(client: httpx.Client, rep: Report) -> None:
    rep.h("ScienceBase items")
    for key, item in SCIENCEBASE_ITEMS.items():
        try:
            r = client.get(f"https://www.sciencebase.gov/catalog/item/{item}?format=json", timeout=60)
            j = r.json()
            files = [{"name": f.get("name"), "size": f.get("size"), "url": f.get("url")} for f in j.get("files", [])]
            rep.line(f"- **{key}** `{item}`: {j.get('title')}")
            rep.code(json.dumps(files, indent=1))
            rep.data.setdefault("sciencebase", {})[key] = files
        except Exception as e:  # noqa: BLE001
            rep.line(f"- {key}: error {e!r}")
    # Mainstems: search for the latest release.
    try:
        r = client.get(
            "https://www.sciencebase.gov/catalog/items",
            params={"q": "mainstem rivers conterminous united states", "format": "json", "max": 10,
                    "fields": "title,files,webLinks"},
            timeout=60,
        )
        items = r.json().get("items", [])
        rep.line("\n**Mainstems search**")
        for it in items:
            files = [(f.get("name"), f.get("size")) for f in it.get("files", [])]
            rep.line(f"- `{it.get('id')}` {it.get('title')} files={files}")
    except Exception as e:  # noqa: BLE001
        rep.line(f"mainstems search error {e!r}")


def probe_epa_sab(client: httpx.Client, rep: Report) -> None:
    rep.h("EPA service area boundaries")
    try:
        r = client.get(HEAD_URLS["epa_sab_page"], timeout=60, follow_redirects=True)
        links = sorted(set(re.findall(r'href="([^"]+)"', r.text)))
        interesting = [l for l in links if re.search(r"(zip|gpkg|gdb|geojson|arcgis|github|download|hub)", l, re.IGNORECASE)]
        rep.code("\n".join(interesting[:80]))
    except Exception as e:  # noqa: BLE001
        rep.line(f"page error {e!r}")
    try:
        r = client.get("https://api.github.com/repos/USEPA/ORD_SAB_Model/contents/", timeout=60)
        rep.line("\n**USEPA/ORD_SAB_Model contents**")
        rep.code("\n".join(f"{x['type']}\t{x['path']}\t{x.get('size')}" for x in r.json()))
        rel = client.get("https://api.github.com/repos/USEPA/ORD_SAB_Model/releases", timeout=60).json()
        rep.line("**releases**")
        rep.code(json.dumps([{"tag": x.get("tag_name"), "assets": [(a["name"], a["size"], a["browser_download_url"]) for a in x.get("assets", [])]} for x in rel][:5], indent=1))
        for sub in ("Version_History", "Output_Data", "Data"):
            rr = client.get(f"https://api.github.com/repos/USEPA/ORD_SAB_Model/contents/{sub}", timeout=60)
            if rr.status_code == 200:
                rep.line(f"**{sub}/**")
                rep.code("\n".join(f"{x['type']}\t{x['path']}\t{x.get('size')}\t{x.get('download_url')}" for x in rr.json()))
    except Exception as e:  # noqa: BLE001
        rep.line(f"github error {e!r}")
    try:
        r = client.get(
            "https://services.arcgis.com/cJ9YHowT8TU7DUyn/ArcGIS/rest/services/Water_System_Boundaries/FeatureServer/0?f=json",
            timeout=60,
        )
        j = r.json()
        rep.line("\n**FeatureServer layer 0 fields**")
        rep.code("\n".join(f"{f['name']}\t{f['type']}\t{f.get('alias')}" for f in j.get("fields", [])))
        cnt = client.get(
            "https://services.arcgis.com/cJ9YHowT8TU7DUyn/ArcGIS/rest/services/Water_System_Boundaries/FeatureServer/0/query",
            params={"where": "1=1", "returnCountOnly": "true", "f": "json"}, timeout=60,
        ).json()
        rep.line(f"count: {cnt}")
        layers = client.get(
            "https://services.arcgis.com/cJ9YHowT8TU7DUyn/ArcGIS/rest/services/Water_System_Boundaries/FeatureServer?f=json",
            timeout=60).json()
        rep.code(json.dumps({"layers": layers.get("layers"), "maxRecordCount": layers.get("maxRecordCount")}, indent=1)[:3000])
    except Exception as e:  # noqa: BLE001
        rep.line(f"featureserver error {e!r}")


def probe_nldi(client: httpx.Client, rep: Report) -> None:
    rep.h("USGS NLDI")
    base = "https://api.water.usgs.gov/nldi/linked-data"
    pt = "POINT(-90.13 29.95)"  # New Orleans, Mississippi River
    try:
        r = client.get(f"{base}/hydrolocation", params={"coords": pt}, timeout=120)
        rep.line(f"hydrolocation {r.status_code}")
        rep.code(r.text[:1500])
        comid = None
        for feat in r.json().get("features", []):
            comid = feat["properties"].get("comid") or comid
        rep.line(f"comid={comid}")
        if comid:
            t = time.time()
            um = client.get(f"{base}/comid/{comid}/navigation/UM/flowlines", params={"distance": 6000}, timeout=300)
            feats = um.json().get("features", [])
            rep.line(f"UM flowlines: {len(feats)} features, {len(um.content) / 1e6:.1f} MB, {time.time() - t:.0f}s")
            if feats:
                rep.code(json.dumps(feats[0]["properties"]) + "\n" + json.dumps(feats[-1]["properties"]))
            t = time.time()
            b = client.get(f"{base}/comid/{comid}/basin", params={"simplified": "true", "splitCatchment": "false"}, timeout=600)
            rep.line(f"basin: status {b.status_code}, {len(b.content) / 1e6:.1f} MB, {time.time() - t:.0f}s")
            g = client.get(f"{base}/comid/{comid}/navigation/UM/nwissite", params={"distance": 100}, timeout=120)
            rep.line(f"nwissite UM 100km: {g.status_code}")
            rep.code(json.dumps([f["properties"] for f in g.json().get("features", [])][:5], indent=1))
        rep.line(f"CORS hydrolocation: {cors(client, f'{base}/hydrolocation?coords={pt}')}")
    except Exception as e:  # noqa: BLE001
        rep.line(f"nldi error {e!r}")
    rep.line(f"CORS waterdata ogcapi: {cors(client, 'https://api.waterdata.usgs.gov/ogcapi/v0/collections?f=json')}")
    rep.line(f"CORS geoconnex: {cors(client, HEAD_URLS['geoconnex_pws'])}")


def probe_geoconnex(client: httpx.Client, rep: Report) -> None:
    rep.h("Geoconnex reference samples")
    for coll, params in (
        ("mainstems", {"limit": 2, "f": "json"}),
        ("pws", {"limit": 1, "f": "json"}),
    ):
        try:
            r = client.get(f"https://reference.geoconnex.us/collections/{coll}/items", params=params, timeout=120)
            j = r.json()
            rep.line(f"**{coll}** matched={j.get('numberMatched')}")
            rep.code(json.dumps([f.get("properties") for f in j.get("features", [])], indent=1)[:3000])
        except Exception as e:  # noqa: BLE001
            rep.line(f"{coll} error {e!r}")


def probe_tools(rep: Report) -> None:
    rep.h("Tools on the runner")
    for cmd in (["tippecanoe", "--version"], ["ogr2ogr", "--version"], ["7z"], ["df", "-h", "/"], ["nproc"], ["free", "-g"]):
        if shutil.which(cmd[0]) is None:
            rep.line(f"- {cmd[0]}: not found")
            continue
        p = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=60)
        rep.code(f"$ {' '.join(cmd)}\n{(p.stdout or p.stderr)[:800]}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="probe-out")
    ap.add_argument("--cache", default=".cache")
    ap.add_argument("--skip-sdwa", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = Report()
    rep.line("# Upstream data probe")
    with httpx.Client(headers=UA, http2=False) as client:
        rep.h("HEAD checks")
        heads = {k: head(client, u) for k, u in HEAD_URLS.items()}
        rep.data["heads"] = heads
        for k, v in heads.items():
            rep.line(f"- `{k}`: {json.dumps(v)}")
        probe_tools(rep)
        for fn in (probe_epa_sab, probe_sciencebase, probe_geoconnex, probe_nldi):
            try:
                fn(client, rep)
            except Exception as e:  # noqa: BLE001
                rep.line(f"{fn.__name__} crashed: {e!r}")
        if not args.skip_sdwa:
            try:
                probe_sdwa(client, rep, Path(args.cache))
            except Exception as e:  # noqa: BLE001
                rep.line(f"probe_sdwa crashed: {e!r}")
    (out / "probe-report.md").write_text("\n".join(rep.md))
    (out / "probe-report.json").write_text(json.dumps(rep.data, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
