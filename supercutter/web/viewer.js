"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const mins = m => m < 1 ? `${Math.round(m * 60)} s` : m < 90 ? `${m.toFixed(1)} min` : `${Math.floor(m / 60)} h ${Math.round(m % 60)} min`;
const STOPS = [[0, [120, 40, 8]], [0.5, [255, 100, 20]], [1, [255, 240, 170]]];
const BINS = 24;
function ramp(t) {
  t = Math.max(0, Math.min(1, t));
  for (let i = 1; i < STOPS.length; i++) if (t <= STOPS[i][0]) {
    const [t0, a] = STOPS[i - 1], [t1, b] = STOPS[i], k = (t - t0) / (t1 - t0);
    return `rgb(${a.map((v, j) => Math.round(v + (b[j] - v) * k)).join(",")})`;
  }
  return `rgb(${STOPS.at(-1)[1].join(",")})`;
}
const show = { line: true, arc: true, idle: true, rapid: true };
let files = [], cur = 0, model = null;

const view = new View($("#cv"), v => {
  if (!model) return;
  const c = v.ctx, n = Math.round(model.segs.length * $("#progress").value / 1000);
  const lo = +$("#rMin").value / 1000, hi = +$("#rMax").value / 1000;
  const flat = model.pMax === model.pMin, span = flat ? 1 : model.pMax - model.pMin;
  const bins = Array.from({ length: BINS }, () => []), idle = [], rapid = [];
  for (let i = 0; i < n; i++) {
    const sg = model.segs[i];
    if (!show[sg.type]) continue;
    if (sg.type === "rapid") rapid.push(sg); else if (sg.type === "idle") idle.push(sg);
    else {
      const t = flat ? 1 : (sg.s - model.pMin) / span;
      if (t < lo - 1e-9 || t > hi + 1e-9) continue;
      bins[Math.min(BINS - 1, Math.floor(t * BINS))].push(sg);
    }
  }
  const stroke = (list, style, dash) => {
    if (!list.length) return;
    c.beginPath();
    for (const sg of list) for (let q = 0; q < sg.pts.length; q += 2) {
      const [sx, sy] = v.w2s(sg.pts[q], sg.pts[q + 1]);
      q ? c.lineTo(sx, sy) : c.moveTo(sx, sy);
    }
    Object.assign(c, style); c.setLineDash(dash || []); c.stroke(); c.setLineDash([]);
  };
  stroke(rapid, { strokeStyle: "#7d859766", lineWidth: 1, shadowBlur: 0 }, [3, 5]);
  stroke(idle, { strokeStyle: "#4a90e299", lineWidth: 1.2, shadowBlur: 0 }, [6, 4]);
  const glow = $("#glow").checked;
  bins.forEach((list, b) => {
    const col = ramp((b + 0.5) / BINS);
    stroke(list, { strokeStyle: col, lineWidth: 1.7, shadowColor: col, shadowBlur: glow ? 5 : 0 });
  });
  c.shadowBlur = 0;
  // start marker
  if (model.segs.length) { const [sx, sy] = v.w2s(model.segs[0].pts[0], model.segs[0].pts[1]); c.fillStyle = "#3ddc97"; c.beginPath(); c.arc(sx, sy, 4, 0, 7); c.fill(); }
});

function load(i) {
  cur = i; const f = files[i];
  model = parseGcode(f.gcode ?? f.text);
  document.title = f.name + " · G-code viewer";
  $("#pLo").textContent = "S" + Math.round(model.pMin); $("#pHi").textContent = "S" + Math.round(model.pMax);
  updateRange();
  $$(".ty").forEach(el => {
    const o = model.stats[el.dataset.t];
    $("small", el).innerHTML = `${o.n.toLocaleString()} moves<br>${o.len.toFixed(0)} mm`;
  });
  const [x0, y0, x1, y1] = model.bbox, active = model.stats.line.min + model.stats.arc.min, tot = active + model.stats.idle.min + model.stats.rapid.min;
  $("#stats").innerHTML = [
    ["size", `${(x1 - x0).toFixed(1)} × ${(y1 - y0).toFixed(1)} mm`], ["lines", model.lines.toLocaleString()],
    ["power", `S${Math.round(model.pMin)}–S${Math.round(model.pMax)}`], ["time", "≈ " + mins(tot)],
    ...[...(files[cur].warnings || []), ...model.warnings].map(w => ["⚠", w, "warn"])].map(([k, v, cls]) => `<span class="chip ${cls || ""}">${k} <b>${v}</b></span>`).join("");
  $("#wait").hidden = true;
  view.resize(); view.fit([x0, y0, x1, y1]);
}
function updateRange() {
  let a = +$("#rMin").value, b = +$("#rMax").value;
  if (a > b) { [a, b] = [b, a]; }
  const span = model.pMax - model.pMin;
  $("#pRange").textContent = `S${Math.round(model.pMin + span * a / 1000)} – S${Math.round(model.pMin + span * b / 1000)}`;
}
$$(".ty").forEach(el => el.addEventListener("click", e => {
  e.preventDefault(); const t = el.dataset.t; show[t] = !show[t]; el.classList.toggle("off", !show[t]); view.render();
}));
["rMin", "rMax"].forEach(id => $("#" + id).addEventListener("input", () => {
  // keep the two thumbs ordered
  if (+$("#rMin").value > +$("#rMax").value) $("#" + id).value = id === "rMin" ? $("#rMax").value : $("#rMin").value;
  updateRange(); view.render();
}));
$("#progress").addEventListener("input", () => { $("#prog").textContent = ($("#progress").value / 10).toFixed(0) + " %"; view.render(); });
$("#glow").addEventListener("input", () => view.render());
$("#file").addEventListener("change", e => load(+e.target.value));

function download(name, text) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" })); a.download = name;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}
$("#dl").onclick = () => download(files[cur].name, files[cur].gcode ?? files[cur].text);
$("#dlall").onclick = async () => { for (const f of files) { download(f.name, f.gcode ?? f.text); await new Promise(r => setTimeout(r, 250)); } };

// The opener page hands the files over (it may still be generating them); poll until they arrive.
(function wait(tries = 0) {
  const got = window.opener && window.opener.__viewerFiles;
  if (got && got.length) {
    files = got;
    $("#file").innerHTML = files.map((f, i) => `<option value="${i}">${f.name}</option>`).join("");
    $("#file").hidden = files.length < 2; $("#dlall").hidden = files.length < 2;
    return load(0);
  }
  if (!window.opener || tries > 600) { $("#wait").textContent = "No file received. Open this viewer from TheSuperCutter."; return; }
  setTimeout(() => wait(tries + 1), 100);
})();
