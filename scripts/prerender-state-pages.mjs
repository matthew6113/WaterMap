// Prerender "Utilities by state" pages into dist/states/ from dist/data/states/*.json,
// reusing the built About page as the template (same head, fonts and styles).
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const dist = process.argv[2] ?? 'dist';
const dataDir = join(dist, 'data', 'states');
const outDir = join(dist, 'states');
const templatePath = join(dist, 'about.html');

const KIND = {
  river: ['River', '#4fd1e8'],
  reservoir: ['Lake or reservoir', '#3b82f6'],
  groundwater: ['Groundwater', '#e0a458'],
  spring: ['Spring', '#6ee7b7'],
  purchased: ['Bought from another utility', '#a78bfa'],
  other: ['Other', '#94a3b8'],
};
const MAX_ROWS = 400;

const esc = (s) =>
  String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const num = (n) => Math.round(n).toLocaleString('en-US');

if (!existsSync(templatePath)) {
  console.error(`prerender: ${templatePath} missing; run vite build first`);
  process.exit(1);
}
// Pages live one level down, so relative nav links need a "../".
const template = readFileSync(templatePath, 'utf8').replace(
  /href="(\.\/|states\/|sources\.html|about\.html)"/g,
  (_, h) => `href="../${h === './' ? '' : h}"`,
);

function page(title, description, main) {
  return template
    .replace(/<title>[^<]*<\/title>/, `<title>${esc(title)}</title>`)
    .replace(/<meta name="description" content="[^"]*"\s*\/?>/, `<meta name="description" content="${esc(description)}" />`)
    .replace(/<main>[\s\S]*<\/main>/, `<main>${main}</main>`);
}

function mixBar(byKind, total) {
  const keys = Object.keys(KIND).filter((k) => (byKind[k] ?? 0) > 0);
  if (!total || !keys.length) return '';
  const segs = keys.map((k) => `<span style="flex:${byKind[k]};background:${KIND[k][1]}"></span>`).join('');
  // A sliver under half a percent would read "0%" in the legend; the bar still shows it.
  const legend = keys
    .filter((k) => (100 * byKind[k]) / total >= 0.5)
    .map((k) => `<li><i style="background:${KIND[k][1]}"></i>${KIND[k][0]} <b>${Math.round((100 * byKind[k]) / total)}%</b></li>`)
    .join('');
  return `<div class="mix"><div class="mixbar">${segs}</div><ul class="mixlegend">${legend}</ul>
    <p class="small muted">Share of people served, by each utility's main source.</p></div>`;
}

mkdirSync(outDir, { recursive: true });
if (!existsSync(dataDir)) {
  console.warn(`prerender: no state data in ${dataDir}; writing an empty index`);
  writeFileSync(join(outDir, 'index.html'), page('Utilities by state · Upstream', 'Drinking-water utilities by state.',
    '<p class="eyebrow">Utilities by state</p><h1 class="display">Utilities by state</h1><p>State data is not available in this build.</p>'));
  process.exit(0);
}

const index = existsSync(join(dataDir, 'index.json')) ? JSON.parse(readFileSync(join(dataDir, 'index.json'), 'utf8')) : [];
let pages = 0;
for (const file of readdirSync(dataDir)) {
  if (!/^[A-Z0-9]{2}\.json$/.test(file)) continue;
  const st = JSON.parse(readFileSync(join(dataDir, file), 'utf8'));
  const rows = st.systems.slice(0, MAX_ROWS)
    .map((s) => {
      const k = KIND[s.k] ?? KIND.other;
      return `<tr><td><a href="../?pwsid=${esc(s.p)}">${esc(s.n)}</a>${s.c ? `<br><span class="small muted">${esc(s.c)}</span>` : ''}</td>
        <td class="num">${num(s.pop)}</td>
        <td><span class="swatch" style="background:${k[1]}"></span>${esc(s.s || k[0])}</td></tr>`;
    })
    .join('');
  const main = `
    <p class="eyebrow"><a href="./">Utilities by state</a></p>
    <h1 class="display">Drinking water in ${esc(st.name)}</h1>
    <p>${num(st.systems.length)} community water systems serve about ${num(st.population)} people in ${esc(st.name)}.
      Click a utility to see its sources on the map.</p>
    ${mixBar(st.byKind ?? {}, st.population)}
    <table>
      <thead><tr><th>Utility</th><th class="num">People served</th><th>Main source</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    ${st.systems.length > MAX_ROWS ? `<p class="small muted">Showing the ${MAX_ROWS} largest of ${num(st.systems.length)} systems.</p>` : ''}
    <footer>Main sources are estimates; see <a href="../about.html#method">how we estimate</a>.</footer>`;
  writeFileSync(join(outDir, `${st.state}.html`), page(`Drinking water in ${st.name} · Upstream`,
    `Where ${st.name}'s community water systems get their water.`, main));
  pages++;
}

const list = index
  .map((s) => `<li><a href="${esc(s.state)}.html">${esc(s.name)}</a> <span class="small muted">${num(s.systems)}</span></li>`)
  .join('');
writeFileSync(join(outDir, 'index.html'), page('Utilities by state · Upstream', 'Drinking-water utilities in every state, and where they get their water.', `
  <p class="eyebrow">Utilities by state</p>
  <h1 class="display">Utilities by state</h1>
  <p>Every community water system EPA lists, by state, with its estimated main source.</p>
  <ul class="states-grid">${list}</ul>`));
console.log(`prerender: ${pages} state pages`);
