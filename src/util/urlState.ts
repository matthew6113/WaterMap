import type { LngLat } from '../types/data';

export interface UrlState {
  pwsid?: string;
  at?: LngLat;
  q?: string;
}

export function readUrl(): UrlState {
  const p = new URLSearchParams(location.search);
  const out: UrlState = {};
  const pwsid = p.get('pwsid');
  if (pwsid && /^[A-Z0-9]{9}$/.test(pwsid)) out.pwsid = pwsid;
  const lat = Number(p.get('lat'));
  const lon = Number(p.get('lon'));
  if (p.has('lat') && p.has('lon') && Number.isFinite(lat) && Number.isFinite(lon)) out.at = [lon, lat];
  const q = p.get('q');
  if (q) out.q = q.slice(0, 80);
  return out;
}

export function writeUrl(state: UrlState): void {
  const p = new URLSearchParams();
  if (state.pwsid) p.set('pwsid', state.pwsid);
  if (state.at) {
    p.set('lat', state.at[1].toFixed(4));
    p.set('lon', state.at[0].toFixed(4));
  }
  if (state.q) p.set('q', state.q);
  const qs = p.toString();
  history.replaceState(null, '', qs ? `?${qs}` : location.pathname);
}
