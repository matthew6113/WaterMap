// Each segment is a screen-space quad (two triangles). Positions are Web Mercator
// (0..1) and projected with MapLibre's model-view-projection matrix.
export const VERTEX_SHADER = /* glsl */ `
precision highp float;
uniform mat4 u_matrix;
uniform vec2 u_viewport;
uniform float u_width;
attribute vec2 a_pa;
attribute vec2 a_pb;
attribute vec2 a_corner; // x: 0 = start, 1 = end; y: side -1 / +1
attribute vec2 a_km;     // km to outlet at start / end
attribute vec2 a_meta;   // x: flow 0..1, y: class
varying float v_km;
varying float v_side;
varying float v_flow;
varying float v_cls;

void main() {
  vec4 ca = u_matrix * vec4(a_pa, 0.0, 1.0);
  vec4 cb = u_matrix * vec4(a_pb, 0.0, 1.0);
  vec2 half_vp = u_viewport * 0.5;
  vec2 sa = ca.xy / ca.w * half_vp;
  vec2 sb = cb.xy / cb.w * half_vp;
  vec2 d = sb - sa;
  float len = length(d);
  vec2 dir = len > 1e-4 ? d / len : vec2(1.0, 0.0);
  vec2 nrm = vec2(-dir.y, dir.x);
  float w = u_width * (0.45 + 1.55 * a_meta.x);
  float t = a_corner.x;
  vec4 c = mix(ca, cb, t);
  vec2 offset = nrm * a_corner.y * w + dir * (t * 2.0 - 1.0) * w * 0.6;
  c.xy += offset / half_vp * c.w;
  gl_Position = c;
  v_km = mix(a_km.x, a_km.y, t);
  v_side = a_corner.y;
  v_flow = a_meta.x;
  v_cls = a_meta.y;
}
`;

export const FRAGMENT_SHADER = /* glsl */ `
precision highp float;
uniform float u_time;
uniform float u_spacing;
uniform float u_opacity;
uniform float u_pulse;
uniform vec3 u_colors[6];
varying float v_km;
varying float v_side;
varying float v_flow;
varying float v_cls;

vec3 classColor(float c) {
  if (c < 0.5) return u_colors[0];
  if (c < 1.5) return u_colors[1];
  if (c < 2.5) return u_colors[2];
  if (c < 3.5) return u_colors[3];
  if (c < 4.5) return u_colors[4];
  return u_colors[5];
}

void main() {
  float edge = 1.0 - abs(v_side);
  float glow = edge * edge;
  float core = smoothstep(0.35, 0.9, edge);
  // Phase wraps at points that move toward smaller km (downstream).
  float phase = fract((v_km + u_time) / u_spacing);
  float head = pow(1.0 - phase, 7.0);
  float base = 0.16 + 0.22 * v_flow;
  float a = (base * glow + head * u_pulse * (0.5 + 0.7 * v_flow) * (0.35 * glow + core)) * u_opacity;
  vec3 col = classColor(v_cls);
  gl_FragColor = vec4(col * a, a);
}
`;
