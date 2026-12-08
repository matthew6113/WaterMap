"""Stage raw public datasets into compact parquet files.

Each stage function downloads one source (cached), filters it to what Upstream
needs, and writes `.cache/staged/<name>.parquet`. Staged files are published as
release assets so later steps (and local development) don't need the raw data.
"""

from __future__ import annotations

import io
import subprocess
import tarfile
import zipfile
from pathlib import Path

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyogrio
import shapely

from .common import RAW, download, log, staged

SDWA_URL = "https://echo.epa.gov/files/echodownloads/SDWA_latest_downloads.zip"
SAB_URL = "https://media.githubusercontent.com/media/USEPA/ORD_SAB_Model/main/Version_History/PWS_Boundaries_Latest.zip"
BUYERS_SELLERS_URL = "https://raw.githubusercontent.com/USEPA/ORD_SAB_Model/main/Output_Data/Buyers_Sellers_2023Q4.csv"
NHD_URL = (
    "https://dmap-data-commons-ow.s3.amazonaws.com/NHDPlusV21/Data/NationalData/"
    "NHDPlusV21_NationalData_Seamless_Geodatabase_Lower48_07.7z"
)
AQUIFERS_URL = (
    "https://www.sciencebase.gov/catalog/file/get/63140610d34e36012efa385d?f=__disk__96%2Ffb%2F93%2F"
    "96fb93341325200a6f6087f820bdfaa750462571"
)
ZCTA_GAZ_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_zcta_national.zip"
PLACE_GAZ_URL = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_place_national.zip"
STATES_URL = "https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_state_20m.zip"
GNIS_URL = "https://prd-tnm.s3.amazonaws.com/StagedProducts/GeographicNames/DomesticNames/DomesticNames_National_Text.zip"
GNIS_CLASSES = {"Lake", "Reservoir", "Spring", "Stream", "Canal", "Bay", "Swamp"}

SOURCE_FACILITY_TYPES = ("CC", "IN", "RS", "SP", "WL", "IG", "NP")


# --------------------------------------------------------------------------- SDWA

def stage_sdwa() -> None:
    zpath = download(SDWA_URL)
    xdir = RAW / "sdwa"
    xdir.mkdir(exist_ok=True)
    want = ["SDWA_PUB_WATER_SYSTEMS.csv", "SDWA_FACILITIES.csv", "SDWA_REF_CODE_VALUES.csv",
            "SDWA_GEOGRAPHIC_AREAS.csv", "SDWA_LCR_SAMPLES.csv"]
    with zipfile.ZipFile(zpath) as zf:
        for name in want:
            if not (xdir / name).exists():
                zf.extract(name, xdir)
    con = duckdb.connect()

    def csv(name: str) -> str:
        return f"read_csv('{xdir / name}', all_varchar=true, header=true, quote='\"', escape='\"', strict_mode=false)"

    quarter = con.execute(f"select max(SUBMISSIONYEARQUARTER) from {csv('SDWA_PUB_WATER_SYSTEMS.csv')}").fetchall()[0][0]
    log.info("SDWA latest quarter %s", quarter)

    con.execute(f"""
        create table fac as
        select PWSID, FACILITY_ID, FACILITY_NAME, FACILITY_TYPE_CODE, WATER_TYPE_CODE, AVAILABILITY_CODE,
               IS_SOURCE_IND, SELLER_PWSID, SELLER_PWS_NAME, SELLER_TREATMENT_CODE, FILTRATION_STATUS_CODE
        from {csv('SDWA_FACILITIES.csv')}
        where SUBMISSIONYEARQUARTER = '{quarter}' and FACILITY_ACTIVITY_CODE = 'A'
          and (IS_SOURCE_IND = 'Y' or FACILITY_TYPE_CODE in {SOURCE_FACILITY_TYPES})
    """)
    # Systems: active community systems, active wholesalers, and anyone who sells to them.
    con.execute(f"""
        create table sys as
        select PWSID, PWS_NAME, STATE_CODE, PRIMACY_AGENCY_CODE, PWS_TYPE_CODE, PWS_ACTIVITY_CODE, OWNER_TYPE_CODE,
               try_cast(POPULATION_SERVED_COUNT as bigint) as POPULATION_SERVED_COUNT,
               try_cast(SERVICE_CONNECTIONS_COUNT as bigint) as SERVICE_CONNECTIONS_COUNT,
               PRIMARY_SOURCE_CODE, GW_SW_CODE, IS_WHOLESALER_IND, CITY_NAME
        from {csv('SDWA_PUB_WATER_SYSTEMS.csv')}
        where SUBMISSIONYEARQUARTER = '{quarter}'
          and (
            (PWS_ACTIVITY_CODE = 'A' and (PWS_TYPE_CODE = 'CWS' or IS_WHOLESALER_IND = 'Y'))
            or PWSID in (select distinct SELLER_PWSID from fac where SELLER_PWSID is not null and SELLER_PWSID <> '')
          )
    """)
    con.execute("create table fac2 as select * from fac where PWSID in (select PWSID from sys)")
    con.execute(f"copy sys to '{staged('sdwa_systems.parquet')}' (format parquet)")
    con.execute(f"copy fac2 to '{staged('sdwa_facilities.parquet')}' (format parquet)")
    con.execute(f"copy (select * from {csv('SDWA_REF_CODE_VALUES.csv')}) to '{staged('sdwa_ref_codes.parquet')}' (format parquet)")
    con.execute(f"""
        copy (
          select PWSID, AREA_TYPE_CODE, STATE_SERVED, ZIP_CODE_SERVED, CITY_SERVED, COUNTY_SERVED
          from {csv('SDWA_GEOGRAPHIC_AREAS.csv')}
          where SUBMISSIONYEARQUARTER = '{quarter}' and PWSID in (select PWSID from sys)
        ) to '{staged('sdwa_geo_areas.parquet')}' (format parquet)
    """)
    con.execute(f"""
        copy (
          select * from {csv('SDWA_LCR_SAMPLES.csv')} where PWSID in (select PWSID from sys)
        ) to '{staged('sdwa_lcr.parquet')}' (format parquet)
    """)
    n_sys = con.execute("select count(*) from sys").fetchall()[0][0]
    n_fac = con.execute("select count(*) from fac2").fetchall()[0][0]
    log.info("staged %d systems, %d source facilities (quarter %s)", n_sys, n_fac, quarter)
    (staged("sdwa_quarter.txt")).write_text(quarter)


