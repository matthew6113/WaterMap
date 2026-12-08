"""Estimate each utility's sources from EPA's facility records.

EPA does not publish where intakes and wells are, so every location here is an estimate:
* surface water: the river or lake whose name matches the facility name, near the utility;
* groundwater: one marker for all wells, at the service area, plus the aquifer beneath it;
* purchased water: the seller's own sources, followed up the wholesale chain.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
import shapely.ops

from .common import log
from .curated import CuratedEntry
from .hydro import MI_PER_KM, Hydro, Match
from .names import ParsedName, parse_facility_name, similarity

AVAIL = {"P": ("permanent", 1.0), "S": ("seasonal", 0.5), "I": ("other", 0.5), "O": ("other", 0.5)}
AVAIL_RANK = {"P": 0, "S": 1, "I": 2, "O": 3}
PRIMARY_LABELS = {
    "GW": "Groundwater",
    "GWP": "Purchased groundwater",
    "SW": "Surface water",
    "SWP": "Purchased surface water",
    "GU": "Groundwater under the influence of surface water",
    "GUP": "Purchased groundwater under the influence of surface water",
}
OWNER = {"F": "Federal", "L": "Local government", "M": "Public/private", "N": "Native American", "P": "Private", "S": "State"}
SURFACE_TYPES = {"IN", "RS"}
PURCHASE_TYPES = {"CC", "NP"}
LSAD = re.compile(
    r"\s+(city and borough|consolidated government \(balance\)|metropolitan government \(balance\)|"
    r"unified government \(balance\)|metro government \(balance\)|urban county|city|town|village|borough|CDP|"
    r"municipality|comunidad|zona urbana)$",
    re.IGNORECASE,
)
SMALL_WORDS = {"of", "and", "the", "at", "in", "on", "de", "la", "del", "for"}
KEEP_UPPER = {"MUD", "WSC", "SUD", "PUD", "WCID", "FWSD", "PWS", "WD", "USA", "LLC", "II", "III", "MWD", "CRMWA",
              "LADWP", "SWBNO", "US", "WTP"}


def title_case(s: str) -> str:
    words = re.split(r"(\s+|-|/)", (s or "").strip().lower())
    out = []
    for i, w in enumerate(words):
        if not w.strip() or w in "-/":
            out.append(w)
        elif w.upper() in KEEP_UPPER:
            out.append(w.upper())
        elif i > 0 and w in SMALL_WORDS:
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:])
    s = "".join(out)
    return re.sub(r"\bMc(\w)", lambda m: "Mc" + m.group(1).upper(), s)


def place_key(name: str) -> str:
    # Strip legal suffixes until none is left: "Braintree Town city" -> "Braintree".
    prev, base = None, name
    while base != prev:
        prev, base = base, LSAD.sub("", base)
    return re.sub(r"[^a-z]", "", base.lower().replace("saint ", "st ").replace("st. ", "st "))


def as_int(v) -> int:
    try:
        return 0 if v is None or pd.isna(v) else int(v)
    except (TypeError, ValueError):
        return 0


def r2(v: float) -> float:
    """Round an estimated location to about 1 km."""
    return round(float(v), 2)


@dataclass
class Fac:
    name: str
    type: str
    water: str
    avail: str
    seller: str | None
    parsed: ParsedName


class Estimator:
    def __init__(self, systems: pd.DataFrame, facilities: pd.DataFrame, areas: gpd.GeoDataFrame,
                 buyers_sellers: pd.DataFrame, aquifers: gpd.GeoDataFrame, places: pd.DataFrame,
                 geo_areas: pd.DataFrame, hydro: Hydro | None, curated: dict[str, CuratedEntry], quarter: str):
        self.hydro = hydro
        self.curated = curated
        self.quarter = quarter
        self.sys = systems.drop_duplicates("PWSID").set_index("PWSID")

        fac = facilities[facilities["AVAILABILITY_CODE"].fillna("P") != "E"].copy()
        fac["SELLER_PWSID"] = fac["SELLER_PWSID"].where(fac["SELLER_PWSID"].notna() & (fac["SELLER_PWSID"] != ""), None)
        self.facs: dict[str, list[Fac]] = defaultdict(list)
        for r in fac.itertuples(index=False):
            nm = str(r.FACILITY_NAME or "")
            self.facs[r.PWSID].append(Fac(nm, str(r.FACILITY_TYPE_CODE or ""), str(r.WATER_TYPE_CODE or ""),
                                          str(r.AVAILABILITY_CODE or "P"),
                                          r.SELLER_PWSID if isinstance(r.SELLER_PWSID, str) and r.SELLER_PWSID else None, parse_facility_name(nm)))

        # Service areas: geometry, hub, area and how the boundary was drawn.
        areas = areas.drop_duplicates("PWSID").set_index("PWSID")
        self.area_geom: dict[str, shapely.Geometry] = dict(zip(areas.index, areas.geometry.values))
        eq = areas.geometry.to_crs(5070)
        self.area_km2 = dict(zip(areas.index, (eq.area / 1e6).round(3)))
        reps = areas.geometry.representative_point()
        self.hub: dict[str, tuple[float, float]] = {p: (pt.x, pt.y) for p, pt in zip(areas.index, reps)}
        sym = areas.get("Symbology_Field", pd.Series(index=areas.index, dtype=object)).fillna("")
        self.boundary = {p: ("system" if "system" in s.lower() else "modeled") for p, s in sym.items()}

        # City-name fallback hubs from the Census place gazetteer.
        pl = places.copy()
        pl["key"] = pl["name"].map(place_key)
        pl = pl.sort_values("aland", ascending=False).drop_duplicates(["state", "key"])
        self.place_ll = {(s, k): (lo, la) for s, k, lo, la in zip(pl["state"], pl["key"], pl["lon"], pl["lat"])}
        for p, row in self.sys.iterrows():
            if p not in self.hub:
                ll = self.place_ll.get((str(row["STATE_CODE"]), place_key(str(row.get("CITY_NAME") or ""))))
                if ll:
                    self.hub[p] = ll

        # Cities served.
        ga = geo_areas[geo_areas["CITY_SERVED"].notna()]
        self.cities = {p: sorted({title_case(re.sub(r"\s*\(.*?\)\s*", " ", c).strip()) for c in g["CITY_SERVED"]})[:8]
                       for p, g in ga.groupby("PWSID")}

        # Wholesale edges from facility records, plus EPA ORD's buyer/seller table as a fallback.
        self.bs: dict[str, list[str]] = defaultdict(list)
        for b, s in zip(buyers_sellers["Buyer_PWSID"], buyers_sellers["Seller_PWSID"]):
            if isinstance(b, str) and isinstance(s, str) and b != s:
                self.bs[b].append(s)
        self.buyers: dict[str, set[str]] = defaultdict(set)
        for p, fl in self.facs.items():
            for f in fl:
                if f.seller and f.seller != p:
                    self.buyers[f.seller].add(p)
        # Wholesalers without a mapped area: put them in the middle of their buyers.
        for s, bset in self.buyers.items():
            if s not in self.hub:
                pts = [self.hub[b] for b in bset if b in self.hub]
                if pts:
                    self.hub[s] = (float(np.median([x for x, _ in pts])), float(np.median([y for _, y in pts])))

        self.aq_geom = np.asarray(aquifers.geometry.values, dtype=object)
        self.aq_name = aquifers["AQ_NAME"].fillna("").astype(str).to_numpy()
        self.aq_tree = shapely.STRtree(self.aq_geom)

        self._own: dict[str, list[dict]] = {}
        self._purch: dict[str, list[dict]] = {}
        self.traces: set[int] = set()
        self.stats: dict[str, int] = defaultdict(int)

    # ------------------------------------------------------------------ helpers

    def radius_km(self, pwsid: str) -> float:
        a = self.area_km2.get(pwsid)
        return math.sqrt(a / math.pi) if a else 5.0

    def aquifer_at(self, lon: float, lat: float, search_deg: float = 0.3) -> str | None:
        """The USGS principal aquifer under a point, else the nearest one within about 30 km."""
        pt = shapely.Point(lon, lat)
        idx = self.aq_tree.query(pt.buffer(search_deg))
        best, best_d = None, float("inf")
        for i in idx:
            nm = self.aq_name[i]
            if not nm or "other rocks" in nm.lower():
                continue
            d = shapely.distance(self.aq_geom[i], pt)
            if d < best_d:
                best, best_d = nm, d
        return best

    def name_of(self, pwsid: str) -> str:
        if pwsid in self.sys.index:
            return title_case(str(self.sys.at[pwsid, "PWS_NAME"]))
        return pwsid

    @staticmethod
    def _best_avail(facs: list[Fac]) -> str:
        return min((f.avail for f in facs), key=lambda a: AVAIL_RANK.get(a, 9), default="P")

    def _source(self, pwsid: str, i: int, *, kind: str, name: str, point: tuple[float, float], unc: float, conf: str,
                method: str, evidence: str, facs: list[Fac], relation: str = "own", **extra) -> dict:
        av = self._best_avail(facs) if facs else "P"
        s = {
            "id": f"{pwsid}-{i}",
            "kind": kind,
            "name": name,
            "relation": relation,
            "point": [r2(point[0]), r2(point[1])],
            "uncertaintyKm": round(max(1.0, unc), 1),
            "confidence": conf,
            "method": method,
            "evidence": evidence,
            "facilityCount": len(facs),
            "availability": AVAIL.get(av, ("other", 0.5))[0],
        }
        names = sorted({f.name.strip() for f in facs if f.name.strip()})
        if names:
            s["facilityNames"] = names[:6]
        s.update({k: v for k, v in extra.items() if v is not None})
        return s

    def _with_trace(self, s: dict, m: Match | None, allow: bool = True) -> dict:
        if allow and m is not None and m.comid is not None:
            self.traces.add(int(m.comid))
            s["trace"] = str(m.comid)
        return s

    # ------------------------------------------------------------------ own sources

    def own_sources(self, pwsid: str) -> list[dict]:
        if pwsid in self._own:
            return self._own[pwsid]
        cur = self.curated.get(pwsid)
        out: list[dict] = []
        if cur and cur.sources:
            out = self._curated_sources(pwsid, cur)
        if not (cur and cur.replace_own):
            est = self._estimate_own(pwsid, start=len(out))
            have = {s["name"].lower() for s in out}
            out += [s for s in est if s["name"].lower() not in have]
        self._own[pwsid] = out
        return out

    def _curated_sources(self, pwsid: str, cur: CuratedEntry) -> list[dict]:
        out = []
        for i, c in enumerate(cur.sources):
            m = None
            if self.hydro and c.near and (c.nhd_river or c.nhd_waterbody):
                m = self.hydro.find_named(c.nhd_river or c.nhd_waterbody, c.near[0], c.near[1],
                                          "river" if c.nhd_river else "reservoir")
                if m is None:
                    log.warning("curated %s: could not resolve %s near %s", pwsid, c.nhd_river or c.nhd_waterbody, c.near)
                    self.stats["curated_unresolved"] += 1
                    # Lakes built after the NHD was mapped (Lake Alan Henry, Diamond Valley Lake) aren't in it:
                    # keep the curated location, and trace the biggest river right there if there is one.
                    river = next((x for x in self.hydro.nearby_water(None, c.near[0], c.near[1], km=2) if x.kind == "river"), None)
                    if river is not None and river.km <= 6:
                        pt = c.point or c.near
                        s = self._source(pwsid, i, kind=c.kind, name=c.name, point=pt, unc=c.uncertainty_km, conf="A",
                                         method="curated", evidence=c.evidence or f"From {cur.citation}.", facs=[],
                                         aquifer=c.aquifer)
                        out.append(self._with_trace(s, river, c.trace))
                        continue
            pt = (m.lon, m.lat) if m else (c.point or c.near)
            assert pt is not None
            s = self._source(pwsid, i, kind=c.kind, name=c.name, point=pt, unc=c.uncertainty_km, conf="A",
                             method="curated", evidence=c.evidence or f"From {cur.citation}.", facs=[],
                             aquifer=c.aquifer)
            out.append(self._with_trace(s, m, c.trace))
        return out

    def _estimate_own(self, pwsid: str, start: int = 0) -> list[dict]:
        facs = [f for f in self.facs.get(pwsid, []) if not f.seller and f.type not in PURCHASE_TYPES]
        hub = self.hub.get(pwsid)
        if hub is None:
            self.stats["no_hub"] += 1
            return []
        out: list[dict] = []
        i = start

        wells = [f for f in facs if f.type == "WL" or (f.type == "IG" and f.water != "SW")]
        springs = [f for f in facs if f.type == "SP" and f.water != "SW"]
        surface = [f for f in facs if f.type in SURFACE_TYPES or (f.type in {"IG", "SP"} and f.water == "SW")]

        if wells:
            aq = self.aquifer_at(*hub)
            unc = min(30.0, max(3.0, self.radius_km(pwsid)))
            name = aq or "Local groundwater"
            ev = (f"EPA lists {len(wells)} active well{'s' if len(wells) != 1 else ''}. Well locations aren't public, so the "
                  "marker shows the service area" + (f"; {aq} is the nearest USGS principal aquifer." if aq else "."))
            out.append(self._source(pwsid, i, kind="groundwater", name=name, point=hub, unc=unc, conf="C",
                                    method="service-area", evidence=ev, facs=wells, aquifer=aq))
            i += 1
            self.stats["groundwater"] += 1
        if springs:
            named = [f.parsed for f in springs if f.parsed.useful]
            nm = title_case(named[0].text) if len(named) == 1 else "Springs"
            if "SPRING" not in nm.upper():
                nm = f"{nm} springs" if nm != "Springs" else nm
            out.append(self._source(pwsid, i, kind="spring", name=nm, point=hub,
                                    unc=min(30.0, max(3.0, self.radius_km(pwsid))), conf="C", method="service-area",
                                    evidence=f"EPA lists {len(springs)} spring source{'s' if len(springs) != 1 else ''}; "
                                    "their locations aren't public.", facs=springs))
            i += 1
        if surface:
            out += self._surface(pwsid, surface, hub, i)
        return out

    def _surface(self, pwsid: str, surface: list[Fac], hub: tuple[float, float], i: int) -> list[dict]:
        out: list[dict] = []
        groups: dict[str, list[Fac]] = defaultdict(list)
        for f in surface:
            groups[f.parsed.text].append(f)
        matched: dict[str, tuple[Match, str, list[Fac]]] = {}
        loose: list[Fac] = []  # names that don't identify a water body
        named_miss: list[tuple[ParsedName, list[Fac]]] = []
        r = self.radius_km(pwsid)
        for fl in groups.values():
            p = fl[0].parsed
            if self.hydro is None or not p.useful:
                loose.extend(fl)
                continue
            ms = self.hydro.match(p, hub[0], hub[1], 25 + r)
            conf = None
            if ms:
                best = ms[0]
                second = next((m for m in ms[1:] if m.name != best.name), None)
                strong = best.sim >= 90 and (second is None or second.score < 0.6 * best.score)
                conf = "B" if strong else "C"
            else:
                ms = self.hydro.match(p, hub[0], hub[1], 200, min_sim=88)
                if ms:
                    best = ms[0]
                    second = next((m for m in ms[1:] if m.name != best.name), None)
                    # A far-off reservoir with an exact, unambiguous name (NYC's Catskill reservoirs) is still a match.
                    unique = second is None or second.score < 0.3 * best.score
                    conf = "B" if best.sim >= 95 and best.kind == "reservoir" and p.hint == "lake" and unique else "C"
            if conf:
                prev = matched.get(best.feature)
                if prev is None or (prev[1] > conf):
                    matched[best.feature] = (best, conf, (prev[2] if prev else []) + fl)
                else:
                    prev[2].extend(fl)
            elif p.hint in {"lake", "river"}:
                named_miss.append((p, fl))
            else:
                loose.extend(fl)

        if loose:
            if matched:
                # Unnamed intakes usually draw from the water the utility's named intakes use.
                key = max(matched, key=lambda k: len(matched[k][2]))
                matched[key][2].extend(loose)
                loose = []
            elif self.hydro is not None:
                near = self.hydro.nearby_water(self.area_geom.get(pwsid), hub[0], hub[1])
                if near:
                    m = near[0]
                    big = (m.kind == "river" and m.flow_cfs >= 1000) or (m.kind == "reservoir" and m.area_km2 >= 5)
                    huge = m.kind == "reservoir" and m.area_km2 >= 1000  # the Great Lakes, Okeechobee, Champlain
                    conf = "B" if huge else "C" if big else "D"
                    what = "river" if m.kind == "river" else "lake"
                    ev = (f"EPA's records don't name the water body. {m.name} is the "
                          f"{'largest ' + what if len(near) == 1 else 'biggest water'} touching the service area.")
                    s = self._source(pwsid, i, kind=m.kind, name=m.name, point=(m.lon, m.lat),
                                     unc={"B": 5, "C": 8}.get(conf, 15), conf=conf, method="nearby-water", evidence=ev, facs=loose)
                    out.append(self._with_trace(s, m))
                    i += 1
                    self.stats[f"surface_nearby_{conf}"] += 1
                    loose = []
            if loose:
                s = self._source(pwsid, i, kind="other", name="Surface water (location unknown)", point=hub,
                                 unc=min(30.0, max(5.0, r * 2)), conf="D", method="fallback",
                                 evidence="EPA lists surface-water sources here but doesn't say which water body.", facs=loose)
                out.append(s)
                i += 1
                self.stats["surface_unknown"] += 1

        still_missing = []
        for p, fl in named_miss:
            same = [k for k, (m, _c, _f) in matched.items() if similarity(p, m.name) >= 70]
            if same:
                matched[same[0]][2].extend(fl)
            else:
                still_missing.append((p, fl))
        named_miss = still_missing

        def size(m: Match) -> float:
            return m.flow_cfs / 300 if m.kind == "river" else m.area_km2

        # Surest first, then the biggest water: that is what the map shows as the main source.
        for _key, (m, conf, fl) in sorted(matched.items(), key=lambda kv: (kv[1][1], -size(kv[1][0]), -len(kv[1][2]))):
            kind = "river" if m.kind == "river" else "reservoir"
            facname = fl[0].name.strip()
            ev = (f"EPA lists a source named “{facname}”; {m.name} is the "
                  f"{'closest' if conf == 'B' else 'likeliest'} {'river' if kind == 'river' else 'lake or reservoir'} "
                  f"with that name ({m.km * MI_PER_KM:.0f} mi from the service area).")
            unc = 3.0 if conf == "B" else 8.0
            if kind == "reservoir":
                unc = min(15.0, max(unc, math.sqrt(max(m.area_km2, 0.1)) / 2))
            s = self._source(pwsid, i, kind=kind, name=m.name, point=(m.lon, m.lat), unc=unc, conf=conf,
                             method="name-match", evidence=ev, facs=fl)
            out.append(self._with_trace(s, m))
            i += 1
            self.stats[f"surface_named_{conf}"] += 1

        for p, fl in named_miss:
            kind = "reservoir" if p.hint == "lake" else "river"
            gaz = self.hydro.gazetteer_lake(p, hub[0], hub[1], 200) if self.hydro is not None and kind == "reservoir" else None
            if gaz is not None:
                gname, glon, glat, gkm = gaz
                s = self._source(pwsid, i, kind=kind, name=gname, point=(glon, glat), unc=4.0, conf="C",
                                 method="gazetteer",
                                 evidence=f"EPA lists a source named “{fl[0].name.strip()}”; {gname} is the nearest "
                                 f"lake or reservoir with that name in the USGS place-name gazetteer "
                                 f"({gkm * MI_PER_KM:.0f} mi from the service area).", facs=fl)
                out.append(s)
                i += 1
                self.stats["surface_gazetteer"] += 1
                continue
            s = self._source(pwsid, i, kind=kind, name=title_case(p.text), point=hub, unc=min(30.0, max(8.0, r * 2)),
                             conf="D", method="fallback",
                             evidence=f"EPA lists a source named “{fl[0].name.strip()}”, but we couldn't find that "
                             "water body on the map, so the marker shows the service area.", facs=fl)
            out.append(s)
            i += 1
            self.stats["surface_named_miss"] += 1
        return out

    # ------------------------------------------------------------------ purchased water

    def sellers_of(self, pwsid: str) -> list[tuple[str | None, list[Fac], str]]:
        """[(seller PWSID or None, facilities, how we know)] sorted by importance."""
        facs = self.facs.get(pwsid, [])
        by: dict[str | None, list[Fac]] = defaultdict(list)
        for f in facs:
            if f.seller and f.seller != pwsid:
                by[f.seller].append(f)
            elif f.type in PURCHASE_TYPES and not f.seller:
                by[None].append(f)
        out: list[tuple[str | None, list[Fac], str]] = [(s, fl, "facility") for s, fl in by.items() if s]
        unknown = by.get(None, [])
        primary = str(self.sys.at[pwsid, "PRIMARY_SOURCE_CODE"]) if pwsid in self.sys.index else ""
        if (unknown or (not out and primary.endswith("P"))) and self.bs.get(pwsid):
            for s in self.bs[pwsid]:
                if s not in by:
                    out.append((s, unknown, "ord"))
            unknown = []
        if unknown:
            out.append((None, unknown, "unknown"))
        out.sort(key=lambda t: (AVAIL_RANK.get(self._best_avail(t[1]), 9) if t[1] else 0, -len(t[1])))
        return out

    def purchased_sources(self, pwsid: str) -> list[dict]:
        if pwsid in self._purch:
            return self._purch[pwsid]
        out = []
        hub = self.hub.get(pwsid)
        for k, (seller, fl, how) in enumerate(self.sellers_of(pwsid)[:12]):
            i = 100 + k
            if seller is None:
                if hub is None:
                    continue
                out.append(self._source(pwsid, i, kind="purchased", name="Purchased water (seller not listed)", point=hub,
                                        unc=10, conf="D", method="fallback", relation="purchased",
                                        evidence=f"EPA lists {len(fl)} purchase connection{'s' if len(fl) != 1 else ''} without a seller.",
                                        facs=fl))
                continue
            sh = self.hub.get(seller) or hub
            if sh is None:
                continue
            ev = (f"EPA lists {len(fl)} connection{'s' if len(fl) != 1 else ''} buying water from {self.name_of(seller)}."
                  if how == "facility" else f"EPA's 2023 buyer–seller table lists {self.name_of(seller)} as a supplier.")
            out.append(self._source(pwsid, i, kind="purchased", name=self.name_of(seller), point=sh, unc=5,
                                    conf="B" if how == "facility" else "C", method="seller", relation="purchased",
                                    evidence=ev, facs=fl, seller=seller))
        self._purch[pwsid] = out
        return out

    def chain(self, pwsid: str, max_depth: int = 3, max_sellers: int = 8) -> list[dict]:
        out: list[dict] = []
        seen = {pwsid}
        frontier = [(pwsid, 0)]
        while frontier and len(out) < max_sellers:
            cur, d = frontier.pop(0)
            if d >= max_depth:
                continue
            for s in self.purchased_sources(cur):
                sp = s.get("seller")
                if not sp or sp in seen or len(out) >= max_sellers:
                    continue
                seen.add(sp)
                st = str(self.sys.at[sp, "STATE_CODE"]) if sp in self.sys.index else sp[:2]
                srcs = [x for x in self.own_sources(sp)] + [x for x in self.purchased_sources(sp)]
                rec = {"pwsid": sp, "name": self.name_of(sp), "state": st, "depth": d + 1, "buyer": cur, "sources": srcs}
                if sp in self.hub:
                    rec["hub"] = [round(self.hub[sp][0], 3), round(self.hub[sp][1], 3)]
                out.append(rec)
                frontier.append((sp, d + 1))
        return out

    # ------------------------------------------------------------------ records

    @staticmethod
    def mix(sources: list[dict]) -> dict[str, float]:
        w: dict[str, float] = {k: 0.0 for k in ("river", "reservoir", "groundwater", "spring", "purchased", "other")}
        for s in sources:
            k = s["kind"] if s["relation"] == "own" else "purchased"
            w[k] += {"permanent": 1.0}.get(s.get("availability", "permanent"), 0.5)
        tot = sum(w.values())
        return {k: round(v / tot, 3) if tot else 0.0 for k, v in w.items()}

    def record(self, pwsid: str) -> dict | None:
        if pwsid not in self.sys.index:
            return None
        row = self.sys.loc[pwsid]
        hub = self.hub.get(pwsid)
        own = self.own_sources(pwsid)
        purch = self.purchased_sources(pwsid)
        sources = own + purch
        primary = str(row.get("PRIMARY_SOURCE_CODE") or "")
        if not sources and hub is not None:
            # No usable facility records: fall back to EPA's primary-source code.
            kind = "purchased" if primary.endswith("P") else "groundwater" if primary.startswith("G") else "other"
            if kind == "groundwater":
                aq = self.aquifer_at(*hub)
                sources = [self._source(pwsid, 0, kind="groundwater", name=aq or "Local groundwater", point=hub,
                                        unc=min(30.0, max(3.0, self.radius_km(pwsid))), conf="D", method="fallback",
                                        evidence="EPA lists groundwater as the main source but no active wells.", facs=[],
                                        aquifer=aq)]
            elif kind == "purchased":
                sources = [self._source(pwsid, 0, kind="purchased", name="Purchased water (seller not listed)", point=hub,
                                        unc=10, conf="D", method="fallback", relation="purchased",
                                        evidence="EPA lists purchased water as the main source but no seller.", facs=[])]
            self.stats["primary_only"] += 1
        rec: dict = {
            "pwsid": pwsid,
            "name": title_case(str(row["PWS_NAME"])),
            "state": str(row["STATE_CODE"]) if pd.notna(row["STATE_CODE"]) else pwsid[:2],
            "population": as_int(row["POPULATION_SERVED_COUNT"]),
            "connections": as_int(row["SERVICE_CONNECTIONS_COUNT"]),
            "primarySource": primary,
            "primarySourceLabel": PRIMARY_LABELS.get(primary, "Unknown"),
            "wholesaler": str(row.get("IS_WHOLESALER_IND") or "N") == "Y",
            "boundary": self.boundary.get(pwsid, "none"),
            "mix": self.mix(sources),
            "sources": sources,
            "sellers": self.chain(pwsid),
            "quarter": self.quarter,
        }
        if hub:
            rec["hub"] = [round(hub[0], 3), round(hub[1], 3)]
        ot = OWNER.get(str(row.get("OWNER_TYPE_CODE") or ""))
        if ot:
            rec["ownerType"] = ot
        if pwsid in self.area_geom:
            b = self.area_geom[pwsid].bounds
            rec["bbox"] = [round(b[0], 3), round(b[1], 3), round(b[2], 3), round(b[3], 3)]
        cities = self.cities.get(pwsid) or ([title_case(str(row["CITY_NAME"]))] if pd.notna(row.get("CITY_NAME")) else [])
        if cities:
            rec["cities"] = cities
        buyers = self.buyers.get(pwsid)
        if buyers:
            pop = sum(as_int(self.sys.at[b, "POPULATION_SERVED_COUNT"]) for b in buyers if b in self.sys.index)
            rec["sellsTo"] = {"count": len(buyers), "population": pop}
        cur = self.curated.get(pwsid)
        if cur:
            c = {"note": cur.note, "citation": cur.citation, "asOf": cur.as_of}
            if cur.url:
                c["url"] = cur.url
            rec["curated"] = c
        return rec
