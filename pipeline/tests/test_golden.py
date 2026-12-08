"""Checks on a finished data build (skipped when there isn't one).

Run after `python -m upstream_pipeline build`; reads UPSTREAM_OUT/data.
"""

from __future__ import annotations

import json
import math

import pytest
import shapely
from shapely.geometry import shape

from upstream_pipeline.common import OUT

DATA = OUT / "data"
pytestmark = pytest.mark.skipif(not (DATA / "manifest.json").exists(), reason="no data build")


def load(rel: str) -> dict:
    return json.loads((DATA / rel).read_text())


def system(pwsid: str) -> dict:
    return load(f"systems/{pwsid[:2]}/{pwsid}.json")


def trace(tid: str) -> dict | None:
    p = DATA / "traces" / f"{tid}.json"
    return json.loads(p.read_text()) if p.exists() else None


def utility_at_zip(zip5: str) -> str | None:
    lon, lat = load(f"search/zip/{zip5[:3]}.json")[zip5]
    z = load("manifest.json")["lookupZoom"]
    n = 2**z
    x = math.floor((lon + 180) / 360 * n)
    r = math.radians(lat)
    y = math.floor((1 - math.log(math.tan(r) + 1 / math.cos(r)) / math.pi) / 2 * n)
    shard = load(f"lookup/{z}/{x}/{y}.json")
    pt = shapely.Point(lon, lat)
    hits = [s for s in shard["systems"] if shape(s["g"]).covers(pt)]
    hits.sort(key=lambda s: (s["w"], s["m"], s["a"]))
    return hits[0]["p"] if hits else None


@pytest.mark.parametrize("zip5, pwsid", [("70112", "LA1071009"), ("90012", "CA1910067"), ("79401", "TX1520002"),
                                         ("10001", "NY7003493")])
def test_zip_finds_utility(zip5, pwsid):
    assert utility_at_zip(zip5) == pwsid


def test_new_orleans_mississippi():
    rec = system("LA1071009")
    river = [s for s in rec["sources"] if s["kind"] == "river"]
    assert river and river[0]["name"] == "Mississippi River"
    t = trace(river[0]["trace"])
    assert t is not None
    assert 1900 <= t["miles"] <= 2700, t["miles"]
    assert t["outletClass"] == "gulf"
    assert len(t["basin"]["states"]) >= 8


def test_los_angeles_buys_from_mwd():
    rec = system("CA1910067")
    sellers = {s["pwsid"]: s for s in rec["sellers"]}
    assert "CA1910087" in sellers
    names = " ".join(s["name"] for s in sellers["CA1910087"]["sources"])
    assert "Colorado River" in names and "State Water Project" in names
    own = " ".join(s["name"] for s in rec["sources"] if s["relation"] == "own")
    assert "Los Angeles Aqueduct" in own


def test_lubbock_chain():
    rec = system("TX1520002")
    kinds = {s["kind"] for s in rec["sources"] if s["relation"] == "own"}
    assert {"reservoir", "groundwater"} <= kinds
    crmwa = next(s for s in rec["sellers"] if s["pwsid"] == "TX1970003")
    meredith = next(s for s in crmwa["sources"] if s["name"] == "Lake Meredith")
    t = trace(meredith["trace"])
    assert t is not None and "Canadian" in t["river"]


def test_new_york_reservoirs():
    rec = system("NY7003493")
    names = {s["name"] for s in rec["sources"]}
    wanted = {"Ashokan Reservoir", "Schoharie Reservoir", "Rondout Reservoir", "Neversink Reservoir",
              "Pepacton Reservoir", "Cannonsville Reservoir"}
    assert len(wanted & names) >= 5, names


def test_no_point_is_called_an_intake():
    for p in ("LA1071009", "CA1910067", "TX1520002", "NY7003493", "CA1910087"):
        for s in system(p)["sources"]:
            assert "intake" not in s["name"].lower()