# --------------------------------------------------------------------------- service areas

def _find_vector(root: Path) -> tuple[Path, str]:
    candidates = list(root.rglob("*.gpkg")) + list(root.rglob("*.gdb")) + list(root.rglob("*.shp")) + list(
        root.rglob("*.geojson"))
    best: tuple[int, Path, str] | None = None
    for c in candidates:
        try:
            layers = pyogrio.list_layers(c)
        except Exception as e:  # noqa: BLE001
            log.info("skip %s: %s", c, e)
            continue
        for lname, gtype in layers:
            if gtype and "Polygon" in str(gtype):
                n = pyogrio.read_info(c, layer=lname)["features"]
                log.info("service-area candidate %s:%s %s features=%d", c.name, lname, gtype, n)
                if lname.upper() == "CWS":
                    n += 10**9  # always prefer the community water system layer
                if best is None or n > best[0]:
                    best = (n, c, lname)
    if best is None:
        raise RuntimeError(f"no polygon layer found under {root}")
    return best[1], best[2]


def stage_service_areas() -> None:
    zpath = download(SAB_URL)
    xdir = RAW / "sab"
    if not xdir.exists():
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(xdir)
    # Some releases nest another zip.
    for inner in xdir.rglob("*.zip"):
        target = inner.with_suffix("")
        if not target.exists():
            with zipfile.ZipFile(inner) as zf:
                zf.extractall(target)
    path, layer = _find_vector(xdir)
    info = pyogrio.read_info(path, layer=layer)
    log.info("service areas: %s layer=%s crs=%s fields=%s", path, layer, info["crs"], list(info["fields"]))
    gdf = pyogrio.read_dataframe(path, layer=layer, use_arrow=True)
    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    systems = pd.read_parquet(staged("sdwa_systems.parquet"), columns=["PWSID"])
    pwsid_col = next(c for c in gdf.columns if c.lower() == "pwsid")
    gdf = gdf.rename(columns={pwsid_col: "PWSID"})
    before = len(gdf)
    gdf = gdf[gdf["PWSID"].isin(set(systems["PWSID"]))].copy()
    log.info("kept %d of %d boundaries that match staged systems", len(gdf), before)
    drop = {"parcelnumb", "detailed_facility_report"}
    keep = [c for c in gdf.columns if c.lower() not in drop]
    gdf = gdf[keep]
    gdf["geometry"] = shapely.make_valid(gdf.geometry.values)
    gdf["geometry"] = shapely.simplify(gdf.geometry.values, 0.0001, preserve_topology=True)
    gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()]
    # Keep only polygonal parts (make_valid can return collections).
    gdf["geometry"] = [
        g if g.geom_type in ("Polygon", "MultiPolygon")
        else shapely.union_all([p for p in getattr(g, "geoms", []) if p.geom_type in ("Polygon", "MultiPolygon")])
        for g in gdf.geometry
    ]
    gdf = gdf.dissolve(by="PWSID", as_index=False, aggfunc="first")
    gdf.to_parquet(staged("service_areas.parquet"), compression="zstd")
    log.info("staged %d service areas", len(gdf))


