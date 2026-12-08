// Put site data in public/data.
//   node scripts/fetch-data.mjs             download data.tar.gz from the data-latest release
//   node scripts/fetch-data.mjs --fixtures  copy the small test fixtures instead
//   node scripts/fetch-data.mjs --from <data.tar.gz | directory>
import { execFileSync } from 'node:child_process';
import { cpSync, existsSync, mkdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const REPO = process.env.UPSTREAM_REPO ?? 'matthew6113/WaterMap';
const TAG = process.env.UPSTREAM_DATA_TAG ?? 'data-latest';
const dest = join('public', 'data');
const args = process.argv.slice(2);

rmSync(dest, { recursive: true, force: true });
mkdirSync('public', { recursive: true });

if (args.includes('--fixtures')) {
  cpSync(join('tests', 'fixtures', 'data'), dest, { recursive: true });
  console.log(`copied fixtures to ${dest}`);
} else {
  let from = args[args.indexOf('--from') + 1];
  if (!args.includes('--from')) {
    const url = `https://github.com/${REPO}/releases/download/${TAG}/data.tar.gz`;
    console.log(`downloading ${url}`);
    const res = await fetch(url);
    if (!res.ok) throw new Error(`download failed: ${res.status} ${res.statusText}`);
    mkdirSync('.cache', { recursive: true });
    from = join('.cache', 'data.tar.gz');
    writeFileSync(from, Buffer.from(await res.arrayBuffer()));
  }
  if (!existsSync(from)) throw new Error(`${from} not found`);
  if (statSync(from).isDirectory()) cpSync(from, dest, { recursive: true });
  else execFileSync('tar', ['-xzf', from, '-C', 'public'], { stdio: 'inherit' });
  console.log(`data ready in ${dest}`);
}
