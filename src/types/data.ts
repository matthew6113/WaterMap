/** Data contracts for files under the data base URL. Mirrors schemas/*.schema.json. */

export type LngLat = [number, number];

export type SourceKind = 'river' | 'reservoir' | 'groundwater' | 'spring' | 'purchased' | 'other';
export type Confidence = 'A' | 'B' | 'C' | 'D';

export interface Source {
  id: string;
  kind: SourceKind;
  /** Display name, e.g. "Mississippi River" or "High Plains aquifer". */
  name: string;
  relation: 'own' | 'purchased';
  /** For purchased water: the seller's PWSID. */
  seller?: string;
  /** Estimated location (rounded). Never an exact facility location. */
  point: LngLat;
  uncertaintyKm: number;
  confidence: Confidence;
  method: 'curated' | 'name-match' | 'nearby-water' | 'service-area' | 'seller' | 'fallback';
  /** One-sentence explanation of why we think this. */
  evidence: string;
  facilityCount: number;
  facilityNames?: string[];
  aquifer?: string;
  /** Trace id (NHDPlus COMID) when an upstream trace exists. */
  trace?: string;
  availability?: 'permanent' | 'seasonal' | 'emergency' | 'other';
}

export interface Seller {
  pwsid: string;
  name: string;
  state: string;
  /** 1 = sells directly to the utility, 2 = sells to that seller, ... */
  depth: number;
  buyer: string;
  hub?: LngLat;
  sources: Source[];
}

export type MixKey = 'river' | 'reservoir' | 'groundwater' | 'spring' | 'purchased';

export interface SystemRecord {
  pwsid: string;
  name: string;
  state: string;
  population: number;
  connections: number;
  primarySource: string;
  primarySourceLabel: string;
  ownerType?: string;
  wholesaler: boolean;
  boundary: 'system' | 'modeled' | 'none';
  hub: LngLat;
  bbox?: [number, number, number, number];
  cities?: string[];
  mix: Record<MixKey, number>;
  sources: Source[];
  sellers: Seller[];
  curated?: { note: string; citation: string; url?: string; asOf: string };
  quarter: string;
}

export interface Trace {
  id: string;
  river: string;
  headwater?: string;
  /** Miles from the headwaters down to the estimated source point. */
  miles: number;
  /** Simplified path from the headwaters (first) to the source point (last). */
  path: LngLat[];
  outlet?: string;
  basin?: {
    areaSqMi: number;
    states: string[];
    geometry?: GeoJSON.Polygon | GeoJSON.MultiPolygon;
  };
}

export interface LookupShard {
  z: number;
  x: number;
  y: number;
  systems: Array<{
    /** PWSID */ p: string;
    /** state */ s: string;
    /** name */ n: string;
    /** 1 if modeled boundary */ m: 0 | 1;
    /** 1 if wholesaler */ w: 0 | 1;
    /** area, km² */ a: number;
    /** geometry */ g: GeoJSON.Polygon | GeoJSON.MultiPolygon;
  }>;
}

export interface Manifest {
  version: string;
  built: string;
  quarter: string;
  lookupZoom: number;
  counts: Record<string, number>;
  sources: Array<{ name: string; url: string; retrieved?: string; license: string }>;
}

/** [name, state, lon, lat, population] */
export type PlaceRow = [string, string, number, number, number];
