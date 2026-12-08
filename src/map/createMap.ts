import maplibregl, { type StyleSpecification } from 'maplibre-gl';
import { Protocol } from 'pmtiles';
import { config } from '../config';
import style from './style/upstream-style.json';
import { overviewPadding } from '../util/layout';

let protocolAdded = false;

export function createMap(container: HTMLElement): maplibregl.Map {
  if (!protocolAdded) {
    maplibregl.addProtocol('pmtiles', new Protocol().tile);
    protocolAdded = true;
  }
  const map = new maplibregl.Map({
    container,
    style: style as StyleSpecification,
    bounds: config.usBounds,
    fitBoundsOptions: { padding: overviewPadding() },
    minZoom: 2,
    maxZoom: 15,
    attributionControl: false,
    renderWorldCopies: false,
    dragRotate: false,
    pitchWithRotate: false,
    canvasContextAttributes: { antialias: true, preserveDrawingBuffer: import.meta.env.MODE === 'test' },
  });
  map.touchZoomRotate.disableRotation();
  map.addControl(
    new maplibregl.AttributionControl({
      compact: true,
      customAttribution:
        // The basemap's TileJSON adds the OpenFreeMap / OpenMapTiles / OpenStreetMap credit itself.
        'Water data: US EPA, USGS',
    }),
    'bottom-right',
  );
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');
  // On phones the credits start folded behind their (i) button instead of covering the map.
  map.once('load', () => {
    if (window.innerWidth <= 760) document.querySelector('.maplibregl-ctrl-attrib')?.classList.remove('maplibregl-compact-show');
  });
  return map;
}
