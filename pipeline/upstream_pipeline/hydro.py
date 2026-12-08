"""River network lookups on the staged NHDPlusV2 subset.

* Find a named river or lake near a utility.
* Walk a river's main stem (its NHDPlus level path) up to the headwaters.
* Work out where a river ends up (outlet class) and which states drain into it.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
import shapely.geometry
import shapely.ops

from .common import log, staged
from .names import ParsedName, normalize_feature_name, similarity

KM_PER_DEG = 111.32
MI_PER_KM = 0.621371
SQMI_PER_SQKM = 0.386102

OUTLETS = {
    "atlantic": (0, "Atlantic Ocean"),
    "gulf": (1, "Gulf of Mexico"),
    "pacific": (2, "Pacific Ocean"),
    "greatlakes": (3, "Great Lakes"),
    "hudson": (4, "Hudson Bay"),
    "closed": (5, "a closed basin"),
}


def km_box(lon: float, lat: float, km: float) -> shapely.Geometry:
    ry = km / KM_PER_DEG
    rx = km / (KM_PER_DEG * max(0.2, math.cos(math.radians(lat))))
    return shapely.box(lon - rx, lat - ry, lon + rx, lat + ry)


def approx_km(geoms, lon: float, lat: float) -> np.ndarray:
    """Distance in km from (lon, lat) to each geometry, in a local equirectangular frame."""
    k = math.cos(math.radians(lat))
    pt = shapely.Point(0, 0)
    moved = shapely.transform(np.asarray(geoms, dtype=object), lambda c: np.column_stack(((c[:, 0] - lon) * k, c[:, 1] - lat)))
    return shapely.distance(moved, pt) * KM_PER_DEG


@dataclass
class Match:
    kind: str  # "river" or "reservoir"
    name: str
    score: float
    sim: float
    km: float
    lon: float
    lat: float
    comid: int | None  # flowline to trace from
    feature: str  # stable key, e.g. "wb:123" or "lp:456"
    area_km2: float = 0.0
    flow_cfs: float = 0.0


def name_from_gnis(wb: gpd.GeoDataFrame, gnis: pd.DataFrame, near_deg: float = 0.01,
                   relabel_km2: tuple[float, float] = (10.0, 1000.0)) -> pd.Series:
    """Fix NHDPlusV2 lake names with GNIS lake and reservoir points.

    * Blank names: take the GNIS name of a point inside the lake (or, for lakes of 0.5 km² and
      up, next to it, since reservoir points often sit on the dam).
    * Wrong names on big lakes: NHDPlusV2 carries a few, e.g. Lake Travis labelled "Lake Marble
      Falls". When a lake in the ``relabel_km2`` size range holds GNIS points but none of them,
      and no point at its edge, carries its NHD name, use the GNIS name instead. The Great Lakes
      are left alone: NHD clips them at the border, so their own GNIS points can fall outside.
    Where several points qualify, a lake or reservoir name beats a pond's, a reservoir beats a
    natural lake, then the point deepest inside the outline wins (island ponds sit near a shore).
    """
    names = wb["gnis_name"].fillna("").astype(str).str.strip()
    g = gnis[gnis["cls"].isin(["Lake", "Reservoir"]) & gnis["name"].notna() & gnis["lat"].notna()]
    g = g[(g["name"].astype(str).str.strip() != "") & ~g["name"].astype(str).str.contains("(historical)", regex=False)]
    g = g.reset_index(drop=True)
    if g.empty:
        return names
    geoms = np.asarray(wb.geometry.values, dtype=object)
    pts = shapely.points(g["lon"].to_numpy(), g["lat"].to_numpy())
    gname = g["name"].astype(str).to_numpy()
    gcls = g["cls"].astype(str).to_numpy()
    gkey = [normalize_feature_name(n) for n in gname]
    tree = shapely.STRtree(geoms)

    def by_lake(predicate: str, **kw) -> dict[int, list[int]]:
        pi, wi = tree.query(pts, predicate=predicate, **kw)
        out: dict[int, list[int]] = {}
        for p, w in zip(pi, wi):
            out.setdefault(int(w), []).append(int(p))
        return out

    inside = by_lake("within")
    near = by_lake("dwithin", distance=near_deg)
    # A lake keeps its NHD name only if a GNIS point of that name is in it or right at its edge.
    edge = by_lake("dwithin", distance=0.003)

    def same(a: tuple[str, frozenset[str]], b: tuple[str, frozenset[str]]) -> bool:
        return a[1] == b[1] if a[1] and b[1] else a[0] == b[0]

    def best(w: int, cand: list[int]) -> str:
        edge_line = shapely.boundary(geoms[w])
        depth = shapely.distance(pts[cand], edge_line) * np.asarray([shapely.within(pts[c], geoms[w]) for c in cand])
        pond = np.asarray(["POND" in gkey[c][0].split() for c in cand])
        natural = np.asarray([gcls[c] != "Reservoir" for c in cand])  # "Kensico Reservoir" over "Kensico Lake"
        order = np.lexsort((-depth, natural, pond))
        return str(gname[cand[int(order[0])]])

    area = wb["areasqkm"].astype(float).fillna(0).to_numpy()
    cur = names.to_numpy().copy()
    lo, hi = relabel_km2
    filled = relabelled = 0
    for w in range(len(wb)):
        if cur[w] == "":
            cand = inside.get(w) or (near.get(w) if area[w] >= 0.5 else None)
            if cand:
                names.iat[w] = best(w, cand)
                filled += 1
        elif lo <= area[w] < hi and w in inside:
            key = normalize_feature_name(cur[w])
            if not any(same(gkey[p], key) for p in edge.get(w, [])):
                names.iat[w] = best(w, inside[w])
                relabelled += 1
                log.info("hydro: relabelled lake %s (%.0f km²) %r -> %r", wb.at[w, "comid"], area[w], cur[w], names.iat[w])
    log.info("hydro: named %d unnamed lakes and relabelled %d from GNIS", filled, relabelled)
    return names


def name_rivers_from_gnis(levelpath: np.ndarray, hydroseq: np.ndarray, names: np.ndarray, flow: np.ndarray,
                          end_xy: np.ndarray, dn: np.ndarray, gnis: pd.DataFrame, min_cfs: float = 100,
                          near_deg: float = 0.005) -> np.ndarray:
    """Name unnamed stretches of big rivers from GNIS stream points.

    NHDPlusV2 leaves some main stems blank where they run through a mapped river area: the
    American River through Sacramento, for one. A GNIS stream's point marks its mouth, so the
    nearest stream point to the downstream end of a blank run names that run, up to the first
    named segment. The river it flows into can't name it (its own mouth is elsewhere).
    """
    out = names.copy()
    g = gnis[(gnis["cls"] == "Stream") & gnis["name"].notna() & gnis["lat"].notna()]
    g = g[~g["name"].astype(str).str.contains("(historical)", regex=False)].reset_index(drop=True)
    if g.empty:
        return out
    df = pd.DataFrame({"lp": levelpath, "hs": hydroseq, "blank": np.char.str_len(names.astype(str)) == 0, "row": np.arange(len(names))})
    df = df.sort_values(["lp", "hs"])  # downstream first within each level path
    df["run"] = (~df["blank"]).groupby(df["lp"]).cumsum()
    blank = df[df["blank"]]
    heads = blank.groupby(["lp", "run"], sort=False)["row"].first()
    heads = heads[flow[heads.to_numpy()] >= min_cfs]
    if heads.empty:
        return out
    pts = shapely.points(g["lon"].to_numpy(), g["lat"].to_numpy())
    tree = shapely.STRtree(pts)
    ends = shapely.points(end_xy[heads.to_numpy()])
    hi, pi = tree.query(ends, predicate="dwithin", distance=near_deg)
    if len(hi) == 0:
        return out
    d = shapely.distance(ends[hi], pts[pi])
    best: dict[int, tuple[float, int]] = {}
    head_rows = heads.to_numpy()
    for h, p, dd in zip(hi, pi, d):
        down = dn[head_rows[h]]
        if down >= 0 and names[down] == g.at[int(p), "name"]:
            continue
        if h not in best or dd < best[h][0]:
            best[int(h)] = (float(dd), int(p))
    keys = list(heads.index)
    runs = blank.groupby(["lp", "run"], sort=False)["row"].apply(list)
    named = 0
    for h, (_dd, p) in best.items():
        rows = runs[keys[h]]
        out[rows] = str(g.at[p, "name"])
        named += len(rows)
    log.info("hydro: named %d unnamed river segments in %d runs from GNIS stream mouths", named, len(best))
    return out


class Hydro:
    def __init__(self) -> None:
        fl = gpd.read_parquet(staged("nhd_flowlines.parquet"))
        fl.columns = [c.lower() if c != "geometry" else c for c in fl.columns]
        fl = fl.reset_index(drop=True)
        self.fl = fl
        self.geom = np.asarray(fl.geometry.values, dtype=object)
        self.tree = shapely.STRtree(self.geom)
        self.n = len(fl)
        self.comid_idx = pd.Series(np.arange(self.n), index=fl["comid"].astype("int64").to_numpy())
        self.hs_idx = pd.Series(np.arange(self.n), index=fl["hydroseq"].astype("int64").to_numpy())
        self.hydroseq = fl["hydroseq"].astype("int64").to_numpy()
        self.levelpath = fl["levelpathi"].astype("int64").to_numpy()
        self.lengthkm = fl["lengthkm"].astype(float).fillna(0).to_numpy()
        self.names = fl["gnis_name"].fillna("").astype(str).to_numpy()
        self.flow = fl["qe_ma"].astype(float).fillna(0).clip(lower=0).to_numpy()
        self.area = fl["totdasqkm"].astype(float).fillna(0).to_numpy()
        self.terminal = fl["terminalpa"].astype("int64").to_numpy()
        dn = fl["dnhydroseq"].fillna(0).astype("int64").to_numpy()
        self.dn = self.hs_idx.reindex(dn).fillna(-1).astype("int64").to_numpy()
        self.lp_rows = {lp: rows[np.argsort(-self.hydroseq[rows])] for lp, rows in fl.groupby("levelpathi").indices.items()}
        # Upstream/downstream endpoints of each flowline (digitized in flow direction).
        first = [shapely.get_geometry(g, 0) if g.geom_type == "MultiLineString" else g for g in self.geom]
        last = [shapely.get_geometry(g, -1) if g.geom_type == "MultiLineString" else g for g in self.geom]
        p0 = shapely.get_point(first, 0)
        p1 = shapely.get_point(last, -1)
        self.start_xy = np.column_stack((shapely.get_x(p0), shapely.get_y(p0)))
        self.end_xy = np.column_stack((shapely.get_x(p1), shapely.get_y(p1)))
        log.info("hydro: %d flowlines, %d level paths", self.n, len(self.lp_rows))
        gnis = pd.read_parquet(staged("gnis_water.parquet")) if staged("gnis_water.parquet").exists() else None
        self.names = np.asarray([n.strip() for n in self.names], dtype=object)
        if gnis is not None:
            self.names = name_rivers_from_gnis(self.levelpath, self.hydroseq, self.names.astype(str), self.flow,
                                               self.end_xy, self.dn, gnis).astype(object)

        wb = gpd.read_parquet(staged("nhd_waterbodies.parquet")).reset_index(drop=True)
        wb["gnis_name"] = wb["gnis_name"].fillna("").astype(str)
        if gnis is not None:
            wb["gnis_name"] = name_from_gnis(wb, gnis)
        self.wb = wb
        self.wb_geom = np.asarray(wb.geometry.values, dtype=object)
        self.wb_tree = shapely.STRtree(self.wb_geom)
        self.wb_names = wb["gnis_name"].fillna("").astype(str).to_numpy()
        self.wb_area = wb["areasqkm"].astype(float).fillna(0).to_numpy()
        self.wb_outlet = wb["outlet_comid"].to_numpy()
        log.info("hydro: %d named lakes and reservoirs", len(wb))

        st = gpd.read_parquet(staged("states.parquet")).to_crs(4326).reset_index(drop=True)
        self.state_codes = st["STUSPS"].tolist()
        self.state_geom = np.asarray(st.geometry.values, dtype=object)
        self.state_tree = shapely.STRtree(self.state_geom)
        land = shapely.union_all(self.state_geom)
        self.coast = shapely.boundary(land)
        shapely.prepare(self.coast)

        self.term = pd.read_parquet(staged("nhd_terminals.parquet")).drop_duplicates("terminalpa").set_index("terminalpa")
        # Named lakes and reservoirs from the gazetteer, for names the NHD outlines don't carry
        # (Muscoot Reservoir is drawn as part of New Croton; newer lakes aren't drawn at all).
        if gnis is not None:
            gl = gnis[gnis["cls"].isin(["Lake", "Reservoir"]) & gnis["name"].notna() & gnis["lat"].notna()]
            gl = gl[~gl["name"].astype(str).str.contains("(historical)", regex=False)].reset_index(drop=True)
        else:
            gl = pd.DataFrame({"name": [], "lon": [], "lat": []})
        self.gaz_names = gl["name"].astype(str).to_numpy()
        self.gaz_xy = gl[["lon", "lat"]].to_numpy(dtype=float)
        self.gaz_tree = shapely.STRtree(shapely.points(self.gaz_xy)) if len(gl) else None
        self._outlet_cache: dict[int, str] = {}
        self._up_states: list[int] | None = None
        self._children: list[list[int]] | None = None

    # ------------------------------------------------------------------ matching

    def lake_point(self, j: int, lon: float, lat: float) -> tuple[float, float]:
        """Inside a small lake; on the near shore of a big one (Lake Michigan's middle is no source)."""
        if self.wb_area[j] < 50:
            return float(self.wb.at[j, "lon"]), float(self.wb.at[j, "lat"])
        g = self.wb_geom[j]
        p = shapely.ops.nearest_points(g.boundary, shapely.Point(lon, lat))[0]
        return float(p.x), float(p.y)

    @lru_cache(maxsize=200_000)  # noqa: B019 - one Hydro per build
    def _sim(self, parsed: ParsedName, name: str) -> float:
        return similarity(parsed, name)

    def match(self, parsed: ParsedName, lon: float, lat: float, radius_km: float, min_sim: float = 82) -> list[Match]:
        """Named rivers and lakes within radius_km of (lon, lat) whose name agrees with the facility name."""
        if not parsed.useful:
            return []
        box = km_box(lon, lat, radius_km)
        out: list[Match] = []

        # Rivers: one candidate per distinct name, at its closest flowline.
        idx = self.tree.query(box)
        if len(idx):
            names = self.names[idx]
            by_name: dict[str, list[int]] = {}
            for i, nm in zip(idx, names):
                if nm:
                    by_name.setdefault(nm, []).append(int(i))
            for nm, rows in by_name.items():
                s = self._sim(parsed, nm)
                if s < min_sim:
                    continue
                rows_a = np.asarray(rows)
                d = approx_km(self.geom[rows_a], lon, lat)
                j = int(rows_a[int(np.argmin(d))])
                km = float(d.min())
                if km > radius_km:
                    continue
                p = shapely.line_interpolate_point(self.geom[j], shapely.line_locate_point(self.geom[j], shapely.Point(lon, lat)))
                out.append(Match("river", nm, 0.0, s, km, float(p.x), float(p.y), int(self.fl.at[j, "comid"]),
                                 f"lp:{self.levelpath[j]}", flow_cfs=float(self.flow[j]), area_km2=float(self.area[j])))

        # Lakes and reservoirs.
        widx = self.wb_tree.query(box)
        if len(widx):
            by_name = {}
            for i in widx:
                nm = self.wb_names[i]
                if nm:
                    by_name.setdefault(nm, []).append(int(i))
            for nm, rows in by_name.items():
                s = self._sim(parsed, nm)
                if s < min_sim:
                    continue
                rows_a = np.asarray(rows)
                d = approx_km(self.wb_geom[rows_a], lon, lat)
                # Prefer the biggest of same-named lakes that are about as close.
                best = min(range(len(rows_a)), key=lambda k: (d[k] - 2 * math.log10(1 + self.wb_area[rows_a[k]])))
                j = int(rows_a[best])
                km = float(d[best])
                if km > radius_km:
                    continue
                oc = self.wb_outlet[j]
                comid = int(oc) if oc is not None and not pd.isna(oc) else None
                lx, ly = self.lake_point(j, lon, lat)
                out.append(Match("reservoir", nm, 0.0, s, km, lx, ly, comid, f"wb:{int(self.wb.at[j, 'comid'])}",
                                 area_km2=float(self.wb_area[j])))

        for m in out:
            size = math.log10(1 + (m.area_km2 if m.kind == "reservoir" else m.flow_cfs / 50))
            prefer = 1.0
            if parsed.hint == "lake" and m.kind == "river" or parsed.hint == "river" and m.kind == "reservoir":
                prefer = 0.6
            m.score = (m.sim / 100) ** 2 * math.exp(-m.km / max(15.0, radius_km / 2)) * (1 + 0.15 * size) * prefer
        out.sort(key=lambda m: -m.score)
        return out

    def nearby_water(self, area: shapely.Geometry | None, lon: float, lat: float, km: float = 5) -> list[Match]:
        """Big rivers and lakes touching the service area (or near the hub), biggest first."""
        if area is not None and not area.is_empty:
            k = math.cos(math.radians(lat))
            zone = shapely.buffer(area, km / KM_PER_DEG / max(k, 0.3))
        else:
            zone = km_box(lon, lat, km * 3)
        out: list[Match] = []
        idx = self.tree.query(zone, predicate="intersects")
        if len(idx):
            j = int(idx[int(np.argmax(self.flow[idx]))])
            if self.flow[j] > 0:
                p = shapely.line_interpolate_point(self.geom[j], shapely.line_locate_point(self.geom[j], shapely.Point(lon, lat)))
                out.append(Match("river", self.names[j] or "Unnamed river", 0, 0, float(approx_km([self.geom[j]], lon, lat)[0]),
                                 float(p.x), float(p.y), int(self.fl.at[j, "comid"]), f"lp:{self.levelpath[j]}",
                                 flow_cfs=float(self.flow[j]), area_km2=float(self.area[j])))
        widx = self.wb_tree.query(zone, predicate="intersects")
        if len(widx):
            j = int(widx[int(np.argmax(self.wb_area[widx]))])
            oc = self.wb_outlet[j]
            lx, ly = self.lake_point(j, lon, lat)
            out.append(Match("reservoir", self.wb_names[j] or "Unnamed lake", 0, 0,
                             float(approx_km([self.wb_geom[j]], lon, lat)[0]), lx, ly,
                             int(oc) if oc is not None and not pd.isna(oc) else None,
                             f"wb:{int(self.wb.at[j, 'comid'])}", area_km2=float(self.wb_area[j])))
        # A big river usually beats a small lake; a big lake beats a creek.
        def weight(m: Match) -> float:
            return m.flow_cfs / 300 if m.kind == "river" else m.area_km2
        out.sort(key=lambda m: -weight(m))
        return out

    def gazetteer_lake(self, parsed: ParsedName, lon: float, lat: float, radius_km: float) -> tuple[str, float, float, float] | None:
        """(name, lon, lat, km) of the nearest GNIS lake or reservoir point whose name agrees."""
        if self.gaz_tree is None or not parsed.useful:
            return None
        idx = self.gaz_tree.query(km_box(lon, lat, radius_km))
        best: tuple[float, int] | None = None
        for i in idx:
            if self._sim(parsed, self.gaz_names[i]) < 92:
                continue
            km = float(approx_km([shapely.Point(self.gaz_xy[i])], lon, lat)[0])
            if km <= radius_km and (best is None or km < best[0]):
                best = (km, int(i))
        if best is None:
            return None
        i = best[1]
        return str(self.gaz_names[i]), float(self.gaz_xy[i, 0]), float(self.gaz_xy[i, 1]), best[0]

    def find_named(self, name: str, lon: float, lat: float, kind: str, radius_km: float = 120) -> Match | None:
        """Resolve a curated "nhd_river"/"nhd_waterbody" name near a point."""
        target, _ = normalize_feature_name(name)
        box = km_box(lon, lat, radius_km)
        if kind == "river":
            idx = self.tree.query(box)
            rows = [int(i) for i in idx if normalize_feature_name(self.names[i])[0] == target]
            if not rows:
                return None
            rows_a = np.asarray(rows)
            d = approx_km(self.geom[rows_a], lon, lat)
            j = int(rows_a[int(np.argmin(d))])
            p = shapely.line_interpolate_point(self.geom[j], shapely.line_locate_point(self.geom[j], shapely.Point(lon, lat)))
            return Match("river", self.names[j], 1, 100, float(d.min()), float(p.x), float(p.y), int(self.fl.at[j, "comid"]),
                         f"lp:{self.levelpath[j]}", flow_cfs=float(self.flow[j]), area_km2=float(self.area[j]))
        idx = self.wb_tree.query(box)
        rows = [int(i) for i in idx if normalize_feature_name(self.wb_names[i])[0] == target]
        if not rows:
            return None
        rows_a = np.asarray(rows)
        d = approx_km(self.wb_geom[rows_a], lon, lat)
        j = int(rows_a[int(np.argmin(d))])
        oc = self.wb_outlet[j]
        lx, ly = self.lake_point(j, lon, lat)
        return Match("reservoir", self.wb_names[j], 1, 100, float(d.min()), lx, ly,
                     int(oc) if oc is not None and not pd.isna(oc) else None,
                     f"wb:{int(self.wb.at[j, 'comid'])}", area_km2=float(self.wb_area[j]))

    # ------------------------------------------------------------------ outlets and states

    def outlet_class(self, terminalpa: int) -> str:
        if terminalpa in self._outlet_cache:
            return self._outlet_cache[terminalpa]
        cls = "gulf"
        if terminalpa in self.term.index:
            t = self.term.loc[terminalpa]
            vpu = str(t["vpuid"]).upper()
            lon, lat = float(t["lon"]), float(t["lat"])
            # The state outlines' edge: the coast, plus the Canadian and Mexican borders where rivers
            # like the Colorado leave the country. Bays and sounds count as land in these outlines,
            # so a river ending far from that edge may still reach the sea up an estuary...
            inland = shapely.distance(self.coast, shapely.Point(lon, lat)) > 0.15
            elev = t.get("minelevsmo")
            if inland and elev is not None and not pd.isna(elev) and float(elev) > -9000:
                # ...which it does if it ends at sea level (centimetres). Closed basins end high (Great
                # Salt Lake, ~1,280 m) or below the sea (Salton Sea, Death Valley).
                inland = not (-1500 <= float(elev) <= 1500)
            if vpu.startswith("04"):
                cls = "greatlakes"
            elif vpu.startswith("09"):
                cls = "hudson"
            elif vpu.startswith("16") or inland:
                cls = "closed"
            elif vpu in {"01", "02", "03N"}:
                cls = "atlantic"
            elif vpu == "03S":
                cls = "atlantic" if lon > -81.3 and lat > 25.6 else "gulf"
            elif vpu[:2] in {"14", "15", "17", "18"}:
                cls = "pacific"
            else:
                cls = "gulf"
        self._outlet_cache[terminalpa] = cls
        return cls

    def _state_bits(self) -> np.ndarray:
        """Bit mask of the state each flowline's upstream end lies in."""
        pts = shapely.points(self.start_xy)
        pi, si = self.state_tree.query(pts, predicate="within")
        bits = np.zeros(self.n, dtype=np.int64)
        bits[pi] = np.left_shift(np.int64(1), si.astype(np.int64))
        return bits

    def _ensure_network(self) -> None:
        if self._up_states is not None:
            return
        own = self._state_bits()
        order = np.argsort(-self.hydroseq)  # upstream first
        up = own.astype(object).tolist()
        dn = self.dn
        children: list[list[int]] = [[] for _ in range(self.n)]
        for r in order:
            d = dn[r]
            if d >= 0:
                up[d] |= up[r]
                children[d].append(int(r))
        self._up_states = up
        self._children = children
        log.info("hydro: upstream state sets ready")

    def states_upstream(self, row: int) -> list[str]:
        self._ensure_network()
        assert self._up_states is not None
        m = int(self._up_states[row])
        return sorted(self.state_codes[i] for i in range(len(self.state_codes)) if m >> i & 1)

    def basin_polygon(self, row: int) -> shapely.Geometry | None:
        """Rough watershed outline: grid cells covering the river network upstream of a flowline."""
        self._ensure_network()
        assert self._children is not None
        stack, seen = [row], []
        while stack:
            r = stack.pop()
            seen.append(r)
            stack.extend(self._children[r])
        if len(seen) < 3:
            return None
        rows = np.asarray(seen)
        xy = np.vstack((self.start_xy[rows], self.end_xy[rows]))
        area = max(self.area[row], 1.0)
        cell = min(0.5, max(0.02, math.sqrt(area) / 30 / KM_PER_DEG))
        cells = np.unique(np.floor(xy / cell).astype(np.int64), axis=0)
        boxes = shapely.box(cells[:, 0] * cell, cells[:, 1] * cell, (cells[:, 0] + 1) * cell, (cells[:, 1] + 1) * cell)
        poly = shapely.union_all(boxes)
        poly = shapely.buffer(shapely.buffer(poly, cell * 0.9), -cell * 0.6)
        poly = shapely.simplify(poly, cell * 0.4)
        if poly.is_empty:
            return None
        return poly

    # ------------------------------------------------------------------ traces

    def trace(self, comid: int, *, with_basin: bool = True) -> dict | None:
        """Main stem from the headwaters down to this flowline."""
        if comid not in self.comid_idx.index:
            return None
        row = int(self.comid_idx[comid])
        lp = self.levelpath[row]
        rows = self.lp_rows.get(lp)
        if rows is None:
            return None
        rows = rows[self.hydroseq[rows] >= self.hydroseq[row]]  # headwater first
        if not len(rows):
            return None
        coords: list[tuple[float, float]] = []
        for r in rows:
            g = self.geom[r]
            parts = shapely.get_parts(g) if g.geom_type == "MultiLineString" else [g]
            for part in parts:
                for x, y in shapely.get_coordinates(part):
                    if not coords or coords[-1] != (x, y):
                        coords.append((x, y))
        if len(coords) < 2:
            return None
        km = float(self.lengthkm[rows].sum())
        tol = min(0.01, max(0.0005, km / 2000 * 0.01))
        line = shapely.simplify(shapely.LineString(coords), tol)
        path = [[round(x, 4), round(y, 4)] for x, y in shapely.get_coordinates(line)]

        weights = Counter()
        for r in rows:
            if self.names[r]:
                weights[self.names[r]] += self.lengthkm[r]
        river = weights.most_common(1)[0][0] if weights else (self.names[row] or "Unnamed stream")

        hx, hy = coords[0]
        headwater = None
        widx = self.wb_tree.query(km_box(hx, hy, 1.5), predicate="intersects")
        if len(widx):
            j = int(widx[int(np.argmax(self.wb_area[widx]))])
            headwater = self.wb_names[j]

        cls = self.outlet_class(int(self.terminal[row]))
        out = {
            "id": str(comid),
            "river": river,
            "miles": round(km * MI_PER_KM, 1),
            "path": path,
            "outlet": OUTLETS[cls][1],
            "outletClass": cls,
            "headwaterPoint": [round(hx, 3), round(hy, 3)],
        }
        if headwater:
            out["headwater"] = headwater
        basin: dict = {"areaSqMi": round(float(self.area[row]) * SQMI_PER_SQKM), "states": self.states_upstream(row)}
        if with_basin:
            poly = self.basin_polygon(row)
            if poly is not None:
                basin["geometry"] = shapely.geometry.mapping(shapely.set_precision(poly, 0.001))
        out["basin"] = basin
        return out
