import { CONFIDENCE_LABELS, SOURCE_COLORS, SOURCE_LABELS } from '../config';
import type { Candidate } from '../lookup/pointToSystem';
import type { LngLat, MixKey, Source, SystemRecord, Trace } from '../types/data';
import { escapeHtml, formatMiles, formatNumber, formatPeople, titleCase } from '../util/format';
import { milesBetween } from '../util/geo';

const MIX_ORDER: MixKey[] = ['river', 'reservoir', 'groundwater', 'spring', 'purchased', 'other'];

export interface PanelHandlers {
  onClose(): void;
  onPickSystem(pwsid: string): void;
  onTrace(traceId: string): void;
  onFocusSource(point: LngLat): void;
}

/** The right-hand (desktop) / bottom-sheet (mobile) panel. */
export class UtilityPanel {
  constructor(
    private readonly el: HTMLElement,
    handlers: PanelHandlers,
  ) {
    el.addEventListener('click', (e) => {
      const t = (e.target as HTMLElement).closest<HTMLElement>('[data-action]');
      if (!t) return;
      const { action, value } = t.dataset;
      if (action === 'close') handlers.onClose();
      else if (action === 'system' && value) handlers.onPickSystem(value);
      else if (action === 'trace' && value) handlers.onTrace(value);
      else if (action === 'focus' && value) handlers.onFocusSource(JSON.parse(value) as LngLat);
    });
  }

  hide(): void {
    this.el.hidden = true;
    document.body.classList.remove('has-panel');
  }

  private show(html: string): void {
    this.el.innerHTML = html;
    this.el.hidden = false;
    this.el.scrollTop = 0;
    document.body.classList.add('has-panel');
  }

  loading(label: string): void {
    this.show(`
      ${closeButton()}
      <p class="eyebrow">Looking up</p>
      <h2 class="display">${escapeHtml(label)}</h2>
      <div class="skeleton"></div><div class="skeleton short"></div>`);
  }

  noSystem(label: string): void {
    this.show(`
      ${closeButton()}
      <p class="eyebrow">${escapeHtml(label)}</p>
      <h2 class="display">No public water system mapped here</h2>
      <p class="lede">EPA's service-area map doesn't cover this spot. Homes here may get water from a
      <strong>private well</strong>, which draws on groundwater beneath the property, or from a small system that
      isn't mapped yet.</p>
      <p class="muted small">Try a nearby town or ZIP code, or zoom in and click inside a service area.</p>`);
  }

  error(message: string): void {
    this.show(`${closeButton()}<h2 class="display">Something went wrong</h2><p class="lede">${escapeHtml(message)}</p>`);
  }

  render(sys: SystemRecord, home: LngLat, others: Candidate[], traces: Map<string, Trace>): void {
    const name = titleCase(sys.name);
    const all = allSources(sys);
    const farthest = all.reduce((m, { source }) => Math.max(m, milesBetween(home, source.point)), 0);
    const headline = headlineFor(sys, all, traces, farthest);
    this.show(`
      ${closeButton()}
      <p class="eyebrow">Your water utility${sys.wholesaler ? ' · also a wholesaler' : ''}</p>
      <h2 class="display">${escapeHtml(name)}</h2>
      <p class="meta">
        <span>Serves ${sys.population > 0 ? formatPeople(sys.population) + ' people' : 'other utilities'}</span>
        ${sys.cities?.length ? `<span>${escapeHtml(sys.cities.slice(0, 3).map(titleCase).join(', '))}</span>` : ''}
        ${sys.sellsTo ? `<span>Sells to ${formatNumber(sys.sellsTo.count)} utilit${sys.sellsTo.count === 1 ? 'y' : 'ies'}${sys.sellsTo.population ? ` serving ${formatPeople(sys.sellsTo.population)}` : ''}</span>` : ''}
        <span class="mono">${sys.pwsid}</span>
      </p>
      <div class="headline">${headline}</div>
      ${mixBar(sys)}
      ${sourcesSection(sys, home, traces)}
      ${sellersSection(sys, home)}
      ${upstreamSection(all, traces)}
      ${others.length ? othersSection(others, sys.pwsid) : ''}
      ${sys.curated ? `<p class="small muted curated">Sources for this utility were checked by hand against ${escapeHtml(sys.curated.citation)}${sys.curated.url ? ` (<a href="${escapeHtml(sys.curated.url)}" target="_blank" rel="noopener">link</a>)` : ''}, ${escapeHtml(sys.curated.asOf)}. ${escapeHtml(sys.curated.note)}</p>` : ''}
      <p class="small muted foot">Estimated from EPA's Safe Drinking Water Information System (${escapeHtml(sys.quarter)}),
        EPA service-area boundaries and USGS river data. ${sys.boundary === 'modeled' ? 'This service area is modeled by EPA, not drawn by the utility. ' : ''}
        <a href="about.html#method">How we estimate</a></p>
    `);
  }
}

