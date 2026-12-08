import maplibregl, { type StyleSpecification } from 'maplibre-gl';
import { Protocol } from 'pmtiles';
import { config } from '../config';
import style from './style/upstream-style.json';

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
    fitBoundsOptions: { padding: { top: 90, bottom: 40, left: 20, right: 20 } },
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
        '<a href="https://openfreemap.org" target="_blank">OpenFreeMap</a> © <a href="https://www.openmaptiles.org/" target="_blank">OpenMapTiles</a> Data from <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a> · Water data: US EPA, USGS',
    }),
    'bottom-right',
  );
  map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');
  return map;
}
