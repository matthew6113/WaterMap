import type { GeoJSONSource, Map as MlMap } from 'maplibre-gl';
import { SOURCE_COLORS } from '../../config';
import type { LngLat, Source, Trace } from '../../types/data';
import { circle, greatCircle, milesBetween } from '../../util/geo';
import { formatMiles } from '../../util/format';
import { FlowPulseLayer, hexToRgb } from '../flow/flowPulseLayer';
import { linesFromPaths } from '../flow/riversData';

type FC = GeoJSON.FeatureCollection;
const empty = (): FC => ({ type: 'FeatureCollection', features: [] });

const colorExpr = [
  'match', ['get', 'kind'],
  'river', SOURCE_COLORS.river,
  'reservoir', SOURCE_COLORS.reservoir,
  'groundwater', SOURCE_COLORS.groundwater,
  'spring', SOURCE_COLORS.spring,
  'purchased', SOURCE_COLORS.purchased,
  SOURCE_COLORS.other,
] as unknown as string;

export interface DrawnSource {
  source: Source;
  /** Color/kind used for the line (purchased sources keep their seller's water kind). */
  kind: string;
  dashed: boolean;
  via?: string;
}

/** Everything drawn for the selected utility: home, links, sources, halos, trace, basin. */
export class SelectionLayers {
  private readonly traceFlow: FlowPulseLayer;
  private anim = 0;

  constructor(private readonly map: MlMap, beforeId?: string) {
    const add = (id: string) => map.addSource(id, { type: 'geojson', data: empty() });
    ['sel-basin', 'sel-area', 'sel-halos', 'sel-links', 'sel-link-labels', 'sel-trace', 'sel-points', 'sel-home'].forEach(add);

    map.addLayer({
      id: 'sel-basin-fill', type: 'fill', source: 'sel-basin',
      paint: { 'fill-color': '#4fd1e8', 'fill-opacity': 0.06 },
    }, beforeId);
    map.addLayer({
      id: 'sel-basin-line', type: 'line', source: 'sel-basin',
      paint: { 'line-color': '#4fd1e8', 'line-opacity': 0.35, 'line-width': 1, 'line-dasharray': [2, 2] },
    }, beforeId);
    map.addLayer({
      id: 'sel-area-fill', type: 'fill', source: 'sel-area',
      paint: { 'fill-color': '#e8f1ff', 'fill-opacity': 0.07 },
    }, beforeId);
    map.addLayer({
      id: 'sel-area-line', type: 'line', source: 'sel-area',
      paint: { 'line-color': '#e8f1ff', 'line-opacity': 0.55, 'line-width': 1.2 },
    }, beforeId);
    map.addLayer({
      id: 'sel-halos', type: 'fill', source: 'sel-halos',
      paint: { 'fill-color': colorExpr, 'fill-opacity': 0.12, 'fill-outline-color': colorExpr },
    });
    map.addLayer({
      id: 'sel-trace-glow', type: 'line', source: 'sel-trace',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': SOURCE_COLORS.river, 'line-width': 6, 'line-blur': 5, 'line-opacity': 0.22 },
    });
    map.addLayer({
      id: 'sel-trace-line', type: 'line', source: 'sel-trace',
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': SOURCE_COLORS.river, 'line-width': 1.6, 'line-opacity': 0.9 },
    });
    this.traceFlow = new FlowPulseLayer({
      id: 'sel-trace-flow', colors: [hexToRgb('#8fe9f8')], width: 1.2, density: 0.35, period: 2.2,
    });
    map.addLayer(this.traceFlow);
    map.addLayer({
      id: 'sel-links-solid', type: 'line', source: 'sel-links',
      filter: ['!', ['get', 'dashed']],
      layout: { 'line-cap': 'round' },
      paint: { 'line-color': colorExpr, 'line-width': 2.2, 'line-opacity': 0.95 },
    });
    map.addLayer({
      id: 'sel-links-dashed', type: 'line', source: 'sel-links',
      filter: ['get', 'dashed'],
      paint: { 'line-color': colorExpr, 'line-width': 2, 'line-opacity': 0.9, 'line-dasharray': [2, 2] },
    });
    map.addLayer({
      // Labels sit on points at each line's middle: line-center placement repeats per tile.
      id: 'sel-links-label', type: 'symbol', source: 'sel-link-labels',
      layout: {
        'text-field': ['get', 'label'], 'text-font': ['Noto Sans Regular'],
        'text-size': 11, 'text-offset': [0, -0.9], 'text-allow-overlap': false,
      },
      paint: { 'text-color': '#dce7f3', 'text-halo-color': '#0a1420', 'text-halo-width': 1.6 },
    });
    map.addLayer({
      id: 'sel-points', type: 'circle', source: 'sel-points',
      paint: {
        'circle-radius': 6,
        'circle-color': ['case', ['get', 'hollow'], '#0a1420', colorExpr],
        'circle-stroke-color': colorExpr,
        'circle-stroke-width': 2,
      },
    });
    map.addLayer({
      id: 'sel-points-label', type: 'symbol', source: 'sel-points',
      layout: {
        'text-field': ['get', 'name'], 'text-font': ['Noto Sans Italic'], 'text-size': 12,
        'text-offset': [0, 1.2], 'text-anchor': 'top', 'text-max-width': 10, 'text-optional': true,
      },
      paint: { 'text-color': colorExpr, 'text-halo-color': '#0a1420', 'text-halo-width': 1.6 },
    });
    map.addLayer({
      id: 'sel-home-ring', type: 'circle', source: 'sel-home',
      paint: { 'circle-radius': 14, 'circle-color': '#ffffff', 'circle-opacity': 0.08, 'circle-stroke-color': '#ffffff', 'circle-stroke-opacity': 0.35, 'circle-stroke-width': 1 },
    });
    map.addLayer({
      id: 'sel-home', type: 'circle', source: 'sel-home',
      paint: { 'circle-radius': 5, 'circle-color': '#ffffff', 'circle-stroke-color': '#0a1420', 'circle-stroke-width': 2 },
    });
  }