function closeButton(): string {
  return `<button class="close" data-action="close" aria-label="Close">×</button>`;
}

interface Flat {
  source: Source;
  via?: string;
}

function allSources(sys: SystemRecord): Flat[] {
  const out: Flat[] = sys.sources.filter((s) => s.relation === 'own').map((source) => ({ source }));
  for (const seller of sys.sellers) {
    for (const source of seller.sources.filter((s) => s.relation === 'own')) {
      out.push({ source, via: seller.name });
    }
  }
  // Purchased sources whose seller isn't resolved still count as a source.
  for (const s of sys.sources) {
    if (s.relation === 'purchased' && !sys.sellers.some((x) => x.pwsid === s.seller)) out.push({ source: s });
  }
  return out;
}

function headlineFor(sys: SystemRecord, all: Flat[], traces: Map<string, Trace>, farthest: number): string {
  const traced = all.map((f) => (f.source.trace ? traces.get(f.source.trace) : undefined)).filter(Boolean) as Trace[];
  const longest = traced.sort((a, b) => b.miles - a.miles)[0];
  if (longest && longest.miles > 20) {
    return `Some of your water began <strong>${formatMiles(longest.miles)}</strong> up the
      ${escapeHtml(longest.river)}${longest.headwater ? `, near ${escapeHtml(longest.headwater)}` : ''}.`;
  }
  const gw = all.filter((f) => f.source.kind === 'groundwater');
  if (gw.length && gw.length === all.length) {
    const aq = gw.find((f) => f.source.aquifer)?.source.aquifer;
    return `Your water is pumped from underground${aq ? `, from the <strong>${escapeHtml(aq)}</strong>` : ''}.`;
  }
  if (farthest >= 5) return `Your water's sources are up to <strong>~${formatMiles(farthest)}</strong> away.`;
  return `${escapeHtml(sys.primarySourceLabel)}.`;
}

function mixBar(sys: SystemRecord): string {
  const total = MIX_ORDER.reduce((n, k) => n + (sys.mix[k] ?? 0), 0);
  if (!total) return '';
  const segs = MIX_ORDER.filter((k) => sys.mix[k] > 0)
    .map((k) => `<span style="flex:${sys.mix[k]};background:${SOURCE_COLORS[k]}" title="${SOURCE_LABELS[k]}"></span>`)
    .join('');
  const legend = MIX_ORDER.filter((k) => sys.mix[k] > 0)
    .map((k) => `<li><i style="background:${SOURCE_COLORS[k]}"></i>${SOURCE_LABELS[k]} <b>${Math.round((100 * sys.mix[k]) / total)}%</b></li>`)
    .join('');
  return `
    <section class="mix">
      <h3>Your supply</h3>
      <div class="mixbar">${segs}</div>
      <ul class="mixlegend">${legend}</ul>
      <p class="small muted">Share of this utility's distinct sources (each river, lake, well field or seller counts once), not of the volume each supplies.
      EPA records its main source as <em>${escapeHtml(sys.primarySourceLabel.toLowerCase())}</em>.</p>
    </section>`;
}

function sourceCard(s: Source, home: LngLat, traces: Map<string, Trace>, via?: string): string {
  const conf = CONFIDENCE_LABELS[s.confidence];
  const mi = milesBetween(home, s.point);
  const t = s.trace ? traces.get(s.trace) : undefined;
  const count = s.facilityCount > 1 ? ` · ${s.facilityCount} ${s.kind === 'groundwater' ? 'wells' : 'listed sources'}` : '';
  return `
    <li class="source" style="--c:${SOURCE_COLORS[s.kind] ?? SOURCE_COLORS.other}">
      <button class="source-head" data-action="focus" data-value="${escapeHtml(JSON.stringify(s.point))}">
        <i class="dot ${s.confidence === 'C' || s.confidence === 'D' ? 'hollow' : ''}"></i>
        <span class="source-name">${escapeHtml(s.name)}</span>
        <span class="dist">~${formatMiles(mi)}</span>
      </button>
      <div class="source-meta">${escapeHtml(SOURCE_LABELS[s.kind] ?? s.kind)}${count}${via ? ` · via ${escapeHtml(titleCase(via))}` : ''}
        <span class="badge conf-${s.confidence}" title="${escapeHtml(conf.hint)}">${conf.label}</span>
        ${s.availability && s.availability !== 'permanent' ? `<span class="badge">${s.availability}</span>` : ''}
      </div>
      <p class="evidence">${escapeHtml(s.evidence)}</p>
      ${t ? `<button class="link" data-action="trace" data-value="${escapeHtml(t.id)}">Follow the ${escapeHtml(t.river)} upstream →</button>` : ''}
    </li>`;
}