def stage_buyers_sellers() -> None:
    p = download(BUYERS_SELLERS_URL)
    df = pd.read_csv(p, dtype=str)
    log.info("buyers/sellers columns %s rows %d", list(df.columns), len(df))
    df.to_parquet(staged("buyers_sellers.parquet"))


# --------------------------------------------------------------------------- NHDPlusV2

FLOW_FIELDS = ["COMID", "GNIS_NAME", "StreamOrde", "Hydroseq", "UpHydroseq", "DnHydroseq", "LevelPathI",
               "TerminalPa", "TerminalFl", "StartFlag", "LENGTHKM", "TotDASqKM", "QE_MA", "VE_MA", "VPUID",
               "FTYPE", "WBAREACOMI", "Pathlength", "Divergence", "MinElevSmo"]


def _field_map(path: Path, layer: str, wanted: list[str]) -> dict[str, str]:
    fields = list(pyogrio.read_info(path, layer=layer)["fields"])
    lower = {f.lower(): f for f in fields}
    out = {}
    for w in wanted:
        if w.lower() in lower:
            out[w] = lower[w.lower()]
        else:
            log.warning("field %s not in %s (has %s)", w, layer, fields[:80])
    return out


def stage_nhd() -> None:
    sevenz = download(NHD_URL)
    xdir = RAW / "nhd"
    gdbs = list(xdir.rglob("*.gdb")) if xdir.exists() else []
    if not gdbs:
        xdir.mkdir(exist_ok=True)
        log.info("extracting NHDPlusV2 (this takes a while)")
        subprocess.run(["7z", "x", "-y", f"-o{xdir}", str(sevenz)], check=True, stdout=subprocess.DEVNULL)
        sevenz.unlink()  # free disk
        gdbs = list(xdir.rglob("*.gdb"))
    gdb = gdbs[0]
    layers = pyogrio.list_layers(gdb)
    log.info("NHD layers: %s", layers.tolist())
    flow_layer = next(l for l, _ in layers if l.lower() == "nhdflowline_network")
    wb_layer = next(l for l, _ in layers if l.lower() == "nhdwaterbody")

    fmap = _field_map(gdb, flow_layer, FLOW_FIELDS)
    attrs = pyogrio.read_dataframe(gdb, layer=flow_layer, columns=list(fmap.values()), read_geometry=False,
                                   use_arrow=True)
    attrs = attrs.rename(columns={v: k for k, v in fmap.items()})
    attrs.columns = [c.lower() for c in attrs.columns]
    log.info("flowline attributes: %d rows", len(attrs))
    attrs["comid"] = attrs["comid"].astype("int64")

    lp_max = attrs.groupby("levelpathi")["streamorde"].transform("max")
    named = attrs["gnis_name"].notna() & (attrs["gnis_name"].astype(str).str.len() > 0)
    keep = (lp_max >= 4) | (named & (attrs["streamorde"] >= 3))
    if "ftype" in attrs:
        keep &= attrs["ftype"].astype(str).str.lower() != "coastline"
    terminal = attrs["hydroseq"] == attrs["terminalpa"]
    wanted_ids = set(attrs.loc[keep | terminal, "comid"].tolist())
    log.info("selected %d flowlines (+terminals) for geometry", len(wanted_ids))

    # Stream geometry in batches; keep only selected COMIDs.
    comid_field = fmap["COMID"]
    geoms: dict[int, bytes] = {}
    wanted_arr = np.fromiter(wanted_ids, dtype="int64")
    # open_arrow can't force 2D; drop Z/M after decoding instead.
    with pyogrio.open_arrow(gdb, layer=flow_layer, columns=[comid_field], batch_size=200_000, use_pyarrow=True) as src:
        meta, reader = src
        geom_col = meta.get("geometry_name") or "wkb_geometry"
        for batch in reader:
            ids = batch.column(comid_field).to_numpy(zero_copy_only=False).astype("int64")
            wkb = batch.column(geom_col)
            mask = np.isin(ids, wanted_arr)
            for i, g in zip(ids[mask], np.asarray(wkb.to_pylist(), dtype=object)[mask]):
                geoms[int(i)] = g
    log.info("collected %d geometries", len(geoms))

    sel = attrs[attrs["comid"].isin(geoms.keys())].copy()
    sel_geom = shapely.force_2d(shapely.from_wkb([geoms[c] for c in sel["comid"]]))
    geoms.clear()
    sel_geom = shapely.line_merge(sel_geom)  # MultiLineString parts -> LineString where possible

    # Terminals: last vertex of each terminal flowline.
    term = sel[sel["hydroseq"] == sel["terminalpa"]].copy()
    tg = sel_geom[(sel["hydroseq"] == sel["terminalpa"]).to_numpy()]
    ends = [shapely.get_point(shapely.get_geometry(g, -1) if g.geom_type == "MultiLineString" else g, -1) for g in tg]
    term["lon"] = shapely.get_x(ends)
    term["lat"] = shapely.get_y(ends)
    # Smoothed elevation (cm) where the network ends: ~0 at the sea, not in a closed basin.
    tcols = ["terminalpa", "vpuid", "lon", "lat", "totdasqkm"] + (["minelevsmo"] if "minelevsmo" in term else [])
    term[tcols].to_parquet(staged("nhd_terminals.parquet"))

    keep_mask = sel["comid"].isin(attrs.loc[keep, "comid"]).to_numpy()
    flow = gpd.GeoDataFrame(sel[keep_mask].reset_index(drop=True),
                            geometry=shapely.simplify(sel_geom[keep_mask], 0.0002), crs=4326)
    flow.to_parquet(staged("nhd_flowlines.parquet"), compression="zstd")
    log.info("staged %d flowlines", len(flow))

    # Waterbodies: named lakes/reservoirs with their outlet flowline.
    wfmap = _field_map(gdb, wb_layer, ["COMID", "GNIS_NAME", "AREASQKM", "FTYPE"])
    wb = pyogrio.read_dataframe(gdb, layer=wb_layer, columns=list(wfmap.values()), use_arrow=True, force_2d=True)
    wb = wb.rename(columns={v: k.lower() for k, v in wfmap.items()})
    wb = wb[wb["gnis_name"].notna() & (wb["areasqkm"] >= 0.1)
            & wb["ftype"].astype(str).str.lower().isin(["lakepond", "reservoir"])].copy()
    wb["comid"] = wb["comid"].astype("int64")
    inside = attrs[attrs["wbareacomi"].notna() & (attrs["wbareacomi"] > 0)][["wbareacomi", "comid", "hydroseq"]]
    outlet = inside.sort_values("hydroseq").groupby("wbareacomi").first().reset_index()
    wb = wb.merge(outlet.rename(columns={"wbareacomi": "comid", "comid": "outlet_comid"})[["comid", "outlet_comid"]],
                  on="comid", how="left")
    rp = wb.geometry.representative_point()
    wb["lon"], wb["lat"] = rp.x, rp.y
    wb["geometry"] = shapely.simplify(wb.geometry.values, 0.0005, preserve_topology=True)
    wb.to_parquet(staged("nhd_waterbodies.parquet"), compression="zstd")
    log.info("staged %d named waterbodies", len(wb))


