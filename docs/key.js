// The Option key: one ray-marched solid in a fragment shader, drawn only when
// something about it changes. No library and no image download.
"use strict";

const VERTEX = "attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}";

const FRAGMENT = `
precision highp float;
uniform float uSize, uPress, uLive;
uniform vec2 uTilt;
uniform vec3 uPage;
uniform sampler2D uLegend;

const float REST = .5;       // how far the cap stands above the deck
const float TRAVEL = .33;    // how far it goes down
const vec3 ORANGE = vec3(1., .165, .012);

float smax(float a, float b, float k) {
  float h = max(k - abs(a - b), 0.) / k;
  return max(a, b) + h * h * k * .25;
}
float box2(vec2 p, vec2 b, float r) {
  vec2 q = abs(p) - b + r;
  return length(max(q, 0.)) + min(max(q.x, q.y), 0.) - r;
}
float lift() { return REST - uPress * TRAVEL; }

float key(vec3 p) {
  p.y -= lift();                                   // top face sits at y = 0
  float t = clamp(-p.y / 1.1, 0., 1.);
  float wide = mix(.875, 1.02, pow(t, .8));        // sides flare toward the base
  float r = .075;
  vec2 w = vec2(box2(p.xz, vec2(wide - r), .2), abs(p.y + .55) - (.55 - r));
  float d = min(max(w.x, w.y), 0.) + length(max(w, 0.)) - r;
  float dish = 5.2 - length(p - vec3(0., 5.2 - .07, 0.));   // shallow bowl
  return smax(d, dish, .11) * .9;
}
vec3 normalAt(vec3 p) {
  vec2 e = vec2(.0012, 0.);
  return normalize(vec3(
    key(p + e.xyy) - key(p - e.xyy),
    key(p + e.yxy) - key(p - e.yxy),
    key(p + e.yyx) - key(p - e.yyx)));
}
float shadow(vec3 o, vec3 l, float k) {
  float res = 1., t = .03;
  for (int i = 0; i < 26; i++) {
    float h = key(o + l * t);
    res = min(res, k * h / t);
    t += clamp(h, .03, .22);
    if (res < .004 || t > 3.) break;
  }
  return clamp(res, 0., 1.);
}
// Studio: one wide softbox behind, a strip on the left, the page underneath.
vec3 studio(vec3 d) {
  vec3 c = mix(uPage * .5, vec3(.07), smoothstep(-.25, .15, d.y));
  vec2 s = d.xz / max(d.y, .08);
  float big = smoothstep(1.5, .1, abs(s.x + .75)) * smoothstep(1.25, .15, abs(s.y + 1.45));
  c += big * vec3(1.02, 1.04, 1.08) * smoothstep(.05, .4, d.y);
  c += smoothstep(.5, .1, abs(s.x + 2.6)) * smoothstep(0., .3, d.y) * .8;
  return c;
}

void main() {
  vec2 uv = (gl_FragCoord.xy / uSize) * 2. - 1.;
  float az = -.42 + uTilt.x * .13, el = .86 + uTilt.y * .07;
  vec3 ro = 8.2 * vec3(sin(az) * cos(el), sin(el), cos(az) * cos(el));
  vec3 look = vec3(0., -.02, 0.);
  vec3 f = normalize(look - ro), r = normalize(cross(f, vec3(0., 1., 0.))), u = cross(r, f);
  vec3 rd = normalize(uv.x * r + uv.y * u + 4.6 * f);
  float px = 2.3 / (uSize * 4.6);

  float deck = -ro.y / rd.y;                 // where the ray meets the page
  vec3 g = ro + rd * deck;
  float hole = box2(g.xz, vec2(1.085), .25);  // the slot the key sits in
  float limit = hole < 0. ? deck + 1.6 : deck;

  float t = 6.2, near = 1e3, tn = t;
  bool hit = false;
  for (int i = 0; i < 72; i++) {
    float h = key(ro + rd * t);
    float cone = h / (px * t);
    if (cone < near) { near = cone; tn = t; }
    if (h < .0008) { hit = true; break; }
    t += h;
    if (t > limit) break;
  }
  float cover = hit ? 1. : clamp(1. - near, 0., 1.);
  if (!hit) t = tn;

  // Page: transparent, carrying only the key's shadow and the light it leaks.
  vec3 sun = normalize(vec3(-.62, 1., -.34));
  float inside = smoothstep(px * deck, -px * deck, hole);
  float shade = 1. - shadow(vec3(g.x, .004, g.z), sun, 5.);
  float contact = exp(-max(hole, 0.) * 7.);
  float dark = clamp(shade * .42 + contact * .26, 0., 1.) * (1. - uLive);
  float leak = uLive * exp(-max(hole, 0.) * 4.2) * .6;
  vec4 page = vec4(vec3(1., .8, .36) * leak, clamp(dark + leak, 0., 1.));
  float lip = smoothstep(.035, .0, abs(hole - .018));
  page *= smoothstep(1., .72, max(abs(uv.x), abs(uv.y)));   // no edge where the canvas ends
  page = mix(page, vec4(vec3(1.), 1.), lip * .5 * (1. - uLive * .4));
  vec3 well = mix(vec3(.012), vec3(1., .5, .1) * 1.1, uLive);
  page = mix(page, vec4(sqrt(well), 1.), inside);

  vec3 c = vec3(0.);
  if (cover > 0.) {
    vec3 p = ro + rd * t, n = normalAt(p);
    float grain = fract(sin(dot(floor(p.xz * 210.), vec2(12.98, 78.23))) * 43758.5);
    n = normalize(n + (grain - .5) * .022);
    float topFace = smoothstep(.8, .95, n.y);
    vec3 ref = reflect(rd, n);
    float fres = .045 + .5 * pow(1. - max(dot(n, -rd), 0.), 5.);
    float key1 = max(dot(n, sun), 0.);
    float low = clamp((p.y + .1) / (lift() + .1), 0., 1.);

    vec3 ink = vec3(.0085, .009, .0105);
    vec2 q = p.xz / .875 * .5 + .5;
    float legend = texture2D(uLegend, vec2(q.x, q.y)).r * topFace;
    vec3 body = mix(ink, vec3(.86), legend);
    c = body * (key1 * 1.25 + .42 + .3 * n.y);
    c += studio(ref) * fres * mix(2.3, .5, legend);
    c *= mix(.35, 1., low);
    // Mic on: the slot lights the skirt from below and the page tints the rest.
    vec3 warm = ORANGE * uLive;
    c += warm * (1. - topFace) * (exp(-low * 4.6) * 1.3 + .035);
    c += warm * fres * .5;
    c = sqrt(clamp(c, 0., 1.));
  }
  gl_FragColor = mix(page, vec4(c, 1.), cover);
}`;

