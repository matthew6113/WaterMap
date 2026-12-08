import booleanPointInPolygon from '@turf/boolean-point-in-polygon';
import { config } from '../config';
import type { LookupShard, LngLat, SystemRecord } from '../types/data';
import { tileFor } from '../util/geo';
import { getJson, NotFoundError } from './dataClient';

export type Candidate = LookupShard['systems'][number];

/** All community water systems whose service area contains the point. */
export async function systemsAt(at: LngLat): Promise<Candidate[]> {
  const z = config.lookupZoom;
  const { x, y } = tileFor(at[0], at[1], z);
  let shard: LookupShard;
  try {
    shard = await getJson<LookupShard>(`lookup/${z}/${x}/${y}.json`);
  } catch (e) {
    if (e instanceof NotFoundError) return [];
    throw e;
  }
  const pt = { type: 'Point' as const, coordinates: at };
  return shard.systems.filter((s) => booleanPointInPolygon(pt, s.g));
}

/**
 * Choose the system most likely to serve a home at this point: utility-drawn
 * boundaries beat modeled ones, retail utilities beat wholesalers, and smaller
 * areas beat larger ones.
 */
export function pickBest(cands: Candidate[]): Candidate | undefined {
  return [...cands].sort((a, b) => a.w - b.w || a.m - b.m || a.a - b.a)[0];
}

export function getSystem(state: string, pwsid: string): Promise<SystemRecord> {
  return getJson<SystemRecord>(`systems/${state}/${pwsid}.json`);
}

export function stateOfPwsid(pwsid: string): string {
  return pwsid.slice(0, 2);
}
