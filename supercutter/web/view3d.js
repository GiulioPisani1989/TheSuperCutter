// Minimal WebGL mesh viewer: orbit (drag), pan (right-drag / shift-drag), zoom (wheel / pinch), double-click to reset.
// Mesh = { pos: [x,y,z,...], nor: [...], col: [r,g,b,...], bounds: [[min],[max]] } as triangle soup, Z up.
class Viewer3D {
  constructor(host) {
    this.host = host;
    this.canvas = document.createElement("canvas");
    this.canvas.style.cssText = "width:100%;height:100%;display:block;touch-action:none;cursor:grab";
    host.appendChild(this.canvas);
    const gl = this.gl = this.canvas.getContext("webgl", { antialias: true });
    if (!gl) { host.innerHTML = `<span class="empty">WebGL is not available in this browser</span>`; return; }
    const sh = (t, s) => { const o = gl.createShader(t); gl.shaderSource(o, s); gl.compileShader(o); if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o)); return o; };
    const pr = this.prog = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, `attribute vec3 p,n,c; uniform mat4 mvp; uniform mat3 nm; varying vec3 vn,vc;
      void main(){ vn = nm*n; vc = c; gl_Position = mvp*vec4(p,1.0); }`));
    gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, `precision mediump float; varying vec3 vn,vc; uniform vec3 key;
      void main(){ vec3 n = normalize(vn);
        float l = 0.36 + 0.62*max(dot(n,key),0.0) + 0.14*max(n.y,0.0);
        gl_FragColor = vec4(vc*l, 1.0); }`));
    gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(pr));
    this.loc = { p: gl.getAttribLocation(pr, "p"), n: gl.getAttribLocation(pr, "n"), c: gl.getAttribLocation(pr, "c"),
      mvp: gl.getUniformLocation(pr, "mvp"), nm: gl.getUniformLocation(pr, "nm"), key: gl.getUniformLocation(pr, "key") };
    const dp = this.dprog = gl.createProgram();
    gl.attachShader(dp, sh(gl.VERTEX_SHADER, `attribute vec3 p; attribute vec2 t; uniform mat4 mvp; varying vec2 vt; void main(){ vt = t; gl_Position = mvp*vec4(p,1.0); }`));
    gl.attachShader(dp, sh(gl.FRAGMENT_SHADER, `precision mediump float; varying vec2 vt; uniform sampler2D tex; void main(){ gl_FragColor = texture2D(tex, vt); }`));
    gl.linkProgram(dp);
    this.dloc = { p: gl.getAttribLocation(dp, "p"), t: gl.getAttribLocation(dp, "t"), mvp: gl.getUniformLocation(dp, "mvp"), tex: gl.getUniformLocation(dp, "tex") };
    this.decals = [];
    this.buf = { p: gl.createBuffer(), n: gl.createBuffer(), c: gl.createBuffer() };
    this.count = 0;
    this.reset(); this.bind();
    new ResizeObserver(() => this.draw()).observe(host);
  }
  reset() { this.yaw = -0.7; this.pitch = 0.5; this.dist = 1; this.pan = [0, 0, 0]; this.draw(); }
  set(mesh, keep) {
    const gl = this.gl; if (!gl) return;
    const up = (b, a) => { gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(a), gl.STATIC_DRAW); };
    up(this.buf.p, mesh.pos); up(this.buf.n, mesh.nor); up(this.buf.c, mesh.col);
    this.count = mesh.pos.length / 3;
    this.loadDecals(mesh.decals || []);
    const [lo, hi] = mesh.bounds;
    this.center = lo.map((v, i) => (v + hi[i]) / 2);
    this.radius = Math.hypot(...lo.map((v, i) => hi[i] - v)) / 2 || 1;
    if (keep) this.draw(); else this.reset();
  }
  loadDecals(list) {
    const gl = this.gl, token = this.decalToken = (this.decalToken || 0) + 1;
    this.decals = [];
    list.forEach(d => {
      const img = new Image();
      img.onload = () => {
        if (token !== this.decalToken) return;
        const tex = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
        const pot = x => (x & (x - 1)) === 0;
        if (pot(img.width) && pot(img.height)) { gl.generateMipmap(gl.TEXTURE_2D); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR); }
        else gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        const q = d.quad, uv = [0, 1, 1, 1, 1, 0, 0, 0], v = [];
        for (const k of [0, 1, 2, 0, 2, 3]) v.push(q[k * 3], q[k * 3 + 1], q[k * 3 + 2], uv[k * 2], uv[k * 2 + 1]);
        const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(v), gl.STATIC_DRAW);
        this.decals.push({ tex, buf }); this.draw();
      };
      img.src = d.png;
    });
  }
  bind() {
    const c = this.canvas; let drag = null; const pts = new Map(); let pinch = 0;
    c.addEventListener("pointerdown", e => { c.setPointerCapture(e.pointerId); pts.set(e.pointerId, e); drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }; c.style.cursor = "grabbing"; });
    c.addEventListener("pointerup", e => { pts.delete(e.pointerId); drag = null; pinch = 0; c.style.cursor = "grab"; });
    c.addEventListener("contextmenu", e => e.preventDefault());
    c.addEventListener("pointermove", e => {
      if (pts.has(e.pointerId)) pts.set(e.pointerId, e);
      if (pts.size === 2) { const [a, b] = [...pts.values()], d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY); if (pinch) { this.dist = Math.min(8, Math.max(0.1, this.dist * pinch / d)); this.draw(); } pinch = d; return; }
      if (!drag) return;
      const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY;
      if (drag.pan) {
        const s = this.radius * this.dist * 2.2 / c.clientHeight, cy = Math.cos(this.yaw), sy = Math.sin(this.yaw);
        const rx = [cy, sy, 0], uy = [-sy * Math.sin(this.pitch), cy * Math.sin(this.pitch), Math.cos(this.pitch)];
        for (let i = 0; i < 3; i++) this.pan[i] += (-dx * rx[i] + dy * uy[i]) * s;
      } else { this.yaw -= dx * 0.008; this.pitch = Math.max(-1.55, Math.min(1.55, this.pitch + dy * 0.008)); }
      this.draw();
    });
    c.addEventListener("wheel", e => { e.preventDefault(); this.dist = Math.min(8, Math.max(0.1, this.dist * Math.exp(e.deltaY * 0.0012))); this.draw(); }, { passive: false });
    c.addEventListener("dblclick", () => this.reset());
  }
  draw() {
    const gl = this.gl, c = this.canvas; if (!gl) return;
    const dpr = window.devicePixelRatio || 1, w = Math.max(1, c.clientWidth * dpr | 0), h = Math.max(1, c.clientHeight * dpr | 0);
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    gl.viewport(0, 0, w, h); gl.clearColor(0.035, 0.043, 0.063, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!this.count) return;
    gl.enable(gl.DEPTH_TEST);
    // camera: orbit around the (panned) centre, Z up
    const R = this.radius * this.dist * 2.6, cp = Math.cos(this.pitch), sp = Math.sin(this.pitch);
    const ctr = this.center.map((v, i) => v + this.pan[i]);
    const eye = [ctr[0] + R * cp * Math.sin(this.yaw), ctr[1] - R * cp * Math.cos(this.yaw), ctr[2] + R * sp];
    const view = lookAt(eye, ctr, [0, 0, 1]), proj = perspective(0.8, w / h, this.radius * 0.05, this.radius * 40);
    const mvp = mul(proj, view);
    const nm = [view[0], view[1], view[2], view[4], view[5], view[6], view[8], view[9], view[10]];
    const key = norm(transform3(nm, [-0.4, -0.6, 0.8]));
    gl.useProgram(this.prog);
    gl.uniformMatrix4fv(this.loc.mvp, false, mvp); gl.uniformMatrix3fv(this.loc.nm, false, nm); gl.uniform3fv(this.loc.key, key);
    for (const k of ["p", "n", "c"]) { gl.bindBuffer(gl.ARRAY_BUFFER, this.buf[k]); gl.enableVertexAttribArray(this.loc[k]); gl.vertexAttribPointer(this.loc[k], 3, gl.FLOAT, false, 0, 0); }
    gl.drawArrays(gl.TRIANGLES, 0, this.count);
    if (this.decals.length) {                                   // engraved pictures, blended over the faces
      gl.useProgram(this.dprog); gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
      gl.uniformMatrix4fv(this.dloc.mvp, false, mvp); gl.uniform1i(this.dloc.tex, 0);
      gl.disableVertexAttribArray(this.loc.n); gl.disableVertexAttribArray(this.loc.c);
      for (const d of this.decals) {
        gl.bindTexture(gl.TEXTURE_2D, d.tex); gl.bindBuffer(gl.ARRAY_BUFFER, d.buf);
        gl.enableVertexAttribArray(this.dloc.p); gl.vertexAttribPointer(this.dloc.p, 3, gl.FLOAT, false, 20, 0);
        gl.enableVertexAttribArray(this.dloc.t); gl.vertexAttribPointer(this.dloc.t, 2, gl.FLOAT, false, 20, 12);
        gl.drawArrays(gl.TRIANGLES, 0, 6);
      }
      gl.depthMask(true); gl.disable(gl.BLEND);
      gl.disableVertexAttribArray(this.dloc.p); gl.disableVertexAttribArray(this.dloc.t);
    }
  }
}
const norm = v => { const l = Math.hypot(...v) || 1; return v.map(x => x / l); };
const transform3 = (m, v) => [m[0] * v[0] + m[3] * v[1] + m[6] * v[2], m[1] * v[0] + m[4] * v[1] + m[7] * v[2], m[2] * v[0] + m[5] * v[1] + m[8] * v[2]];
function lookAt(e, t, up) {
  const z = norm([e[0] - t[0], e[1] - t[1], e[2] - t[2]]);
  const x = norm([up[1] * z[2] - up[2] * z[1], up[2] * z[0] - up[0] * z[2], up[0] * z[1] - up[1] * z[0]]);
  const y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
  return [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
    -(x[0] * e[0] + x[1] * e[1] + x[2] * e[2]), -(y[0] * e[0] + y[1] * e[1] + y[2] * e[2]), -(z[0] * e[0] + z[1] * e[1] + z[2] * e[2]), 1];
}
function perspective(fov, aspect, n, f) {
  const t = 1 / Math.tan(fov / 2);
  return [t / aspect, 0, 0, 0, 0, t, 0, 0, 0, 0, (f + n) / (n - f), -1, 0, 0, 2 * f * n / (n - f), 0];
}
function mul(a, b) {
  const o = new Array(16).fill(0);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) for (let k = 0; k < 4; k++) o[c * 4 + r] += a[k * 4 + r] * b[c * 4 + k];
  return o;
}
