import maplibregl, { type CustomLayerInterface, type CustomRenderMethodInput, type Map as MlMap } from 'maplibre-gl';
import type { FlowLines } from './riversData';
import { FRAGMENT_SHADER, VERTEX_SHADER } from './shaders';

const FLOATS_PER_VERTEX = 10;

export interface FlowPulseOptions {
  id: string;
  /** RGB colors (0..1) indexed by line class. Up to 6. */
  colors: [number, number, number][];
  /** Base half-width in CSS pixels at zoom 4. */
  width?: number;
  /** Pulse spacing in screen-ish units; larger = fewer pulses. */
  density?: number;
  /** Seconds for a pulse to travel one spacing. */
  period?: number;
  maxzoom?: number;
}

/**
 * Draws polylines as soft glowing strokes with comet-like pulses that travel
 * downstream (toward decreasing "km to outlet"). One draw call per layer.
 */
export class FlowPulseLayer implements CustomLayerInterface {
  readonly id: string;
  readonly type = 'custom' as const;
  readonly renderingMode = '2d' as const;

  private map?: MlMap;
  private gl?: WebGLRenderingContext | WebGL2RenderingContext;
  private program?: WebGLProgram;
  private buffer?: WebGLBuffer;
  private vertexCount = 0;
  private pending?: FlowLines;
  private opacity = 1;
  private targetOpacity = 1;
  private start = performance.now();
  private paused = false;
  private readonly reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
  private uniforms: Record<string, WebGLUniformLocation | null> = {};
  private attribs: Record<string, number> = {};

  constructor(private readonly opts: FlowPulseOptions) {
    this.id = opts.id;
    document.addEventListener('visibilitychange', () => {
      this.paused = document.hidden;
      if (!this.paused) this.map?.triggerRepaint();
    });
  }

  setData(lines: FlowLines): void {
    this.pending = lines;
    this.map?.triggerRepaint();
  }

  /** Fade the layer toward an opacity (0..1). */
  setOpacity(value: number): void {
    this.targetOpacity = value;
    this.map?.triggerRepaint();
  }

