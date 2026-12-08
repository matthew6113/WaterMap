import '@fontsource-variable/fraunces';
import '@fontsource-variable/inter';
import 'maplibre-gl/dist/maplibre-gl.css';
import './styles.css';

import type { Map as MlMap } from 'maplibre-gl';
import { config, SOURCE_COLORS } from './config';
import { renderLegend } from './legend';
import { getBinary, getJson } from './lookup/dataClient';
import { getSystem, pickBest, stateOfPwsid, systemsAt, type Candidate } from './lookup/pointToSystem';
import { createMap } from './map/createMap';
import { FlowPulseLayer, hexToRgb } from './map/flow/flowPulseLayer';
import { OUTLET_CLASSES, parseRivers } from './map/flow/riversData';
import { addNationalLayers, setNationalEmphasis } from './map/layers/national';
import { SelectionLayers, type DrawnSource } from './map/layers/selection';
import { UtilityPanel } from './panel/utilityPanel';
import { SearchBox } from './search/searchBox';
import type { LngLat, SystemRecord, Trace } from './types/data';
import { boundsOf } from './util/geo';
import { fitPadding, overviewPadding } from './util/layout';
import { readUrl, writeUrl } from './util/urlState';

interface Selection {
  system: SystemRecord;
  home: LngLat;
  others: Candidate[];
  traces: Map<string, Trace>;
}

class App {
  private readonly map: MlMap;
  private readonly panel: UtilityPanel;
  private readonly search: SearchBox;
  private readonly legend = document.getElementById('legend')!;
  private rivers?: FlowPulseLayer;
  private selection?: SelectionLayers;
  private current?: Selection;
  private seq = 0;
  private riverLines = 0;

  /** Read-only summary of what's on screen, for end-to-end tests. */
  snapshot() {
    const c = this.current;
    const drawn = c ? drawnSources(c.system) : [];
    return {
      pwsid: c?.system.pwsid,
      solid: drawn.filter((d) => !d.dashed).length,
      dashed: drawn.filter((d) => d.dashed).length,
      traces: c ? [...c.traces.values()].map((t) => ({ id: t.id, river: t.river, miles: t.miles, headwater: t.headwater })) : [],
      riverLines: this.riverLines,
    };
  }

  constructor() {
    this.map = createMap(document.getElementById('map')!);
    this.panel = new UtilityPanel(document.getElementById('panel')!, {
      onClose: () => this.reset(),
      onPickSystem: (pwsid) => void this.selectSystem(pwsid, this.current?.home),
      onTrace: (id) => this.showTrace(id),
      onFocusSource: (pt) => this.map.flyTo({ center: pt, zoom: Math.max(this.map.getZoom(), 9) }),
    });
    this.search = new SearchBox(document.getElementById('search')!, ({ at, label }) => void this.selectAt(at, label));
    renderLegend(this.legend, 'overview');
    document.getElementById('intro-dismiss')?.addEventListener('click', () => this.dismissIntro());
    this.map.on('load', () => void this.onLoad());
    (window as unknown as { __upstream: unknown }).__upstream = this;
  }

  private async onLoad(): Promise<void> {
    const map = this.map;
    this.rivers = new FlowPulseLayer({
      id: 'rivers-flow',
      colors: OUTLET_CLASSES.map((c) => hexToRgb(c.color)),
      maxzoom: 8, // simplified for the national view; drifts off the real channel at city zoom
    });
    map.addLayer(this.rivers, 'label-water-line');
    getBinary('rivers.bin')
      .then((buf) => {
        const lines = parseRivers(buf);
        this.riverLines = lines.starts.length - 1;
        this.rivers!.setData(lines);
      })
      .catch((e) => console.warn('rivers unavailable', e));
    await addNationalLayers(map, (pwsid) => void this.selectSystem(pwsid)).catch((e) => console.warn(e));
    this.selection = new SelectionLayers(map, 'label-water-line');
    map.on('click', (e) => {
      if (map.queryRenderedFeatures(e.point, { layers: ['national-sources'].filter((l) => map.getLayer(l)) }).length) return;
      void this.selectAt([e.lngLat.lng, e.lngLat.lat], 'This spot');
    });
    document.body.classList.add('map-ready');

    const url = readUrl();
    if (url.pwsid) void this.selectSystem(url.pwsid, url.at);
    else if (url.at) void this.selectAt(url.at, url.q ?? 'This spot');
    else if (url.q) {
      this.search.setValue(url.q);
      void this.search.submit();
    }
  }

  private dismissIntro(): void {
    if (document.body.classList.contains('intro-dismissed')) return;
    document.body.classList.add('intro-dismissed');
    // On a phone the card was holding the country up; let it settle back to the middle.
    if (!this.current && window.innerWidth <= 760) this.map.fitBounds(config.usBounds, { padding: overviewPadding(), duration: 900 });
  }

