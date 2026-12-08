/**
 * Polylines with a per-vertex "distance to outlet" used by the pulse layer.
 *
 * Binary format of rivers.bin (little-endian), written by the pipeline:
 *   char[4]  magic "UPRV"
 *   uint32   version (1)
 *   uint32   nLines
 *   uint32   nVerts
 *   uint32   starts[nLines + 1]   vertex offset of each line
 *   float32  flow[nLines]         normalized discharge 0..1
 *   float32  cls[nLines]          outlet class index (see OUTLET_CLASSES)
 *   float32  verts[nVerts * 3]    lon, lat, km to outlet (decreasing downstream)
 */

export interface FlowLines {
  starts: Uint32Array;
  flow: Float32Array;
  cls: Float32Array;
  verts: Float32Array;
}

export const OUTLET_CLASSES = [
  { key: 'atlantic', label: 'Atlantic Ocean', color: '#5ec8f2' },
  { key: 'gulf', label: 'Gulf of Mexico', color: '#4d7cfe' },
  { key: 'pacific', label: 'Pacific Ocean', color: '#5fe0c1' },
  { key: 'greatlakes', label: 'Great Lakes', color: '#b4a2ff' },
  { key: 'hudson', label: 'Hudson Bay', color: '#dbe7ff' },
  { key: 'closed', label: 'Closed basin', color: '#d9b26f' },
] as const;

export function parseRivers(buf: ArrayBuffer): FlowLines {
  const head = new DataView(buf, 0, 16);
  const magic = String.fromCharCode(head.getUint8(0), head.getUint8(1), head.getUint8(2), head.getUint8(3));
  if (magic !== 'UPRV') throw new Error(`rivers.bin: bad magic ${magic}`);
  const version = head.getUint32(4, true);
  if (version !== 1) throw new Error(`rivers.bin: unsupported version ${version}`);
  const nLines = head.getUint32(8, true);
  const nVerts = head.getUint32(12, true);
  let off = 16;
  const starts = new Uint32Array(buf, off, nLines + 1);
  off += (nLines + 1) * 4;
  const flow = new Float32Array(buf, off, nLines);
  off += nLines * 4;
  const cls = new Float32Array(buf, off, nLines);
  off += nLines * 4;
  const verts = new Float32Array(buf, off, nVerts * 3);
  return { starts, flow, cls, verts };
}

/** Build FlowLines from in-memory lines, e.g. an upstream trace. */
export function linesFromPaths(
  paths: Array<{ coords: [number, number][]; kmToEnd: number[]; flow: number; cls: number }>,
): FlowLines {
  const nVerts = paths.reduce((n, p) => n + p.coords.length, 0);
  const starts = new Uint32Array(paths.length + 1);
  const flow = new Float32Array(paths.length);
  const cls = new Float32Array(paths.length);
  const verts = new Float32Array(nVerts * 3);
  let v = 0;
  paths.forEach((p, i) => {
    starts[i] = v;
    flow[i] = p.flow;
    cls[i] = p.cls;
    p.coords.forEach((c, j) => {
      verts[v * 3] = c[0];
      verts[v * 3 + 1] = c[1];
      verts[v * 3 + 2] = p.kmToEnd[j];
      v++;
    });
  });
  starts[paths.length] = v;
  return { starts, flow, cls, verts };
}