# --------------------------------------------------------------------------- aquifers, census

AQUIFER_FILES = {
    "usaq.tar.gz": AQUIFERS_URL,
    "aquifrp025.tar.gz": (
        "https://www.sciencebase.gov/catalog/file/get/63140610d34e36012efa385d?f=__disk__d2%2F00%2F47%2F"
        "d2004727e873c49f4f2164608091fa009d4122d8"
    ),
}


def stage_aquifers() -> None:
    for fname, url in AQUIFER_FILES.items():
        p = download(url, fname)
        xdir = RAW / "aquifers" / fname.split(".")[0]
        if not xdir.exists():
            with tarfile.open(p) as tf:
                log.info("%s members: %s", fname, [m.name for m in tf.getmembers()][:60])
                tf.extractall(xdir, filter="data")
        candidates = [*xdir.rglob("*.shp"), *xdir.rglob("*.e00"), *xdir.rglob("*.gpkg")]
        candidates += [d.parent for d in xdir.rglob("pal.adf")]  # ArcInfo coverages
        for cand in candidates:
            try:
                layers = pyogrio.list_layers(cand)
            except Exception as e:  # noqa: BLE001
                log.info("cannot open %s: %r", cand, e)
                continue
            log.info("aquifer candidate %s layers %s", cand, layers.tolist())
            for lname, gtype in layers:
                if not gtype or "Polygon" not in str(gtype):
                    continue
                gdf = pyogrio.read_dataframe(cand, layer=lname)
                log.info("aquifers %s:%s columns %s crs %s n=%d", cand.name, lname, list(gdf.columns), gdf.crs, len(gdf))
                if gdf.crs is None:
                    minx, miny, maxx, maxy = gdf.total_bounds
                    if -180 <= minx and maxx <= 180 and -90 <= miny and maxy <= 90:
                        log.warning("no CRS; coordinates look geographic, assuming NAD83")
                        gdf = gdf.set_crs(4269)
                    else:
                        log.warning("no CRS; assuming USGS Albers equal-area conic")
                        gdf = gdf.set_crs("ESRI:102039")
                gdf = gdf.to_crs(4326)
                gdf["geometry"] = shapely.simplify(shapely.make_valid(gdf.geometry.values), 0.002,
                                                   preserve_topology=True)
                gdf.to_parquet(staged("aquifers.parquet"), compression="zstd")
                return
    raise RuntimeError("no aquifer polygons found")


