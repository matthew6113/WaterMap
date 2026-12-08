# Upstream

**Where your tap water comes from.** Enter a ZIP code or town, or click the map, to see which
utility serves that spot, where it draws its water, who it buys water from, and how far upstream the
river behind it begins.

Upstream covers the roughly 50,000 community water systems in the United States, using public data
from the EPA, the USGS and the Census Bureau. The EPA withholds the locations of intakes and wells for
security reasons, so every source location here is an estimate. Source markers are rounded to about
a kilometer, drawn with an uncertainty halo, and never mark a facility. See [About](about.html) for
the method.

## How it fits together

```
pipeline/          Python (uv): download, stage and build the data
  upstream_pipeline/
    stage.py       public sources -> compact parquet (run in GitHub Actions)
    names.py       facility-name cleanup and matching
    hydro.py       NHDPlus river network: matching, upstream traces, outlets, basins
    estimate.py    each utility's sources, wholesale chain and supply mix
    curated.py     hand-checked overrides (curated/sources_overrides.yaml)
    overview.py    rivers.bin for the opening map
    export.py      lookup shards, per-utility JSON, state lists, PMTiles
src/               TypeScript + MapLibre front end (Vite)
scripts/           data fetch, fixture cutting, state-page prerendering
tests/             unit (Vitest), end-to-end (Playwright), fixtures
```

Data flows through GitHub Releases rather than git:

1. `data-stage.yml` downloads the sources and publishes parquet extracts to the `staged-v1` release.
2. `data-build.yml` builds the site data and publishes `data.tar.gz` to the `data-latest` release.
3. `deploy.yml` (manual) builds the site with that data and publishes it to GitHub Pages.

## Develop

```bash
npm install
```

```bash
npm run data:release
```

```bash
npm run dev
```

`npm run data:release` downloads the latest data build into `public/data/`. Use
`npm run data:fixtures` for the small test data set instead.

Checks:

```bash
npm run typecheck && npm test
```

```bash
npm run data:fixtures && npm run build && npm run e2e -- --trace off
```

```bash
cd pipeline && uv run ruff check upstream_pipeline && uv run pytest -q
```

To rebuild the data locally, download the staged parquet files from the `staged-v1` release into
`pipeline/.cache/staged/`, then run `uv run python -m upstream_pipeline build` in `pipeline/`.

## Corrections

If a utility's sources look wrong, open an issue with a link to its water quality report or
website. Hand-checked sources live in `pipeline/curated/sources_overrides.yaml`.

## Data licenses

See [DATA_LICENSES.md](DATA_LICENSES.md).
