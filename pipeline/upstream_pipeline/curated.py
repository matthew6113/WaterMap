"""Hand-checked overrides from curated/sources_overrides.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field

import yaml

from .common import CURATED

KINDS = {"river", "reservoir", "groundwater", "spring", "other"}


@dataclass
class CuratedSource:
    name: str
    kind: str
    evidence: str
    nhd_river: str | None = None
    nhd_waterbody: str | None = None
    near: tuple[float, float] | None = None
    point: tuple[float, float] | None = None
    trace: bool = True
    uncertainty_km: float = 5
    aquifer: str | None = None


@dataclass
class CuratedEntry:
    pwsid: str
    citation: str
    as_of: str
    note: str = ""
    url: str | None = None
    replace_own: bool = False
    sources: list[CuratedSource] = field(default_factory=list)


def load_curated(path=None) -> dict[str, CuratedEntry]:
    path = path or CURATED / "sources_overrides.yaml"
    raw = yaml.safe_load(path.read_text()) or {}
    out: dict[str, CuratedEntry] = {}
    for pwsid, e in raw.items():
        srcs = []
        for s in e.get("sources") or []:
            if s["kind"] not in KINDS:
                raise ValueError(f"{pwsid}: bad kind {s['kind']}")
            if not (s.get("point") or ((s.get("nhd_river") or s.get("nhd_waterbody")) and s.get("near"))):
                raise ValueError(f"{pwsid}: source {s['name']} needs point, or nhd_* with near")
            srcs.append(CuratedSource(
                name=s["name"], kind=s["kind"], evidence=s.get("evidence", ""),
                nhd_river=s.get("nhd_river"), nhd_waterbody=s.get("nhd_waterbody"),
                near=tuple(s["near"]) if s.get("near") else None,
                point=tuple(s["point"]) if s.get("point") else None,
                trace=s.get("trace", True), uncertainty_km=float(s.get("uncertainty_km", 5)), aquifer=s.get("aquifer"),
            ))
        out[str(pwsid)] = CuratedEntry(
            pwsid=str(pwsid), citation=e["citation"], as_of=str(e.get("as_of", "")), note=" ".join(str(e.get("note", "")).split()),
            url=e.get("url"), replace_own=bool(e.get("replace_own")), sources=srcs,
        )
    return out