  /** Find the utility serving a point and show it. */
  async selectAt(at: LngLat, label: string): Promise<void> {
    const seq = ++this.seq;
    this.dismissIntro();
    this.panel.loading(label);
    this.selection?.clear();
    this.selection?.setHome(at);
    try {
      const cands = await systemsAt(at);
      if (seq !== this.seq) return;
      const best = pickBest(cands);
      if (!best) {
        this.current = undefined;
        this.panel.noSystem(label);
        this.map.flyTo({ center: at, zoom: Math.max(this.map.getZoom(), 9) });
        writeUrl({ at });
        return;
      }
      this.selection?.setServiceArea(best.g);
      await this.show(await getSystem(best.s, best.p), at, cands, seq);
    } catch (e) {
      console.error(e);
      if (seq === this.seq) this.panel.error('We could not load data for this place. Please try again.');
    }
  }

  /** Show a utility by PWSID; the "home" defaults to its service-area hub. */
  async selectSystem(pwsid: string, home?: LngLat): Promise<void> {
    const seq = ++this.seq;
    this.dismissIntro();
    this.panel.loading(pwsid);
    try {
      const sys = await getSystem(stateOfPwsid(pwsid), pwsid);
      if (seq !== this.seq) return;
      const at: LngLat = home ?? sys.hub ?? sys.sources[0]?.point ?? [-98.5, 39.8];
      this.selection?.clear();
      this.selection?.setHome(at);
      const cands = await systemsAt(at).catch(() => []);
      const mine = cands.find((c) => c.p === pwsid);
      this.selection?.setServiceArea(mine?.g);
      await this.show(sys, at, cands, seq);
    } catch (e) {
      console.error(e);
      if (seq === this.seq) this.panel.error(`We could not load utility ${pwsid}.`);
    }
  }

  private async show(system: SystemRecord, home: LngLat, others: Candidate[], seq: number): Promise<void> {
    const traceIds = new Set<string>();
    system.sources.forEach((s) => s.trace && traceIds.add(s.trace));
    system.sellers.forEach((sel) => sel.sources.forEach((s) => s.trace && traceIds.add(s.trace)));
    const traces = new Map<string, Trace>();
    await Promise.all(
      [...traceIds].map((id) =>
        getJson<Trace>(`traces/${id}.json`).then((t) => traces.set(id, t)).catch(() => undefined),
      ),
    );
    if (seq !== this.seq) return;
    this.current = { system, home, others, traces };
    this.panel.render(system, home, others, traces);
    writeUrl({ pwsid: system.pwsid, at: home });
    document.title = `${system.name} · Upstream`;

    const drawn = drawnSources(system);
    this.selection?.showSources(home, drawn);
    this.rivers?.setOpacity(0.45);
    setNationalEmphasis(this.map, true);
    renderLegend(this.legend, 'selection');

    const pts = [home, ...drawn.map((d) => d.source.point)];
    const [sw, ne] = boundsOf(pts);
    this.map.fitBounds([sw, ne], { padding: fitPadding(), maxZoom: 10, duration: 1400 });

    // Draw the longest river trace automatically.
    const longest = [...traces.values()].sort((a, b) => b.miles - a.miles)[0];
    if (longest) setTimeout(() => this.seq === seq && this.showTrace(longest.id, false), 1500);
  }

  showTrace(id: string, fly = true): void {
    const t = this.current?.traces.get(id);
    if (!t || !this.selection) return;
    this.selection.clearTrace();
    this.selection.showTrace(t);
    if (fly) {
      const pts = [...t.path, this.current!.home];
      this.map.fitBounds(boundsOf(pts), { padding: fitPadding(), duration: 1400 });
    }
  }

  reset(): void {
    this.seq++;
    this.current = undefined;
    this.panel.hide();
    this.selection?.clear();
    this.rivers?.setOpacity(1);
    setNationalEmphasis(this.map, false);
    renderLegend(this.legend, 'overview');
    writeUrl({});
    document.title = 'Upstream · Where your tap water comes from';
    this.map.fitBounds(config.usBounds, { padding: overviewPadding(), duration: 1200 });
  }
}

/** Flatten a record into what gets drawn: own sources solid when confident, everything bought dashed. */
export function drawnSources(sys: SystemRecord): DrawnSource[] {
  const out: DrawnSource[] = [];
  for (const s of sys.sources) {
    if (s.relation === 'own') {
      out.push({ source: s, kind: s.kind, dashed: s.confidence === 'C' || s.confidence === 'D' });
    } else if (!sys.sellers.some((x) => x.pwsid === s.seller)) {
      out.push({ source: s, kind: 'purchased', dashed: true });
    }
  }
  for (const seller of sys.sellers) {
    for (const s of seller.sources) {
      if (s.relation === 'own') out.push({ source: s, kind: s.kind, dashed: true, via: seller.pwsid });
    }
  }
  return out;
}

void SOURCE_COLORS;
new App();

