import type { ExpressionSpecification, Map as MlMap, MapLayerMouseEvent } from 'maplibre-gl';
import maplibregl from 'maplibre-gl';
import { SOURCE_COLORS, SOURCE_LABELS, config } from '../../config';
import { dataUrl, getJson } from '../../lookup/dataClient';
import type { Manifest } from '../../types/data';
import { escapeHtml, formatPeople, titleCase } from '../../util/format';

// Quieter at national zoom so the rivers lead; full strength once you zoom in.
const DOT_OPACITY: ExpressionSpecification = ['interpolate', ['linear'], ['zoom'], 3, 0.5, 6, 0.8];

/** [lon, lat, kind, population, pwsid, utility name] */
type SourceRow = [number, number, string, number, string, string];

/**
 * Nation-wide context layers: faint service-area outlines (PMTiles) and one dot
 * per utility at its main estimated source, sized by population served.
 */
export async function addNationalLayers(map: MlMap, onPick: (pwsid: string) => void): Promise<void> {
  const manifest = await getJson<Manifest>('manifest.json').catch(() => undefined);
  if (manifest?.serviceAreaTiles !== false) addServiceAreas(map);
  await addSourcePoints(map, onPick);
}

function addServiceAreas(map: MlMap): void {
  map.addSource('service-areas', {
    type: 'vector',
    url: `pmtiles://${dataUrl('service_areas.pmtiles')}`,
    attribution: 'Service areas: US EPA ORD',
  });
  map.addLayer({
    id: 'service-areas-line', type: 'line', source: 'service-areas', 'source-layer': 'service_areas',
    minzoom: 6,
    paint: {
      'line-color': '#8aa4bf',
      'line-width': ['interpolate', ['linear'], ['zoom'], 6, 0.2, 12, 1],
      'line-opacity': ['interpolate', ['linear'], ['zoom'], 6, 0, 8, 0.25, 12, 0.4],
    },
  });
}

async function addSourcePoints(map: MlMap, onPick: (pwsid: string) => void): Promise<void> {
  let rows: SourceRow[] = [];
  try {
    rows = await getJson<SourceRow[]>('sources_points.json');
  } catch (e) {
    console.warn('sources layer unavailable', e);
    return;
  }
  map.addSource('national-sources', {
    type: 'geojson',
    data: {
      type: 'FeatureCollection',
      features: rows.map(([lon, lat, kind, pop, pwsid, name]) => ({
        type: 'Feature',
        properties: { kind, pop, pwsid, name, major: pop >= config.majorPopulation },
        geometry: { type: 'Point', coordinates: [lon, lat] },
      })),
    },
  });
  map.addLayer({
    id: 'national-sources', type: 'circle', source: 'national-sources',
    filter: ['any', ['get', 'major'], ['>=', ['zoom'], 7]],
    paint: {
      'circle-radius': [
        'interpolate', ['linear'], ['zoom'],
        3, ['interpolate', ['linear'], ['ln', ['max', 1, ['get', 'pop']]], 9, 1, 16, 5],
        9, ['interpolate', ['linear'], ['ln', ['max', 1, ['get', 'pop']]], 4, 2, 16, 12],
      ],
      'circle-color': [
        'match', ['get', 'kind'],
        'river', SOURCE_COLORS.river,
        'reservoir', SOURCE_COLORS.reservoir,
        'groundwater', SOURCE_COLORS.groundwater,
        'spring', SOURCE_COLORS.spring,
        'purchased', SOURCE_COLORS.purchased,
        SOURCE_COLORS.other,
      ],
      'circle-opacity': DOT_OPACITY,
      'circle-stroke-color': '#0a1420',
      'circle-stroke-width': 0.6,
    },
  });

  const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, className: 'hover-pop', offset: 8 });
  map.on('mousemove', 'national-sources', (e: MapLayerMouseEvent) => {
    const f = e.features?.[0];
    if (!f) return;
    map.getCanvas().style.cursor = 'pointer';
    const p = f.properties as { name: string; pop: number; kind: string };
    popup
      .setLngLat(e.lngLat)
      .setHTML(
        `<strong>${escapeHtml(titleCase(p.name))}</strong><br>${formatPeople(p.pop)} people · ` +
          `${escapeHtml(SOURCE_LABELS[p.kind] ?? p.kind)}`,
      )
      .addTo(map);
  });
  map.on('mouseleave', 'national-sources', () => {
    map.getCanvas().style.cursor = '';
    popup.remove();
  });
  map.on('click', 'national-sources', (e: MapLayerMouseEvent) => {
    const f = e.features?.[0];
    if (!f) return;
    popup.remove();
    onPick((f.properties as { pwsid: string }).pwsid);
  });
}

export function setNationalEmphasis(map: MlMap, focused: boolean): void {
  if (map.getLayer('national-sources')) {
    map.setPaintProperty('national-sources', 'circle-opacity', focused ? 0.12 : DOT_OPACITY);
    map.setPaintProperty('national-sources', 'circle-stroke-opacity', focused ? 0.2 : 1);
  }
}
