"""Shared helpers: paths, cached downloads, logging."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path(os.environ.get("UPSTREAM_CACHE", ROOT / ".cache"))
RAW = CACHE / "raw"
STAGED = CACHE / "staged"
OUT = Path(os.environ.get("UPSTREAM_OUT", ROOT / "out"))
CURATED = ROOT / "curated"

UA = {"User-Agent": "upstream-watermap-pipeline/0.1 (+https://github.com/matthew6113/WaterMap)"}

log = logging.getLogger("upstream")


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")


def client(timeout: float = 120) -> httpx.Client:
    return httpx.Client(headers=UA, timeout=timeout, follow_redirects=True)


def download(url: str, name: str | None = None, *, retries: int = 4) -> Path:
    """Download url into the raw cache once; return the local path."""
    RAW.mkdir(parents=True, exist_ok=True)
    name = name or url.rstrip("/").split("/")[-1].split("?")[0]
    dest = RAW / name
    if dest.exists() and dest.stat().st_size > 0:
        log.info("cached %s (%.1f MB)", name, dest.stat().st_size / 1e6)
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        try:
            t = time.time()
            with client(timeout=900) as c, c.stream("GET", url) as r:
                r.raise_for_status()
                with tmp.open("wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        f.write(chunk)
            tmp.rename(dest)
            log.info("downloaded %s (%.1f MB) in %.0fs", name, dest.stat().st_size / 1e6, time.time() - t)
            record_provenance(url, dest)
            return dest
        except Exception as e:  # noqa: BLE001
            log.warning("download %s failed (attempt %d): %r", url, attempt, e)
            time.sleep(5 * attempt)
    raise RuntimeError(f"could not download {url}")


def record_provenance(url: str, path: Path) -> None:
    prov_path = CACHE / "provenance.json"
    prov = json.loads(prov_path.read_text()) if prov_path.exists() else {}
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    prov[path.name] = {
        "url": url,
        "bytes": path.stat().st_size,
        "sha256": h.hexdigest(),
        "retrieved": time.strftime("%Y-%m-%d"),
    }
    prov_path.write_text(json.dumps(prov, indent=1))


def staged(name: str) -> Path:
    STAGED.mkdir(parents=True, exist_ok=True)
    return STAGED / name
