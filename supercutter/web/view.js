"use strict";
// ── viewport ────────────────────────────────────────────────────────────────
class View {
  constructor(cv, draw) {
    this.cv = cv; this.ctx = cv.getContext("2d"); this.drawFn = draw; this.s = 4; this.ox = 20; this.oy = 20;
    this.bounds = [0, 0, 100, 100]; this.onClick = null;
    new ResizeObserver(() => this.resize()).observe(cv);
    cv.addEventListener("wheel", e => {
      e.preventDefault();
      const r = cv.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
      const [wx, wy] = this.s2w(mx, my), k = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      this.s *= k; this.ox = mx - wx * this.s; this.oy = (this.H - my) - wy * this.s; this.render();
    }, { passive: false });
    // one finger or the mouse pans, two fingers zoom
    cv.style.touchAction = "none";
    const pts = new Map(); let drag = null, pinch = null;
    const local = e => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
    const spread = () => { const [a, b] = pts.values(); return { d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, mx: (a[0] + b[0]) / 2, my: (a[1] + b[1]) / 2 }; };
    const restart = moved => {
      const [p] = pts.values(); drag = p ? { x: p[0], y: p[1], ox: this.ox, oy: this.oy, moved } : null;
      pinch = pts.size > 1 ? spread() : null;
    };
    cv.addEventListener("pointerdown", e => { cv.setPointerCapture(e.pointerId); pts.set(e.pointerId, local(e)); restart(pts.size > 1); });
    cv.addEventListener("pointermove", e => {
      if (!pts.has(e.pointerId)) return;
      pts.set(e.pointerId, local(e));
      if (pts.size > 1) {
        const now = spread(), [wx, wy] = this.s2w(pinch.mx, pinch.my);
        this.s *= now.d / pinch.d; this.ox = now.mx - wx * this.s; this.oy = (this.H - now.my) - wy * this.s;
        pinch = now; return this.render();
      }
      const [x, y] = pts.get(e.pointerId), dx = x - drag.x, dy = y - drag.y;
      if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
      if (drag.moved) { this.ox = drag.ox + dx; this.oy = drag.oy - dy; this.render(); }
    });
    const end = e => {
      if (!pts.delete(e.pointerId)) return;
      if (e.type === "pointerup" && !pts.size && !drag.moved && this.onClick) this.onClick(...this.s2w(...local(e)));
      restart(true);
    };
    cv.addEventListener("pointerup", end); cv.addEventListener("pointercancel", end);
    cv.addEventListener("dblclick", () => this.fit());
  }
  resize() {
    const d = devicePixelRatio || 1, r = this.cv.getBoundingClientRect();
    if (!r.width) return;
    this.W = r.width; this.H = r.height; this.cv.width = r.width * d; this.cv.height = r.height * d;
    this.ctx.setTransform(d, 0, 0, d, 0, 0); this.fit(this.bounds, true);
  }
  w2s(x, y) { return [this.ox + x * this.s, this.H - (this.oy + y * this.s)]; }
  s2w(x, y) { return [(x - this.ox) / this.s, (this.H - y - this.oy) / this.s]; }
  fit(b, keep) {
    if (b) this.bounds = b; b = this.bounds;
    if (!this.W) return;
    const bw = Math.max(b[2] - b[0], 1), bh = Math.max(b[3] - b[1], 1), pad = 50;
    this.s = Math.max(.01, Math.min((this.W - 2 * pad) / bw, (this.H - 2 * pad) / bh));
    this.ox = (this.W - bw * this.s) / 2 - b[0] * this.s; this.oy = (this.H - bh * this.s) / 2 - b[1] * this.s;
    this.render();
  }
  grid() {
    const c = this.ctx, [x0, y0] = this.s2w(0, this.H), [x1, y1] = this.s2w(this.W, 0);
    const raw = 70 / this.s, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map(m => m * p).find(v => v >= raw);
    c.lineWidth = 1; c.font = "10px Segoe UI"; c.fillStyle = "#5b6479";
    for (let x = Math.ceil(x0 / step) * step; x <= x1; x += step) {
      const [sx] = this.w2s(x, 0); c.strokeStyle = Math.abs(x) < 1e-9 ? "#ff5a1f66" : "#ffffff10";
      c.beginPath(); c.moveTo(sx, 0); c.lineTo(sx, this.H); c.stroke(); c.fillText(+x.toFixed(3), sx + 3, this.H - 4);
    }
    for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) {
      const [, sy] = this.w2s(0, y); c.strokeStyle = Math.abs(y) < 1e-9 ? "#ff5a1f66" : "#ffffff10";
      c.beginPath(); c.moveTo(0, sy); c.lineTo(this.W, sy); c.stroke(); c.fillText(+y.toFixed(3), 4, sy - 3);
    }
  }
  render() { if (!this.W) return; this.ctx.clearRect(0, 0, this.W, this.H); this.grid(); this.drawFn?.(this); }
  paths(list, style, dash) {
    const c = this.ctx; c.beginPath();
    for (const pl of list) { pl.forEach(([x, y], i) => { const [sx, sy] = this.w2s(x, y); i ? c.lineTo(sx, sy) : c.moveTo(sx, sy); }); }
    Object.assign(c, style); c.setLineDash(dash || []); c.stroke(); c.setLineDash([]);
  }
}
function tpBounds(tp, extra) {
  let b = extra ? [...extra] : [Infinity, Infinity, -Infinity, -Infinity];
  for (const pl of [...(tp?.cut || []), ...(tp?.travel || [])]) for (const [x, y] of pl) {
    if (x < b[0]) b[0] = x; if (y < b[1]) b[1] = y; if (x > b[2]) b[2] = x; if (y > b[3]) b[3] = y;
  }
  return isFinite(b[0]) ? b : [0, 0, 100, 100];
}
