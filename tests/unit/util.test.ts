import { describe, expect, it } from 'vitest';
import { parseRivers } from '../../src/map/flow/riversData';
import { pickBest, type Candidate } from '../../src/lookup/pointToSystem';
import { parseQuery } from '../../src/search/indexes';
import { escapeHtml, formatMiles, titleCase } from '../../src/util/format';
import { milesBetween, tileFor } from '../../src/util/geo';

describe('geo', () => {
  it('measures miles between cities', () => {
    // New Orleans to Lake Itasca is roughly 1,200 miles in a straight line.
    const mi = milesBetween([-90.07, 29.95], [-95.2, 47.24]);
    expect(mi).toBeGreaterThan(1150);
    expect(mi).toBeLessThan(1260);
  });

  it('matches the pipeline tile scheme', () => {
    expect(tileFor(-90.07, 29.95, 9)).toEqual({ x: 127, y: 211 });
    expect(tileFor(0, 0, 1)).toEqual({ x: 1, y: 1 });
  });
});

describe('format', () => {
  it('title-cases utility names', () => {
    expect(titleCase('LUBBOCK PUBLIC WATER SYSTEM')).toBe('Lubbock Public Water System');
  });
  it('escapes html', () => {
    expect(escapeHtml('<a href="x">&</a>')).not.toContain('<');
  });
  it('formats miles', () => {
    expect(formatMiles(2318.4)).toContain('2,318');
  });
});

describe('parseQuery', () => {
  it('reads zips, coordinates and places', () => {
    expect(parseQuery('70112')).toEqual({ kind: 'zip', zip: '70112' });
    expect(parseQuery('79401-1234')).toEqual({ kind: 'zip', zip: '79401' });
    expect(parseQuery('29.95, -90.07')).toEqual({ kind: 'coords', at: [-90.07, 29.95] });
    expect(parseQuery('Lubbock, TX')).toEqual({ kind: 'place', text: 'Lubbock, TX' });
    expect(parseQuery('   ')).toBeUndefined();
  });
});

describe('pickBest', () => {
  const poly = { type: 'Polygon' as const, coordinates: [] };
  const c = (p: string, m: 0 | 1, w: 0 | 1, a: number): Candidate => ({ p, s: 'TX', n: p, m, w, a, g: poly });
  it('prefers retail, drawn, smaller service areas', () => {
    expect(pickBest([c('big', 0, 0, 500), c('small', 0, 0, 5)])?.p).toBe('small');
    expect(pickBest([c('modeled', 1, 0, 5), c('drawn', 0, 0, 500)])?.p).toBe('drawn');
    expect(pickBest([c('wholesale', 0, 1, 5), c('retail', 1, 0, 500)])?.p).toBe('retail');
    expect(pickBest([])).toBeUndefined();
  });
});

describe('parseRivers', () => {
  it('reads the pipeline binary format', () => {
    const nLines = 1;
    const nVerts = 2;
    const buf = new ArrayBuffer(16 + (nLines + 1) * 4 + nLines * 8 + nVerts * 12);
    const dv = new DataView(buf);
    'UPRV'.split('').forEach((ch, i) => dv.setUint8(i, ch.charCodeAt(0)));
    dv.setUint32(4, 1, true);
    dv.setUint32(8, nLines, true);
    dv.setUint32(12, nVerts, true);
    dv.setUint32(16, 0, true);
    dv.setUint32(20, 2, true);
    dv.setFloat32(24, 0.5, true);
    dv.setFloat32(28, 1, true);
    [-90, 40, 22, -90, 39, 11].forEach((v, i) => dv.setFloat32(32 + i * 4, v, true));
    const r = parseRivers(buf);
    expect(Array.from(r.starts)).toEqual([0, 2]);
    expect(r.flow[0]).toBeCloseTo(0.5);
    expect(r.cls[0]).toBe(1);
    expect(r.verts[2]).toBeCloseTo(22);
  });
  it('rejects other files', () => {
    expect(() => parseRivers(new ArrayBuffer(16))).toThrow(/magic/);
  });
});