def _read_gaz(url: str) -> pd.DataFrame:
    p = download(url)
    with zipfile.ZipFile(p) as zf:
        name = next(n for n in zf.namelist() if n.endswith(".txt"))
        text = zf.read(name).decode("latin-1")
    df = pd.read_csv(io.StringIO(text), sep="\t", dtype=str)
    df.columns = [c.strip() for c in df.columns]
    return df


def stage_census() -> None:
    z = _read_gaz(ZCTA_GAZ_URL)
    z = pd.DataFrame({"zip": z["GEOID"].str.zfill(5), "lat": z["INTPTLAT"].astype(float),
                      "lon": z["INTPTLONG"].str.strip().astype(float)})
    z.to_parquet(staged("zcta.parquet"))
    pl = _read_gaz(PLACE_GAZ_URL)
    pl = pd.DataFrame({"geoid": pl["GEOID"], "state": pl["USPS"], "name": pl["NAME"],
                       "lat": pl["INTPTLAT"].astype(float), "lon": pl["INTPTLONG"].str.strip().astype(float),
                       "aland": pl["ALAND"].astype(float)})
    pl["pop"] = 0  # Census API now needs a key; rank by land area instead
    pl.to_parquet(staged("places.parquet"))
    sp = download(STATES_URL)
    st = pyogrio.read_dataframe(f"/vsizip/{sp}")
    st = st.to_crs(4326)[["STUSPS", "NAME", "STATEFP", "geometry"]]
    st.to_parquet(staged("states.parquet"))
    log.info("staged %d ZCTAs, %d places, %d states", len(z), len(pl), len(st))


def stage_gnis() -> None:
    """Names and points of lakes, reservoirs and springs: NHDPlusV2 leaves many big reservoirs unnamed."""
    p = download(GNIS_URL, "DomesticNames_National_Text.zip")
    with zipfile.ZipFile(p) as z:
        members = [n for n in z.namelist() if n.lower().endswith(".txt")]
        log.info("GNIS zip members: %s", members[:10])
        name = next((n for n in members if "national" in n.lower()), members[0])
        with z.open(name) as f:
            df = pd.read_csv(f, sep="|", dtype=str, encoding="utf-8-sig", on_bad_lines="skip", low_memory=False)
    log.info("GNIS columns: %s (%d rows)", list(df.columns), len(df))
    cols = {c.lower(): c for c in df.columns}

    def col(*names: str) -> str:
        for n in names:
            if n in cols:
                return cols[n]
        raise KeyError(f"none of {names} in {list(df.columns)}")

    out = pd.DataFrame({
        "name": df[col("feature_name")],
        "cls": df[col("feature_class")],
        "state": df[col("state_name", "state_alpha")],
        "lat": pd.to_numeric(df[col("prim_lat_dec", "prim_lat_dec_deg")], errors="coerce"),
        "lon": pd.to_numeric(df[col("prim_long_dec", "prim_lon_dec", "prim_long_dec_deg")], errors="coerce"),
    })
    out = out[out["cls"].isin(GNIS_CLASSES) & out["lat"].notna() & out["lon"].notna() & (out["lat"] != 0)]
    out.to_parquet(staged("gnis_water.parquet"))
    log.info("staged %d GNIS water names: %s", len(out), out["cls"].value_counts().to_dict())


STAGES = {
    "sdwa": stage_sdwa,
    "service_areas": stage_service_areas,
    "buyers_sellers": stage_buyers_sellers,
    "aquifers": stage_aquifers,
    "census": stage_census,
    "gnis": stage_gnis,
    "nhd": stage_nhd,
}

_ = pa  # pyarrow is required by pyogrio.open_arrow
