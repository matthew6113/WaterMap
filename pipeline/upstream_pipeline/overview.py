"""rivers.bin: big US rivers for the opening map's flowing pulses (format in src/map/flow/riversData.ts)."""

from __future__ import annotations

import itertools
import math
import struct
from pathlib import Path

import numpy as np
import shapely

from .common import log
from .hydro import OUTLETS, Hydro

MAX_CFS = 600_000


def build_rivers(hydro: Hydro, out: Path, min_cfs: float = 800, tol: float = 0.008) -> dict:
    sel = hydro.flow >= min_cfs
    pathlen = hydro.fl["pathlength"].astype(float).fillna(0).to_numpy()
    runs: list[list[int]] = []
    for rows in hydro.lp_rows.values():
        rows = rows[sel[rows]]
        if not len(rows):
            continue
        run = [int(rows[0])]
        for a, b in itertools.pairwise(rows):
            if hydro.dn[a] == b:
                run.append(int(b))
            else:
                runs.append(run)
                run = [int(b)]
        runs.append(run)

    starts, flows, classes, verts = [0], [], [], []
    lo, hi = math.log10(min_cfs), math.log10(MAX_CFS)
    for run in runs:
        pts: list[tuple[float, float, float]] = []
        for r in run:  # upstream first; each flowline is digitized downstream
            g = hydro.geom[r]
            parts = shapely.get_parts(g) if g.geom_type == "MultiLineString" else [g]
            xy = np.vstack([shapely.get_coordinates(p) for p in parts])
            if len(xy) < 2:
                continue
            seg = np.hypot(np.diff(xy[:, 0]) * math.cos(math.radians(xy[0, 1])), np.diff(xy[:, 1]))
            cum = np.concatenate(([0], np.cumsum(seg)))
            frac = cum / cum[-1] if cum[-1] > 0 else np.linspace(0, 1, len(xy))
            km = pathlen[r] + hydro.lengthkm[r] * (1 - frac)
            for (x, y), k in zip(xy, km):
                if not pts or (pts[-1][0], pts[-1][1]) != (x, y):
                    pts.append((x, y, k))
        if len(pts) < 2 or pts[0][2] - pts[-1][2] < 5:
            continue
        line = shapely.simplify(shapely.LineString(pts), tol)
        c = shapely.get_coordinates(line, include_z=True)
        if len(c) < 2:
            continue
        verts.append(c.astype(np.float32))
        starts.append(starts[-1] + len(c))
        q = float(hydro.flow[run].max())
        flows.append(min(1.0, max(0.0, (math.log10(q) - lo) / (hi - lo))))
        classes.append(float(OUTLETS[hydro.outlet_class(int(hydro.terminal[run[0]]))][0]))

    v = np.vstack(verts) if verts else np.zeros((0, 3), np.float32)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as f:
        f.write(b"UPRV")
        f.write(struct.pack("<III", 1, len(flows), len(v)))
        f.write(np.asarray(starts, dtype="<u4").tobytes())
        f.write(np.asarray(flows, dtype="<f4").tobytes())
        f.write(np.asarray(classes, dtype="<f4").tobytes())
        f.write(v.astype("<f4").tobytes())
    log.info("rivers.bin: %d lines, %d vertices, %.1f MB", len(flows), len(v), out.stat().st_size / 1e6)
    return {"lines": len(flows), "vertices": len(v)}