function sourcesSection(sys: SystemRecord, home: LngLat, traces: Map<string, Trace>): string {
  const own = sys.sources.filter((s) => s.relation === 'own');
  if (!own.length) return '';
  return `
    <section>
      <h3>Its own sources</h3>
      <ul class="sources">${own.map((s) => sourceCard(s, home, traces)).join('')}</ul>
    </section>`;
}

function sellersSection(sys: SystemRecord, home: LngLat): string {
  if (!sys.sellers.length) {
    const unresolved = sys.sources.filter((s) => s.relation === 'purchased');
    if (!unresolved.length) return '';
    return `<section><h3>Bought from other utilities</h3><ul class="sources">${unresolved.map((s) => sourceCard(s, home, new Map())).join('')}</ul></section>`;
  }
  const direct = sys.sellers.filter((s) => s.depth === 1);
  const chain = sys.sellers
    .map((s) => `<li class="chain-step depth-${Math.min(s.depth, 3)}">
        <button class="link" data-action="system" data-value="${s.pwsid}">${escapeHtml(titleCase(s.name))}</button>
        <span class="muted small">${s.sources.filter((x) => x.relation === 'own').length ? s.sources.filter((x) => x.relation === 'own').map((x) => escapeHtml(x.name)).slice(0, 4).join(', ') : 'sources not listed'}</span>
      </li>`)
    .join('');
  return `
    <section>
      <h3>Bought from ${direct.length === 1 ? escapeHtml(titleCase(direct[0].name)) : `${direct.length} other utilities`}</h3>
      <p class="small muted">Dashed lines lead to water this utility buys. The seller's own sources are shown as theirs.</p>
      <ol class="chain">
        <li class="chain-step depth-0"><strong>${escapeHtml(titleCase(sys.name))}</strong></li>
        ${chain}
      </ol>
      <ul class="sources">${sys.sellers.flatMap((sel) => sel.sources.filter((x) => x.relation === 'own').map((x) => sourceCard(x, home, new Map(), sel.name))).slice(0, 12).join('')}</ul>
    </section>`;
}

function upstreamSection(all: Flat[], traces: Map<string, Trace>): string {
  const seen = new Set<string>();
  const cards = all
    .map((f) => (f.source.trace ? traces.get(f.source.trace) : undefined))
    .filter((t): t is Trace => !!t && !seen.has(t.id) && (seen.add(t.id), true))
    .sort((a, b) => b.miles - a.miles)
    .slice(0, 4)
    .map(
      (t) => `
      <li class="upstream-card">
        <div class="upstream-title">${escapeHtml(t.river)}</div>
        <div class="upstream-stat"><b>${formatMiles(t.miles)}</b> up to its headwaters${t.headwater ? ` near ${escapeHtml(t.headwater)}` : ''}</div>
        ${t.outlet ? `<div class="upstream-stat">Flows on to the <b>${escapeHtml(t.outlet.replace(/^a /, ''))}</b></div>` : ''}
        ${t.basin ? `<div class="upstream-stat">Drains <b>${formatPeople(t.basin.areaSqMi)} sq mi</b>${t.basin.states.length ? ` across ${t.basin.states.length} state${t.basin.states.length > 1 ? 's' : ''}` : ''}</div>` : ''}
        <button class="link" data-action="trace" data-value="${escapeHtml(t.id)}">Trace it on the map →</button>
      </li>`,
    );
  if (!cards.length) return '';
  return `<section><h3>Upstream</h3><ul class="upstream">${cards.join('')}</ul></section>`;
}

function othersSection(others: Candidate[], current: string): string {
  const rest = others.filter((o) => o.p !== current).slice(0, 4);
  if (!rest.length) return '';
  return `
    <section class="others">
      <h3>Also mapped at this spot</h3>
      <ul>${rest.map((o) => `<li><button class="link" data-action="system" data-value="${o.p}">${escapeHtml(titleCase(o.n))}</button>${o.w ? ' <span class="muted small">wholesaler</span>' : ''}${o.m ? ' <span class="muted small">modeled area</span>' : ''}</li>`).join('')}</ul>
    </section>`;
}