  onAdd(map: MlMap, gl: WebGLRenderingContext | WebGL2RenderingContext): void {
    this.map = map;
    this.gl = gl;
    const vs = compile(gl, gl.VERTEX_SHADER, VERTEX_SHADER);
    const fs = compile(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER);
    const program = gl.createProgram()!;
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      throw new Error(`flow layer link failed: ${gl.getProgramInfoLog(program)}`);
    }
    this.program = program;
    for (const name of ['u_matrix', 'u_viewport', 'u_width', 'u_time', 'u_spacing', 'u_opacity', 'u_pulse', 'u_colors']) {
      this.uniforms[name] = gl.getUniformLocation(program, name);
    }
    for (const name of ['a_pa', 'a_pb', 'a_corner', 'a_km', 'a_meta']) {
      this.attribs[name] = gl.getAttribLocation(program, name);
    }
    this.buffer = gl.createBuffer()!;
  }

  onRemove(_map: MlMap, gl: WebGLRenderingContext | WebGL2RenderingContext): void {
    if (this.buffer) gl.deleteBuffer(this.buffer);
    if (this.program) gl.deleteProgram(this.program);
  }

  private upload(lines: FlowLines): void {
    const gl = this.gl!;
    const { starts, flow, cls, verts } = lines;
    let segs = 0;
    for (let i = 0; i < starts.length - 1; i++) segs += Math.max(0, starts[i + 1] - starts[i] - 1);
    const data = new Float32Array(segs * 6 * FLOATS_PER_VERTEX);
    const corners: [number, number][] = [[0, -1], [1, -1], [0, 1], [0, 1], [1, -1], [1, 1]];
    let o = 0;
    for (let i = 0; i < starts.length - 1; i++) {
      const q = flow[i];
      const c = cls[i];
      let prev = maplibregl.MercatorCoordinate.fromLngLat([verts[starts[i] * 3], verts[starts[i] * 3 + 1]]);
      for (let v = starts[i] + 1; v < starts[i + 1]; v++) {
        const cur = maplibregl.MercatorCoordinate.fromLngLat([verts[v * 3], verts[v * 3 + 1]]);
        const kmA = verts[(v - 1) * 3 + 2];
        const kmB = verts[v * 3 + 2];
        for (const [t, side] of corners) {
          data[o++] = prev.x;
          data[o++] = prev.y;
          data[o++] = cur.x;
          data[o++] = cur.y;
          data[o++] = t;
          data[o++] = side;
          data[o++] = kmA;
          data[o++] = kmB;
          data[o++] = q;
          data[o++] = c;
        }
        prev = cur;
      }
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer!);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    this.vertexCount = segs * 6;
  }

  private maxEquation(gl: WebGLRenderingContext | WebGL2RenderingContext): number | undefined {
    if (typeof WebGL2RenderingContext !== 'undefined' && gl instanceof WebGL2RenderingContext) return gl.MAX;
    return gl.getExtension('EXT_blend_minmax')?.MAX_EXT;
  }

  render(gl: WebGLRenderingContext | WebGL2RenderingContext, options: CustomRenderMethodInput): void {
    if (this.pending) {
      this.upload(this.pending);
      this.pending = undefined;
    }
    const map = this.map!;
    const zoom = map.getZoom();
    if (!this.vertexCount || !this.program) return;
    if (this.opts.maxzoom !== undefined && zoom > this.opts.maxzoom + 1) return;
    const zoomFade = this.opts.maxzoom === undefined ? 1 : Math.min(1, Math.max(0, this.opts.maxzoom + 1 - zoom));

    // Ease opacity toward its target.
    this.opacity += (this.targetOpacity - this.opacity) * 0.12;
    const settling = Math.abs(this.targetOpacity - this.opacity) > 0.005;
    if (!settling) this.opacity = this.targetOpacity;
    if (this.opacity <= 0.001) return;

    const dpr = window.devicePixelRatio || 1;
    const time = (performance.now() - this.start) / 1000;
    // Spacing in km, quantized per zoom level so pulses keep a steady on-screen rhythm.
    const density = this.opts.density ?? 1;
    const spacing = (1400 * density) / Math.pow(2, Math.round(zoom) - 3);
    const period = this.opts.period ?? 2.8;
    const pulseTime = this.reducedMotion ? 0 : (time / period) * spacing;
    const width = (this.opts.width ?? 1.1) * Math.pow(2, (zoom - 4) * 0.33) * dpr;

    gl.useProgram(this.program);
    // MapLibre 5 hands custom layers a matrix in world pixels (512 · 2^zoom per world); the
    // buffer holds Mercator 0..1, so scale x and y by the world size first.
    const world = 512 * Math.pow(2, zoom);
    const m = new Float32Array(options.modelViewProjectionMatrix as ArrayLike<number>);
    for (let i = 0; i < 8; i++) m[i] *= world;
    gl.uniformMatrix4fv(this.uniforms.u_matrix, false, m);
    gl.uniform2f(this.uniforms.u_viewport, gl.drawingBufferWidth, gl.drawingBufferHeight);
    gl.uniform1f(this.uniforms.u_width, Math.min(Math.max(width, 0.6 * dpr), 6 * dpr));
    gl.uniform1f(this.uniforms.u_time, pulseTime);
    gl.uniform1f(this.uniforms.u_spacing, spacing);
    gl.uniform1f(this.uniforms.u_opacity, this.opacity * zoomFade);
    gl.uniform1f(this.uniforms.u_pulse, this.reducedMotion ? 0.25 : 1);
    const colors = new Float32Array(18);
    this.opts.colors.slice(0, 6).forEach((c, i) => colors.set(c, i * 3));
    gl.uniform3fv(this.uniforms.u_colors, colors);

    gl.bindBuffer(gl.ARRAY_BUFFER, this.buffer!);
    const stride = FLOATS_PER_VERTEX * 4;
    const layout: [string, number, number][] = [
      ['a_pa', 2, 0],
      ['a_pb', 2, 2],
      ['a_corner', 2, 4],
      ['a_km', 2, 6],
      ['a_meta', 2, 8],
    ];
    for (const [name, size, offset] of layout) {
      const loc = this.attribs[name];
      if (loc < 0) continue;
      gl.enableVertexAttribArray(loc);
      gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride, offset * 4);
    }
    gl.enable(gl.BLEND);
    // Max blending: segment ends overlap at every vertex, and adding them would bead the line.
    const max = this.maxEquation(gl);
    if (max !== undefined) gl.blendEquation(max);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.drawArrays(gl.TRIANGLES, 0, this.vertexCount);
    if (max !== undefined) gl.blendEquation(gl.FUNC_ADD);
    for (const [name] of layout) {
      const loc = this.attribs[name];
      if (loc >= 0) gl.disableVertexAttribArray(loc);
    }
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

    if ((!this.paused && !this.reducedMotion) || settling) map.triggerRepaint();
  }
}

function compile(gl: WebGLRenderingContext | WebGL2RenderingContext, type: number, src: string): WebGLShader {
  const s = gl.createShader(type)!;
  gl.shaderSource(s, src);
  gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) {
    throw new Error(`flow layer shader failed: ${gl.getShaderInfoLog(s)}`);
  }
  return s;
}

export function hexToRgb(hex: string): [number, number, number] {
  const n = parseInt(hex.replace('#', ''), 16);
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}
