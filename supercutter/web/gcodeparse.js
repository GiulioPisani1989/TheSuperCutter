"use strict";
// Browser-side G-code interpreter used by the viewer. Mirrors supercutter/gcode.py.
// Segment types: rapid (G0) · idle (G1-3, laser off / S0) · line (G1 laser on) · arc (G2/G3 laser on)
function parseGcode(text) {
  const SEG = /(\([^)]*\)|;.*)/, WORD = /([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))/g;
  const st = { x: 0, y: 0, rel: false, motion: 0, laser: false, s: 0, f: 0 };
  const segs = [], warn = new Set();
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity, pMin = Infinity, pMax = -Infinity;
  const lines = text.split(/\r?\n/);
  lines.forEach((line, n) => {
    const code = line.split(SEG).filter((_, i) => i % 2 === 0).join(" ");
    const d = {}, gs = [], ms = [];
    for (const m of code.matchAll(WORD)) {
      const L = m[1].toUpperCase(), v = parseFloat(m[2]);
      if (L === "G") gs.push(Math.round(v * 100) / 100); else if (L === "M") ms.push(Math.round(v)); else d[L] = v;
    }
    for (const g of gs) { if ([0, 1, 2, 3].includes(g)) st.motion = g; else if (g === 90) st.rel = false; else if (g === 91) st.rel = true; }
    for (const m of ms) { if (m === 3 || m === 4) st.laser = true; else if (m === 5) st.laser = false; }
    if ("S" in d) st.s = d.S;
    if ("F" in d) st.f = d.F;
    const arc = (st.motion === 2 || st.motion === 3) && !("R" in d);
    if (!("X" in d || "Y" in d || (arc && ("I" in d || "J" in d)))) return;
    if (st.rel) warn.add("relative (G91) moves are shown as absolute");
    const nx = "X" in d ? (st.rel ? st.x + d.X : d.X) : st.x, ny = "Y" in d ? (st.rel ? st.y + d.Y : d.Y) : st.y;
    const kind = arc ? st.motion : Math.min(st.motion, 1);
    const on = kind !== 0 && st.laser && st.s > 0;
    let pts;
    if (arc) {
      const i = d.I || 0, j = d.J || 0, cx = st.x + i, cy = st.y + j, r = Math.hypot(i, j);
      const a0 = Math.atan2(st.y - cy, st.x - cx), a1 = Math.atan2(ny - cy, nx - cx), full = Math.abs(nx - st.x) < 1e-9 && Math.abs(ny - st.y) < 1e-9;
      const TAU = 2 * Math.PI, mod = v => ((v % TAU) + TAU) % TAU;
      let sweep = kind === 2 ? (full ? -TAU : mod(a1 - a0) - TAU) : (full ? TAU : mod(a1 - a0));
      const k = Math.max(2, Math.ceil(Math.abs(sweep) / (Math.PI / 60)));
      pts = [];
      for (let q = 0; q <= k; q++) pts.push(cx + r * Math.cos(a0 + sweep * q / k), cy + r * Math.sin(a0 + sweep * q / k));
      pts[pts.length - 2] = nx; pts[pts.length - 1] = ny;
    } else pts = [st.x, st.y, nx, ny];
    let len = 0;
    for (let q = 2; q < pts.length; q += 2) len += Math.hypot(pts[q] - pts[q - 2], pts[q + 1] - pts[q - 1]);
    const type = kind === 0 ? "rapid" : !on ? "idle" : kind === 1 ? "line" : "arc";
    segs.push({ type, s: on ? st.s : 0, f: st.f, pts, len, line: n + 1 });
    if (on) {
      pMin = Math.min(pMin, st.s); pMax = Math.max(pMax, st.s);
      for (let q = 0; q < pts.length; q += 2) { minX = Math.min(minX, pts[q]); maxX = Math.max(maxX, pts[q]); minY = Math.min(minY, pts[q + 1]); maxY = Math.max(maxY, pts[q + 1]); }
    }
    st.x = nx; st.y = ny;
  });
  if (!isFinite(minX)) for (const sg of segs) for (let q = 0; q < sg.pts.length; q += 2) {
    minX = Math.min(minX, sg.pts[q]); maxX = Math.max(maxX, sg.pts[q]); minY = Math.min(minY, sg.pts[q + 1]); maxY = Math.max(maxY, sg.pts[q + 1]);
  }
  if (!isFinite(minX)) { minX = minY = 0; maxX = maxY = 100; }
  if (!isFinite(pMin)) { pMin = pMax = 0; }
  const stats = {};
  for (const t of ["rapid", "idle", "line", "arc"]) stats[t] = { n: 0, len: 0, min: 0 };
  for (const sg of segs) {
    const o = stats[sg.type]; o.n++; o.len += sg.len;
    o.min += sg.len / (sg.type === "rapid" ? 3000 : (sg.f || 1000));
  }
  return { segs, bbox: [minX, minY, maxX, maxY], pMin, pMax, stats, lines: lines.length, warnings: [...warn] };
}