function drawLegend() {
  const size = 1024, canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ink = canvas.getContext("2d");
  ink.fillStyle = "#000";
  ink.fillRect(0, 0, size, size);
  ink.fillStyle = ink.strokeStyle = "#fff";
  ink.font = "500 152px -apple-system, 'SF Pro Text', 'Helvetica Neue', Arial, sans-serif";
  ink.textAlign = "right";
  ink.fillText("option", size - 140, size - 158);
  ink.lineWidth = 19;                               // the ⌥ sign
  ink.translate(size - 318, 188);
  ink.beginPath();
  ink.moveTo(0, 8); ink.lineTo(54, 8); ink.lineTo(116, 128); ink.lineTo(178, 128);
  ink.moveTo(104, 8); ink.lineTo(178, 8);
  ink.stroke();
  return canvas;
}

window.createKey = function createKey(canvas) {
  const gl = canvas.getContext("webgl", { premultipliedAlpha: true, antialias: false, preserveDrawingBuffer: true });
  if (!gl) return null;
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      console.warn("Key shader:", gl.getShaderInfoLog(shader));
      return null;
    }
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  gl.enableVertexAttribArray(0);
  gl.bindAttribLocation(program, 0, "p");
  gl.vertexAttribPointer(gl.getAttribLocation(program, "p"), 2, gl.FLOAT, false, 0, 0);
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, drawLegend());
  gl.generateMipmap(gl.TEXTURE_2D);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  const at = name => gl.getUniformLocation(program, name);
  const uniform = { size: at("uSize"), press: at("uPress"), live: at("uLive"), tilt: at("uTilt"), page: at("uPage") };

  let lost = false;
  canvas.addEventListener("webglcontextlost", event => { event.preventDefault(); lost = true; });
  return {
    get lost() { return lost; },
    size(pixels) {
      canvas.width = canvas.height = pixels;
      gl.viewport(0, 0, pixels, pixels);
    },
    draw({ press, live, x, y }) {
      if (lost) return;
      const mix = (a, b) => a + (b - a) * live;
      gl.uniform1f(uniform.size, canvas.width);
      gl.uniform1f(uniform.press, press);
      gl.uniform1f(uniform.live, live);
      gl.uniform2f(uniform.tilt, x, y);
      gl.uniform3f(uniform.page, mix(.72, 1), mix(.74, .15), mix(.76, .01));
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
  };
};
