"""CLI: python -m upstream_pipeline <command> [options]."""

from __future__ import annotations

import argparse
import sys
import time

from .common import log, setup_logging


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    ap = argparse.ArgumentParser(prog="upstream_pipeline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("stage", help="download and stage raw sources")
    st.add_argument("names", nargs="*", help="stages to run (default: all but nhd)")
    b = sub.add_parser("build", help="build site data from staged inputs")
    b.add_argument("--skip-basins", action="store_true", help="don't call NLDI for basins")
    b.add_argument("--only", nargs="*", help="limit to these PWSIDs (debugging)")
    args = ap.parse_args(argv)

    t = time.time()
    if args.cmd == "stage":
        from .stage import STAGES

        names = args.names or [n for n in STAGES if n != "nhd"]
        failed = []
        for n in names:
            log.info("=== stage %s", n)
            try:
                STAGES[n]()
            except Exception:  # noqa: BLE001
                log.exception("stage %s failed", n)
                failed.append(n)
        log.info("done in %.0fs; failed: %s", time.time() - t, failed or "none")
        return 1 if failed else 0
    if args.cmd == "build":
        from .build import build

        build(skip_basins=args.skip_basins, only=args.only)
        log.info("build done in %.0fs", time.time() - t)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
