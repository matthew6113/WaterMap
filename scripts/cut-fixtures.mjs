// Cut a small fixture data set for end-to-end tests from a full data build.
//   node scripts/cut-fixtures.mjs <full data dir> [out dir = tests/fixtures/data]
import booleanPointInPolygon from '@turf/boolean-point-in-polygon';
import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

const src = process.argv[2];
const out = process.argv[3] ?? join('tests', 'fixtures', 'data');
if (!src || !existsSync(join(src, 'manifest.json'))) {
  console.error('usage: node scripts/cut-fixtures.mjs <data dir with manifest.json> [out dir]');
  process.exit(1);
}
const GOLDEN_ZIPS = ['70112', '90012', '79401', '10001'];

const read = (p) => JSON.parse(readFileSync(join(src, p), 'utf8'));
const write = (p, obj) => {
  mkdirSync(dirname(join(out, p)), { recursive: true });
  writeFileSync(join(out, p), JSON.stringify(obj));
};
const copy = (p) => {
  mkdirSync(dirname(join(out, p)), { recursive: true });
  copyFileSync(join(src, p), join(out, p));
};

rmSync(out, { recursive: true, force: true });
const manifest = read('manifest.json');
const z = manifest.lookupZoom;
const tileFor = (lon, lat) => {
  const n = 2 ** z;
  const r = (lat * Math.PI) / 180;
  return {
    x: Math.floor(((lon + 180) / 360) * n),
    y: Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n),
  };
};

const systems = new Set();
const zipShards = {};
for (const zip of GOLDEN_ZIPS) {
  const pre = zip.slice(0, 3);
  const at = read(`search/zip/${pre}.json`)[zip];
  if (!at) throw new Error(`zip ${zip} missing`);
  (zipShards[pre] ??= {})[zip] = at;
  const { x, y } = tileFor(at[0], at[1]);
  const shardPath = `lookup/${z}/${x}/${y}.json`;
  const shard = read(shardPath);
  const hits = shard.systems.filter((s) => booleanPointInPolygon({ type: 'Point', coordinates: at }, s.g));
  hits.forEach((s) => systems.add(s.p));
  const prev = existsSync(join(out, shardPath)) ? JSON.parse(readFileSync(join(out, shardPath), 'utf8')).systems : [];
  const keep = [...prev, ...hits.filter((h) => !prev.some((p) => p.p === h.p))];
  write(shardPath, { ...shard, systems: keep });
  console.log(`${zip}: ${hits.map((h) => h.p).join(', ') || 'no system'}`);
}
for (const [pre, d] of Object.entries(zipShards)) write(`search/zip/${pre}.json`, d);

// Systems, their sellers, and every trace they reference.
const traces = new Set();
const queue = [...systems];
const done = new Set();
while (queue.length) {
  const p = queue.shift();
  if (done.has(p)) continue;
  done.add(p);
  const path = `systems/${p.slice(0, 2)}/${p}.json`;
  if (!existsSync(join(src, path))) continue;
  const rec = read(path);
  copy(path);
  for (const s of [...rec.sources, ...rec.sellers.flatMap((x) => x.sources)]) if (s.trace) traces.add(s.trace);
  rec.sellers.forEach((s) => queue.push(s.pwsid));
}
for (const t of traces) if (existsSync(join(src, `traces/${t}.json`))) copy(`traces/${t}.json`);

for (const letter of ['l', 'n']) {
  const rows = read(`search/places/${letter}.json`).slice(0, 60);
  write(`search/places/${letter}.json`, rows);
}
write('sources_points.json', read('sources_points.json').slice(0, 4000));
for (const f of ['rivers.bin', 'states/index.json', 'states/LA.json']) if (existsSync(join(src, f))) copy(f);
write('manifest.json', { ...manifest, fixture: true });

const size = (dir) => {
  let n = 0;
  const walk = (d) => {
    for (const e of readdirSync(d, { withFileTypes: true })) {
      const p = join(d, e.name);
      if (e.isDirectory()) walk(p);
      else n += statSync(p).size;
    }
  };
  walk(dir);
  return n;
};
console.log(`fixtures: ${done.size} systems, ${traces.size} traces, ${(size(out) / 1e6).toFixed(1)} MB in ${out}`);