  private set(id: string, data: FC): void {
    (this.map.getSource(id) as GeoJSONSource).setData(data);
  }

  clear(): void {
    cancelAnimationFrame(this.anim);
    ['sel-basin', 'sel-area', 'sel-halos', 'sel-links', 'sel-link-labels', 'sel-trace', 'sel-points', 'sel-home'].forEach((id) =>
      this.set(id, empty()),
    );
    this.traceFlow.setData(linesFromPaths([]));
  }

  setHome(at: LngLat): void {
    this.set('sel-home', { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: at } }] });
  }

  setServiceArea(geom?: GeoJSON.Polygon | GeoJSON.MultiPolygon): void {
    this.set('sel-area', geom ? { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: geom }] } : empty());
  }

  /** Draw links from home to each source, growing outward. */
  showSources(home: LngLat, drawn: DrawnSource[]): void {
    cancelAnimationFrame(this.anim);
    const arcs = drawn.map((d) => greatCircle(home, d.source.point, 64));
    const points: FC = {
      type: 'FeatureCollection',
      features: drawn.map((d) => ({
        type: 'Feature',
        properties: { kind: d.kind, name: d.source.name, hollow: d.source.confidence === 'C' || d.source.confidence === 'D' },
        geometry: { type: 'Point', coordinates: d.source.point },
      })),
    };
    const halos: FC = {
      type: 'FeatureCollection',
      features: drawn
        .filter((d) => d.source.uncertaintyKm >= 2)
        .map((d) => ({
          type: 'Feature',
          properties: { kind: d.kind },
          geometry: { type: 'Polygon', coordinates: [circle(d.source.point, d.source.uncertaintyKm)] },
        })),
    };
    // Label only the farthest few links to keep the map readable.
    const miles = drawn.map((d) => milesBetween(home, d.source.point));
    const labeled = new Set(
      miles.map((m, i) => [m, i] as const).filter(([m]) => m >= 1).sort((a, b) => b[0] - a[0]).slice(0, 4).map(([, i]) => i),
    );
    const duration = 900;
    const t0 = performance.now();
    const frame = () => {
      const f = Math.min(1, (performance.now() - t0) / duration);
      const ease = 1 - Math.pow(1 - f, 3);
      this.set('sel-links', {
        type: 'FeatureCollection',
        features: drawn.map((d, i) => {
          const arc = arcs[i];
          const n = Math.max(2, Math.ceil(arc.length * ease));
          return {
            type: 'Feature',
            properties: {
              kind: d.kind, dashed: d.dashed,
            },
            geometry: { type: 'LineString', coordinates: arc.slice(0, n) },
          };
        }),
      });
      if (f < 1) this.anim = requestAnimationFrame(frame);
      else {
        this.set('sel-points', points);
        this.set('sel-halos', halos);
        this.set('sel-link-labels', {
          type: 'FeatureCollection',
          features: [...labeled].map((i) => ({
            type: 'Feature',
            properties: { label: `~${formatMiles(miles[i])}` },
            geometry: { type: 'Point', coordinates: arcs[i][Math.floor(arcs[i].length / 2)] },
          })),
        });
      }
    };
    this.anim = requestAnimationFrame(frame);
  }

  /** Draw the upstream path from headwaters down to the source, then let it pulse. */
  showTrace(trace: Trace): void {
    const path = trace.path;
    if (path.length < 2) return;
    const km: number[] = new Array(path.length).fill(0);
    for (let i = path.length - 2; i >= 0; i--) km[i] = km[i + 1] + milesBetween(path[i], path[i + 1]) * 1.609;
    const duration = 1600;
    const t0 = performance.now();
    const frame = () => {
      const f = Math.min(1, (performance.now() - t0) / duration);
      const ease = f < 0.5 ? 2 * f * f : 1 - Math.pow(-2 * f + 2, 2) / 2;
      const n = Math.max(2, Math.ceil(path.length * ease));
      this.set('sel-trace', {
        type: 'FeatureCollection',
        features: [{ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: path.slice(0, n) } }],
      });
      if (f < 1) requestAnimationFrame(frame);
      else this.traceFlow.setData(linesFromPaths([{ coords: path, kmToEnd: km, flow: 0.8, cls: 0 }]));
    };
    requestAnimationFrame(frame);
    if (trace.basin?.geometry) {
      this.set('sel-basin', { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: trace.basin.geometry }] });
    }
  }

  clearTrace(): void {
    this.set('sel-trace', empty());
    this.set('sel-basin', empty());
    this.traceFlow.setData(linesFromPaths([]));
  }
}
