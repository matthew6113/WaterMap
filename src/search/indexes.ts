import { getJson, NotFoundError } from '../lookup/dataClient';
import type { LngLat, PlaceRow } from '../types/data';

export async function lookupZip(zip: string): Promise<LngLat | undefined> {
  try {
    const shard = await getJson<Record<string, LngLat>>(`search/zip/${zip.slice(0, 3)}.json`);
    return shard[zip];
  } catch (e) {
    if (e instanceof NotFoundError) return undefined;
    throw e;
  }
}

function placeKey(q: string): string {
  const c = q.trim().toLowerCase().normalize('NFD').replace(/[^a-z]/g, '').charAt(0);
  return c || 'a';
}

export async function searchPlaces(q: string, limit = 6): Promise<PlaceRow[]> {
  const raw = q.trim();
  if (raw.length < 2) return [];
  // "Lubbock, TX" or "Lubbock TX"
  const m = raw.match(/^(.*?)[,\s]+([A-Za-z]{2})$/);
  const name = (m ? m[1] : raw).toLowerCase();
  const st = m ? m[2].toUpperCase() : undefined;
  let rows: PlaceRow[];
  try {
    rows = await getJson<PlaceRow[]>(`search/places/${placeKey(name)}.json`);
  } catch (e) {
    if (e instanceof NotFoundError) return [];
    throw e;
  }
  const starts: PlaceRow[] = [];
  const contains: PlaceRow[] = [];
  for (const r of rows) {
    if (st && r[1] !== st) continue;
    const n = r[0].toLowerCase();
    if (n.startsWith(name)) starts.push(r);
    else if (n.includes(` ${name}`)) contains.push(r);
    if (starts.length >= limit) break;
  }
  return [...starts, ...contains].slice(0, limit);
}

export type Query =
  | { kind: 'zip'; zip: string }
  | { kind: 'coords'; at: LngLat }
  | { kind: 'place'; text: string };

export function parseQuery(text: string): Query | undefined {
  const t = text.trim();
  if (!t) return undefined;
  const zip = t.match(/^(\d{5})(?:-\d{4})?$/);
  if (zip) return { kind: 'zip', zip: zip[1] };
  const ll = t.match(/^(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)$/);
  if (ll) {
    const lat = Number(ll[1]);
    const lon = Number(ll[2]);
    if (Math.abs(lat) <= 90 && Math.abs(lon) <= 180) return { kind: 'coords', at: [lon, lat] };
  }
  return { kind: 'place', text: t };
}
