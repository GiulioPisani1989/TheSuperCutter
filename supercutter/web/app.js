"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const num = id => { const v = $("#" + id).value; return v === "" ? null : parseFloat(v); };
const chk = id => $("#" + id).checked;
const debounce = (fn, ms = 250) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const GC_EXT = /\.(nc|gcode|ngc|tap|txt|gc|cnc)$/i;

window.addEventListener("error", e => toast("Script error: " + e.message, true));
window.addEventListener("unhandledrejection", e => toast("Error: " + (e.reason?.message || e.reason), true));
// ── plumbing ────────────────────────────────────────────────────────────────
function toast(msg, err) {
  const d = document.createElement("div");
  d.className = "t" + (err ? " err" : ""); d.textContent = msg;
  $("#toast").append(d); setTimeout(() => d.remove(), err ? 7000 : 3200);
}
async function api(path, body, tries = 0) {
  if (window.scOnline) return window.scOnline(path, body);   // web version: same functions, run in the browser
  let r;
  try { r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); }
  catch (e) { if (tries < 2) return api(path, body, tries + 1); throw new Error("Cannot reach the TheSuperCutter server. Is it still running?"); }
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  return j;
}
const guard = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message, true); } };
function download(name, text, type = "text/plain") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type })); a.download = name;
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}
const downloadMany = async list => { for (const f of list) { download(f.name, f.gcode ?? f.text); await new Promise(r => setTimeout(r, 250)); } };
// Opens the G-code viewer in a new tab (must be called synchronously from a click).
// `files` may be an array or a promise of one: [{name, gcode}].
function openViewer(files) {
  window.__viewerFiles = null;
  const w = window.open("viewer.html", "_blank");
  if (!w) toast("Pop-up blocked: allow pop-ups for this page", true);
  Promise.resolve(files).then(f => { window.__viewerFiles = f; }).catch(e => { w?.close(); toast(e.message, true); });
}
const fileName = f => f._path || f.webkitRelativePath || f.name;
const readText = f => f.text();
const readDataURL = f => new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f); });
const chips = (el, items) => { el.innerHTML = items.filter(Boolean).map(([k, v, cls]) => `<span class="chip ${cls || ""}">${k} <b>${v}</b></span>`).join(""); };
const mins = m => m < 1 ? `${Math.round(m * 60)} s` : m < 90 ? `${m.toFixed(1)} min` : `${Math.floor(m / 60)} h ${Math.round(m % 60)} min`;
const statChips = (el, s, extra = []) => chips(el, [
  s.width ? ["size", `${s.width.toFixed(1)} × ${s.height.toFixed(1)} mm`] : null,
  ["cut", `${Math.round(s.cut_length)} mm`], ["time", "≈ " + mins(s.minutes)], ["lines", s.lines.toLocaleString()],
  ...extra, ...(s.warnings || []).map(w => ["⚠", w, "warn"])]);

// G-code goes stale as soon as a value changes: its buttons switch off until it is generated again.
// `when` limits which fields count. `run` drops a result whose values changed while it was being generated.
function resultGuard(panel, buttons, when = () => true) {
  let rev = 0;
  const enable = on => buttons.forEach(b => { $(b).disabled = !on; });
  const touch = () => { rev++; enable(false); };
  $(panel).addEventListener("input", e => { if (!e.target.closest(".mat") && when(e.target)) touch(); });
  return { touch, run: async job => {
    touch(); const at = rev, r = await job();
    if (at === rev) enable(true); else toast("A value changed while generating: generate again", true);
    return r;
  } };
}

async function collectDrop(dt) {
  const entries = [...(dt.items || [])].map(i => i.webkitGetAsEntry && i.webkitGetAsEntry()).filter(Boolean);
  if (!entries.length) return [...dt.files];
  const out = [];
  async function walk(e, path) {
    if (e.isFile) { const f = await new Promise(r => e.file(r)); f._path = path + e.name; out.push(f); }
    else {
      const rd = e.createReader(); let all = [];
      for (;;) { const b = await new Promise(r => rd.readEntries(r)); if (!b.length) break; all = all.concat(b); }
      for (const c of all) await walk(c, path + e.name + "/");
    }
  }
  for (const e of entries) await walk(e, "");
  return out;
}
function makeDrop(el, onFiles, input) {
  input = input || $("input[type=file]", el);
  // Zones whose input is visible-but-transparent (overlay) open the chooser natively.
  // Only zones with a hidden input need a scripted click.
  if (input?.hidden) el.addEventListener("click", e => { if (!e.target.closest("button, input")) input.click(); });
  input?.addEventListener("change", () => { onFiles([...input.files]); input.value = ""; });
  ["dragenter", "dragover"].forEach(t => el.addEventListener(t, e => { e.preventDefault(); el.classList.add("over"); }));
  ["dragleave", "drop"].forEach(t => el.addEventListener(t, e => { e.preventDefault(); el.classList.remove("over"); }));
  el.addEventListener("drop", guard(async e => onFiles(await collectDrop(e.dataTransfer))));
}
// stop the browser from navigating away when a file misses a drop zone
["dragover", "drop"].forEach(t => window.addEventListener(t, e => e.preventDefault()));

function toolpathView(canvasId) {
  const state = { tp: null, extra: null };
  const v = new View($("#" + canvasId), v => {
    if (!state.tp) return;
    v.paths(state.tp.travel, { strokeStyle: "#4a90e266", lineWidth: 1 }, [4, 4]);
    v.paths(state.tp.cut, { strokeStyle: "#ff7a2f", lineWidth: 1.6, shadowColor: "#ff5a1f", shadowBlur: 6 });
    v.ctx.shadowBlur = 0;
  });
  v.set = (tp, extra) => { state.tp = tp; v.fit(tpBounds(tp, extra)); };
  return v;
}

// ── tabs ────────────────────────────────────────────────────────────────────
function showTab(name) {
  $$(".side button[data-tab]").forEach(b => b.classList.toggle("on", b.dataset.tab === name));
  $$(".tab").forEach(t => t.classList.toggle("on", t.id === "tab-" + name));
  requestAnimationFrame(() => Object.values(views).forEach(v => v.resize()));
}
$$(".side button[data-tab]").forEach(b => b.onclick = () => showTab(b.dataset.tab));
const segs = (sel, cb) => $$(sel + " button").forEach(b => b.onclick = () => { $$(sel + " button").forEach(x => x.classList.toggle("on", x === b)); cb(b); });
const views = {};

// ── parts library (shared) ──────────────────────────────────────────────────
const parts = [];
let selPart = null;
const layoutOut = resultGuard("#tab-layout .panel", ["#l_dl", "#l_dlall"]);
const badge = () => { const e = $("#partCount"); e.textContent = parts.length; e.style.display = parts.length ? "block" : "none"; };
const addParts = guard(async list => {
  const gc = list.filter(f => GC_EXT.test(f.name));
  if (list.length > gc.length) toast(`Skipped ${list.length - gc.length} non-G-code file(s)`, true);
  if (!gc.length) return;
  const files = [];
  for (const f of gc) files.push({ name: f.name_ ?? fileName(f), text: f.text_ ?? await readText(f) });
  const res = await api("/api/gcode/analyze", { files });
  res.files.forEach((r, i) => {
    if (!r.bbox) { toast(`${r.name}: no cutting moves found, skipped`, true); return; }
    parts.push({ id: crypto.randomUUID(), name: r.name, text: files[i].text, qty: 1, info: r });
  });
  layoutOut.touch(); badge(); renderParts(); toast(`${res.files.length} file(s) added`);
});
const sendToLayout = (items) => addParts(items.map(i => ({ name: i.name, name_: i.name, text_: i.gcode ?? i.text })));
function renderParts() {
  const box = $("#partList");
  box.innerHTML = parts.map((p, i) => `<div class="item ${p.id === selPart ? "sel" : ""}" data-i="${i}" title="${p.name}">
    <span class="nm">${p.name.split("/").pop()}</span><span class="dim">${p.info.width.toFixed(1)}×${p.info.height.toFixed(1)}</span>
    <input type="number" min="1" value="${p.qty}" data-q="${i}" title="copies">
    <button data-up="${i}">▲</button><button data-dn="${i}">▼</button><button data-rm="${i}">✕</button></div>`).join("")
    || `<div class="muted">No parts yet.</div>`;
  box.onclick = e => {
    const t = e.target, g = a => t.dataset[a] !== undefined ? +t.dataset[a] : null;
    if (g("rm") !== null) parts.splice(g("rm"), 1);
    else if (g("up") > 0) [parts[g("up") - 1], parts[g("up")]] = [parts[g("up")], parts[g("up") - 1]];
    else if (g("dn") !== null && g("dn") < parts.length - 1) [parts[g("dn") + 1], parts[g("dn")]] = [parts[g("dn")], parts[g("dn") + 1]];
    else if (t.closest(".nm")) { selPart = parts[+t.closest(".item").dataset.i].id; previewPart(); }
    else return;
    layoutOut.touch(); badge(); renderParts();
  };
  box.onchange = e => { if (e.target.dataset.q !== undefined) parts[+e.target.dataset.q].qty = Math.max(1, parseInt(e.target.value) || 1); };
}
function previewPart() {
  const p = parts.find(p => p.id === selPart); if (!p) return;
  layoutState.sheets = null; layoutState.partTp = p.info.toolpath; $("#sheetTabs").innerHTML = "";
  views.layout.fit(tpBounds(p.info.toolpath));
  statChips($("#st_layout"), { ...p.info, minutes: p.info.minutes }, [["preview", p.name.split("/").pop()]]);
}
makeDrop($("#dz_parts"), addParts, $("#in_files"));
$("#p_files").onclick = () => $("#in_files").click();
$("#p_folder").onclick = () => $("#in_folder").click();
$("#in_folder").addEventListener("change", e => { addParts([...e.target.files]); e.target.value = ""; });
$("#l_clear").onclick = () => { layoutOut.touch(); parts.length = 0; selPart = null; badge(); renderParts(); };
segs("#modeSeg", b => { layoutOut.touch(); $("#m_nest").hidden = b.dataset.m !== "nest"; $("#m_concat").hidden = b.dataset.m !== "concat"; });

// ── layout view ─────────────────────────────────────────────────────────────
const layoutState = { sheets: null, cur: 0, bed: null, partTp: null };
views.layout = new View($("#cv_layout"), v => {
  const c = v.ctx, st = layoutState, sh = st.sheets?.[st.cur];
  if (st.bed) {
    const [x0, y0] = v.w2s(0, 0), [x1, y1] = v.w2s(st.bed[0], st.bed[1]);
    c.fillStyle = "#ffffff08"; c.fillRect(x0, y1, x1 - x0, y0 - y1);
    c.strokeStyle = "#3ddc97"; c.lineWidth = 2; c.strokeRect(x0, y1, x1 - x0, y0 - y1);
  }
  const tp = sh ? sh.toolpath : st.partTp;
  if (tp) {
    v.paths(tp.travel, { strokeStyle: "#4a90e255", lineWidth: 1 }, [4, 4]);
    v.paths(tp.cut, { strokeStyle: "#ff7a2f", lineWidth: 1.4 });
  }
  if (sh) for (const p of sh.placements) {
    const [x0, y0] = v.w2s(p.x, p.y), [x1, y1] = v.w2s(p.x + p.w, p.y + p.h);
    c.strokeStyle = "#ffffff55"; c.lineWidth = 1; c.setLineDash([5, 4]); c.strokeRect(x0, y1, x1 - x0, y0 - y1); c.setLineDash([]);
    c.fillStyle = "#ffffffaa"; c.font = "11px Segoe UI"; c.fillText(p.name.split("/").pop() + (p.rot ? " ↻" : ""), x0 + 4, y1 + 13);
  }
});
function showSheet(i) {
  const st = layoutState; st.cur = i; const sh = st.sheets[i];
  $$("#sheetTabs button").forEach((b, k) => b.classList.toggle("on", k === i));
  const b = st.bed ? [0, 0, st.bed[0], st.bed[1]] : tpBounds(sh.toolpath);
  views.layout.fit(b);
  const placed = st.sheets.reduce((a, s) => a + s.placements.length, 0);
  statChips($("#st_layout"), { width: 0, height: 0, ...sh.stats }, [
    sh.utilization != null ? ["board used", sh.utilization + " %", "good"] : null,
    ["parts on sheet", sh.placements.length], ["parts total", placed],
    st.unplaced.length ? ["could not fit", st.unplaced.join(", "), "warn"] : null,
  ].filter(Boolean));
}
$("#l_go").onclick = guard(async () => {
  if (!parts.length) return toast("Add some G-code parts first", true);
  const files = parts.map(p => ({ name: p.name.split("/").pop(), text: p.text, qty: p.qty }));
  const nest = $("#modeSeg .on").dataset.m === "nest";
  const res = await layoutOut.run(() => nest
    ? api("/api/layout/nest", { files, bed_w: num("n_w"), bed_h: num("n_h"), margin: num("n_m"), gap: num("n_g"), rotate: chk("n_rot") })
    : api("/api/layout/concat", { files, start_x: num("c_sx"), start_y: num("c_sy"), step_x: num("c_x"), step_y: num("c_y"), auto_step: $("#c_auto").value, gap: num("c_gap") }));
  if (!res.sheets.length) layoutOut.touch();
  if (!res.sheets.length) throw new Error("Nothing could be placed on the board");
  Object.assign(layoutState, { sheets: res.sheets, unplaced: res.unplaced, bed: nest ? res.bed : null, partTp: null });
  $("#sheetTabs").innerHTML = res.sheets.length > 1 ? res.sheets.map((s, i) => `<button>Sheet ${i + 1}</button>`).join("") : "";
  $$("#sheetTabs button").forEach((b, i) => b.onclick = () => showSheet(i));
  showSheet(0);
  if (res.unplaced.length) toast(`${res.unplaced.length} part(s) did not fit the board`, true);
});
$("#l_dl").onclick = () => { const s = layoutState.sheets?.[layoutState.cur]; if (s) openViewer([s]); };
$("#l_dlall").onclick = () => layoutState.sheets && openViewer(layoutState.sheets);

// ── cut shapes ──────────────────────────────────────────────────────────────
let shapeKind = "rect", shapeRes = null;
const shapeOut = resultGuard("#tab-shapes .panel", ["#s_dl", "#s_send"]);
views.shapes = toolpathView("cv_shapes");
segs("#shapeKind", b => { shapeKind = b.dataset.k; $$("#shapeFields [data-for]").forEach(d => d.hidden = d.dataset.for !== shapeKind); genShape(); });
let shapeSeq = 0;
$("#tab-shapes .panel").addEventListener("input", () => { shapeSeq++; });     // answers already on their way are old
const parsePts = () => $("#s_pts").value.split("\n").map(l => l.trim().split(/[\s,;]+/).map(parseFloat)).filter(p => p.length >= 2 && !p.some(isNaN));
const genShape = guard(async function () {
  const common = { feed: num("s_f"), power: num("s_p"), passes: num("s_pa") };
  let res;
  const kind = shapeKind;
  shapeOut.touch(); const at = ++shapeSeq;
  try {
    if (kind === "rect") res = await api("/api/shape/rect", { ...common, width: num("s_w"), height: num("s_h"), x: num("s_x"), y: num("s_y"), corner: num("s_r") });
    else if (kind === "circle") res = await api("/api/shape/circle", { ...common, cx: num("s_cx"), cy: num("s_cy"), diameter: num("s_d") });
    else res = await api("/api/shape/polygon", { ...common, points: parsePts(), closed: chk("s_closed"), radius: num("s_pr") });
  } catch (e) { if (at === shapeSeq) { shapeRes = null; chips($("#st_shapes"), [["⚠", e.message, "warn"]]); } return; }
  if (at !== shapeSeq) return;                        // a newer request is on its way
  $("#s_dl").disabled = $("#s_send").disabled = false;
  shapeRes = res; views.shapes.set(res.toolpath); statChips($("#st_shapes"), res.stats);
});
$("#tab-shapes .panel").addEventListener("input", debounce(genShape, 200));
views.shapes.onClick = (x, y) => {
  if (shapeKind !== "polygon") return;
  const t = $("#s_pts"); t.value = (t.value.trim() ? t.value.trim() + "\n" : "") + `${x.toFixed(2)},${y.toFixed(2)}`; genShape();
};
$("#s_dl").onclick = () => shapeRes && openViewer([shapeRes]);
$("#s_send").onclick = () => shapeRes && sendToLayout([shapeRes]);

// ── engrave ─────────────────────────────────────────────────────────────────
const eng = { id: null, aspect: 1, res: null };
const engOut = resultGuard("#tab-engrave .panel", ["#e_dl", "#e_send"], t => t.id !== "e_aspect");
const engParams = () => ({
  image_id: eng.id, width: num("e_w"), height: num("e_h"), brightness: num("e_b"), contrast: num("e_c"), gamma: num("e_g"),
  pmin: num("e_pmin"), pmax: num("e_pmax"), feed: num("e_f"), spacing: num("e_ls"), passes: num("e_pa"),
  x: num("e_x"), y: num("e_y"), direction: $("#e_dir").value, inverted: chk("e_inv"), bidirectional: chk("e_bi"),
});
async function uploadImage(file) {
  const r = await api("/api/image", { data: await readDataURL(file) });
  return { ...r, name: file.name.replace(/\.[^.]+$/, "") };
}
const engPreview = guard(async () => {
  if (!eng.id) return;
  const r = await api("/api/engrave/preview", engParams());
  $("#e_view").innerHTML = `<img class="heat" src="${r.image}">`;
  chips($("#st_engrave"), [["size", `${r.width_mm} × ${r.height_mm} mm`]]);
});
const engPreviewD = debounce(engPreview, 300);
makeDrop($("#dz_img"), guard(async files => {
  const f = files.find(f => f.type.startsWith("image/")); if (!f) return toast("Not an image", true);
  const r = await uploadImage(f); Object.assign(eng, { id: r.image_id, aspect: r.px_width / r.px_height, name: r.name });
  $("#e_w").value = 100; $("#e_h").value = (100 / eng.aspect).toFixed(2); engOut.touch();
  engPreview();
}));
$("#e_w").addEventListener("input", () => { if (chk("e_aspect") && num("e_w")) $("#e_h").value = (num("e_w") / eng.aspect).toFixed(2); });
$("#e_h").addEventListener("input", () => { if (chk("e_aspect") && num("e_h")) $("#e_w").value = (num("e_h") * eng.aspect).toFixed(2); });
[["e_b", "o_b"], ["e_c", "o_c"], ["e_g", "o_g"]].forEach(([a, o]) => $("#" + a).addEventListener("input", () => $("#" + o).textContent = $("#" + a).value));
$("#tab-engrave .panel").addEventListener("input", e => { if (!["e_ls", "e_pa", "e_f", "e_x", "e_y", "e_dir", "e_bi"].includes(e.target.id)) engPreviewD(); });
$("#e_go").onclick = guard(async () => {
  if (!eng.id) return toast("Load an image first", true);
  $("#e_go").textContent = "Generating…"; $("#e_go").disabled = true;
  try {
    eng.res = await engOut.run(() => api("/api/engrave/generate", engParams())); eng.res.name = `${eng.name}_${eng.res.name}`;
    statChips($("#st_engrave"), eng.res.stats);
  } finally { $("#e_go").textContent = "Generate G-code"; $("#e_go").disabled = false; }
});
$("#e_dl").onclick = () => eng.res && openViewer([eng.res]);
$("#e_send").onclick = () => eng.res && sendToLayout([eng.res]);

// ── vectorize ───────────────────────────────────────────────────────────────
const vec = { id: null, svg: null, name: "image" };
const svgs = []; let svgSel = 0, svgResults = [];
const traceOut = resultGuard("#tab-vector .panel", ["#v_dl", "#v_use"], t => /^v_/.test(t.id));
const svgOut = resultGuard("#tab-vector .panel", ["#g_send"], t => /^g_/.test(t.id));
views.vec = toolpathView("cv_vec");
const showVec = mode => { $("#v_view").hidden = mode !== "img"; $("#cv_vec").hidden = mode !== "cv"; if (mode === "cv") views.vec.resize(); };
const svgURL = t => "data:image/svg+xml;charset=utf-8," + encodeURIComponent(t);
let traceSeq = 0;
const trace = guard(async () => {
  if (!vec.id) return;
  const at = ++traceSeq;
  const r = await api("/api/vectorize/image", { image_id: vec.id, threshold: num("v_t"), detail: num("v_d"), blur: num("v_bl"), min_area: num("v_ma"), holes: chk("v_holes"), invert: chk("v_inv") });
  if (at !== traceSeq) return;                        // a newer request is on its way
  vec.svg = r.svg; showVec("img"); $("#v_view").innerHTML = `<img src="${svgURL(r.svg)}">`;
  $("#v_dl").disabled = $("#v_use").disabled = false;
  chips($("#st_vec"), [["paths", (r.svg.match(/<path/g) || []).length]]);
});
const traceD = debounce(trace, 300);
makeDrop($("#dz_vimg"), guard(async files => {
  const f = files.find(f => f.type.startsWith("image/")); if (!f) return toast("Not an image", true);
  const r = await uploadImage(f); vec.id = r.image_id; vec.name = r.name; traceOut.touch(); trace();
}));
[["v_t", "o_vt"], ["v_d", "o_vd"]].forEach(([a, o]) => $("#" + a).addEventListener("input", () => $("#" + o).textContent = $("#" + a).value));
["v_t", "v_d", "v_bl", "v_ma", "v_holes", "v_inv"].forEach(id => $("#" + id).addEventListener("input", () => { traceSeq++; traceD(); }));
$("#v_dl").onclick = () => vec.svg && download(vec.name + ".svg", vec.svg, "image/svg+xml");
const addSvgs = guard(async files => {
  for (const f of files) if (/\.svg$/i.test(f.name)) svgs.push({ name: f.name, text: f.text_ ?? await readText(f) });
  svgOut.touch(); renderSvgs();
});
$("#v_use").onclick = () => { svgs.push({ name: vec.name + ".svg", text: vec.svg }); svgOut.touch(); renderSvgs(); toast("Added to SVG → G-code list"); };
makeDrop($("#dz_svg"), addSvgs);
function renderSvgs() {
  $("#svgList").innerHTML = svgs.map((s, i) => `<div class="item ${i === svgSel ? "sel" : ""}" data-i="${i}"><span class="nm">${s.name}</span><button data-rm="${i}">✕</button></div>`).join("");
  $("#svgList").onclick = e => {
    const i = +(e.target.dataset.rm ?? -1);
    if (i >= 0) { svgs.splice(i, 1); svgSel = 0; svgResults = []; svgOut.touch(); }
    else if (e.target.closest(".item")) { svgSel = +e.target.closest(".item").dataset.i; showSvgResult(); }
    renderSvgs();
  };
}
function showSvgResult() {
  const r = svgResults[svgSel];
  if (!r) { if (svgs[svgSel]) { showVec("img"); $("#v_view").innerHTML = `<img src="${svgURL(svgs[svgSel].text)}">`; } return; }
  showVec("cv"); views.vec.set(r.toolpath); statChips($("#st_vec"), r.stats);
}
$("#g_go").onclick = () => {
  if (!svgs.length) return toast("Add SVG files first", true);
  openViewer(convertSvgs());
};
const convertSvgs = guard(async () => {
  const r = await svgOut.run(() => api("/api/svg/gcode", { files: svgs, width: num("g_w"), height: num("g_h"), passes: num("g_pa"), power: num("g_p"), feed: num("g_f"), bezier_points: num("g_bz"), flip_y: chk("g_flip"), optimize: chk("g_opt") }));
  svgResults = r.files; showSvgResult();
  toast(`${r.files.length} G-code file(s) created`);
  return r.files;
});
$("#g_send").onclick = () => svgResults.length && sendToLayout(svgResults);

// ── minis maker ─────────────────────────────────────────────────────────────
const minis = []; let miniSel = 0, miniRes = null;
const miniOut = resultGuard("#tab-minis .panel", ["#m_dl", "#m_send"]);
const miniGeom = () => ({ height: num("m_h"), offset: num("m_off"), threshold: num("m_thr"), thickness: num("m_th"), tab_w: num("m_tw"), tab_len: num("m_tl"), base_d: num("m_bd"), clearance: num("m_cl") });
const miniPreview = guard(async () => {
  const m = minis[miniSel]; if (!m) return;
  let r;
  try { r = await api("/api/minis/preview", { ...miniGeom(), image_id: m.id }); }
  catch (e) { chips($("#st_minis"), [["⚠", e.message, "warn"]]); return; }
  $("#m_view").innerHTML = `<img src="${r.image}">`;
  chips($("#st_minis"), [["plate", `${r.plate[0]} × ${r.plate[1]} mm`], ...r.warnings.map(w => ["⚠", w, "warn"])]);
});
const miniPreviewD = debounce(miniPreview, 250);
function renderMinis() {
  $("#miniList").innerHTML = minis.map((m, i) => `<div class="item ${i === miniSel ? "sel" : ""}" data-i="${i}"><span class="nm">${m.name}</span><button data-rm="${i}">✕</button></div>`).join("");
  $("#miniList").onclick = e => {
    const i = +(e.target.dataset.rm ?? -1);
    if (i >= 0) { minis.splice(i, 1); miniSel = 0; miniOut.touch(); if (!minis.length) $("#m_view").innerHTML = `<span class="empty">Drop a figure to see the cut outline and the base</span>`; }
    else if (e.target.closest(".item")) miniSel = +e.target.closest(".item").dataset.i; else return;
    renderMinis(); miniPreview();
  };
}
makeDrop($("#dz_minis"), guard(async files => {
  const imgs = files.filter(f => f.type.startsWith("image/")); if (!imgs.length) return toast("Not an image", true);
  for (const f of imgs) { const r = await uploadImage(f); minis.push({ id: r.image_id, name: r.name }); }
  miniSel = minis.length - imgs.length; miniOut.touch(); renderMinis(); miniPreview();
}));
$("#tab-minis .panel").addEventListener("input", e => { if (["m_h", "m_off", "m_thr", "m_th", "m_tw", "m_tl", "m_bd", "m_cl"].includes(e.target.id)) miniPreviewD(); });
$("#m_go").onclick = guard(async () => {
  if (!minis.length) return toast("Add figure images first", true);
  $("#m_go").textContent = "Generating…"; $("#m_go").disabled = true;
  try {
    const r = await miniOut.run(() => api("/api/minis/generate", { ...miniGeom(), images: minis.map(m => ({ image_id: m.id, name: m.name })),
      pmin: num("m_pmin"), pmax: num("m_pmax"), e_feed: num("m_ef"), spacing: num("m_ls"), e_passes: num("m_epa"),
      feed: num("m_cf"), power: num("m_cp"), passes: num("m_cpa") }));
    miniRes = r.files;
    toast(`${minis.length} mini(s) generated: ${r.files.length} G-code files`);
    r.warnings.forEach(w => toast(w, true));
  } finally { $("#m_go").textContent = "Generate G-code"; $("#m_go").disabled = false; }
});
$("#m_dl").onclick = () => miniRes && openViewer(miniRes);
$("#m_send").onclick = () => miniRes && sendToLayout(miniRes);

// ── box maker ───────────────────────────────────────────────────────────────
const boxImgs = {}; let boxRes = null, boxSheets = [], boxSel = 0, boxMode = "3d";
let boxViewer = null, boxSeq = 0;
const boxOut = resultGuard("#tab-box .panel", ["#bx_dl", "#bx_send"]);
function boxShow3d(mesh) { const first = !boxViewer; boxViewer = boxViewer || new Viewer3D($("#bx_3d")); if (mesh) boxViewer.set(mesh, !first); else boxViewer.draw(); }
function boxApplyMode() {
  $("#bx_3d").style.display = boxMode === "3d" ? "" : "none"; $("#bx_flat").style.display = boxMode === "flat" ? "" : "none";
  if (boxMode === "3d") boxShow3d(); else showBox();
}
segs("#bx_mode", b => { boxMode = b.dataset.v; boxApplyMode(); });
const boxParams = () => ({ width: num("bx_w"), depth: num("bx_d"), height: num("bx_h"), thickness: num("bx_t"), kerf: num("bx_k"), finger: num("bx_f"),
  lid: $("#bx_lid").value, sheet_width: num("bx_sw"), sheet_height: num("bx_sh"),
  faces: Object.fromEntries($$("#bx_faces .bx-face").filter(r => boxImgs[r.dataset.face]).map(r =>
    [r.dataset.face, { image_id: boxImgs[r.dataset.face], scale: (parseFloat($(".bx-scale", r).value) || 100) / 100, rot: +$(".bx-rot", r).value }])) });
function showBox() {
  if (!boxSheets.length) return;
  boxSel = Math.min(boxSel, boxSheets.length - 1);
  $("#bx_flat").innerHTML = `<img src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(boxSheets[boxSel])}">`;
  const nav = $("#bx_nav"); nav.hidden = boxSheets.length < 2 || boxMode !== "flat";
  nav.innerHTML = boxSheets.map((_, i) => `<button class="${i === boxSel ? "on" : ""}" data-s="${i}">Sheet ${i + 1}</button>`).join("");
  nav.onclick = e => { if (e.target.dataset.s) { boxSel = +e.target.dataset.s; showBox(); } };
}
const boxPreview = guard(async () => {
  let r;
  const at = ++boxSeq;
  try { r = await api("/api/box/preview", boxParams()); }
  catch (e) { if (at === boxSeq) chips($("#st_box"), [["⚠", e.message, "warn"]]); return; }
  if (at !== boxSeq) return;                          // a newer request is on its way
  boxSheets = r.sheets; boxShow3d(r.mesh); showBox();
  chips($("#st_box"), [["outside", r.outside.map(v => +v.toFixed(2)).join(" × ") + " mm" + (r.lid_adds ? ` (lid adds ${r.lid_adds})` : "")],
    ["sheets", boxSheets.length], ...r.warnings.map(w => ["⚠", w, "warn"])]);
});
const boxPreviewD = debounce(boxPreview, 300);
$$("#bx_faces .bx-face").forEach(row => {
  const face = row.dataset.face;
  makeDrop($(".bx-drop", row), guard(async files => {
    const f = files.find(f => f.type.startsWith("image/")); if (!f) return toast("Not an image", true);
    const r = await uploadImage(f); boxImgs[face] = r.image_id; $(".bx-name", row).textContent = f.name; boxOut.touch(); boxPreview();
  }));
  $(".bx-rm", row).onclick = () => { delete boxImgs[face]; $(".bx-name", row).textContent = "drop image…"; boxOut.touch(); boxPreview(); };
});
$("#tab-box .panel").addEventListener("input", e => {
  const id = e.target.id || "";
  const geom = /^bx_(w|d|h|t|k|f|lid|sw|sh)$/.test(id);
  if (geom || e.target.classList.contains("bx-scale") || e.target.classList.contains("bx-rot")) boxPreviewD();
});
$("#bx_go").onclick = guard(async () => {
  $("#bx_go").textContent = "Generating…"; $("#bx_go").disabled = true;
  try {
    const r = await boxOut.run(() => api("/api/box/generate", { ...boxParams(), pmin: num("bx_pmin"), pmax: num("bx_pmax"), e_feed: num("bx_ef"), spacing: num("bx_ls"), e_passes: num("bx_epa"),
      power: num("bx_cp"), feed: num("bx_cf"), passes: num("bx_cpa") }));
    boxRes = r.files; boxSheets = r.sheets; showBox();
    toast(`Box generated: ${r.files.length} G-code file(s)`);
  } finally { $("#bx_go").textContent = "Generate G-code"; $("#bx_go").disabled = false; }
});
$("#bx_dl").onclick = () => boxRes && openViewer(boxRes);
$("#bx_send").onclick = () => boxRes && sendToLayout(boxRes);
setTimeout(boxPreview, 0);

// ── 3D sliceform ────────────────────────────────────────────────────────────
let slModel = null, slRes = null, slView = "3d", slSheet = 0, slViewer = null;
const slOut = resultGuard("#tab-slice .panel", ["#sl_dl", "#sl_send"]);
makeDrop($("#dz_slice"), guard(async files => {
  const f = files.find(f => /\.(stl|obj)$/i.test(f.name)); if (!f) return toast("Use an .stl or .obj file", true);
  slModel = { name: f.name, data: await readDataURL(f) }; $("#sl_name").textContent = "Model: " + f.name; slOut.touch();
}));
function showSlice() {
  if (!slRes) return;
  $("#sl_3d").style.display = slView === "3d" ? "" : "none"; $("#sl_view").style.display = slView === "3d" ? "none" : "";
  if (slView === "3d") { slViewer = slViewer || new Viewer3D($("#sl_3d")); if (!slRes.shown) { slViewer.set(slRes.mesh); slRes.shown = true; } else slViewer.draw(); $("#sl_nav")?.remove(); return; }
  const svgs = { assembly: [slRes.assembly], sheet: slRes.sheets, pieces: [slRes.pieces_svg], test: [slRes.slot_test] }[slView];
  slSheet = Math.min(slSheet, svgs.length - 1);
  const nav = slView === "sheet" && svgs.length > 1 ? svgs.map((_, i) => `<button class="${i === slSheet ? "on" : ""}" data-s="${i}">${i + 1}</button>`).join("") : "";
  $("#sl_view").innerHTML = `<img src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(svgs[slSheet])}">`;
  $("#sl_nav")?.remove();
  if (nav) { const d = document.createElement("div"); d.id = "sl_nav"; d.className = "seg"; d.innerHTML = nav; $("#sl_seg").after(d);
    d.onclick = e => { if (e.target.dataset.s) { slSheet = +e.target.dataset.s; showSlice(); } }; }
}
segs("#sl_seg", b => { slView = b.dataset.v; slSheet = 0; showSlice(); });
$("#sl_go").onclick = guard(async () => {
  if (!slModel) return toast("Drop a 3D model first", true);
  $("#sl_go").textContent = "Generating…"; $("#sl_go").disabled = true;
  try {
    const r = await slOut.run(() => api("/api/sliceform/generate", { name: slModel.name, data: slModel.data,
      size: num("sl_size"), size_axis: $("#sl_axis").value, pitch: num("sl_pitch"), thickness: num("sl_th"), kerf: num("sl_kerf"),
      slot_adjust: num("sl_adj"), sheet_width: num("sl_sw"), sheet_height: num("sl_sh"), spacing: num("sl_gap"), fragile_action: $("#sl_frag").value,
      e_power: num("sl_ep"), e_feed: num("sl_ef"), e_passes: num("sl_epa"), c_power: num("sl_cp"), c_feed: num("sl_cf"), c_passes: num("sl_cpa") }));
    slRes = r; showSlice();
    const mins = r.cut_length * num("sl_cpa") / num("sl_cf");
    chips($("#st_slice"), [["pieces", `${r.pieces.length} on ${r.sheet_count} sheet(s)`], ["slot", `${r.slot_width} mm drawn (${r.slot_after} after cut)`],
      ["cut", `~${Math.round(mins)} min`], ...r.warnings.map(w => ["⚠", w, "warn"])]);
    toast(`${r.pieces.length} pieces, ${r.files.length} G-code files`);
  } finally { $("#sl_go").textContent = "Generate"; $("#sl_go").disabled = false; }
});
$("#sl_dl").onclick = () => slRes && openViewer(slRes.files);
$("#sl_send").onclick = () => slRes && sendToLayout(slRes.files);

// ── tools ───────────────────────────────────────────────────────────────────
const mods = []; let modSel = 0;
views.tools = toolpathView("cv_tools");
makeDrop($("#dz_mod"), guard(async files => {
  const gc = files.filter(f => GC_EXT.test(f.name)), list = [];
  for (const f of gc) list.push({ name: fileName(f), text: await readText(f) });
  const r = await api("/api/gcode/analyze", { files: list });
  r.files.forEach((x, i) => mods.push({ ...list[i], info: x })); renderMods(); showMod();
}));
function renderMods() {
  $("#modList").innerHTML = mods.map((m, i) => `<div class="item ${i === modSel ? "sel" : ""}" data-i="${i}"><span class="nm">${m.name}</span><button data-rm="${i}">✕</button></div>`).join("");
  $("#modList").onclick = e => {
    const i = +(e.target.dataset.rm ?? -1);
    if (i >= 0) { mods.splice(i, 1); modSel = 0; } else if (e.target.closest(".item")) modSel = +e.target.closest(".item").dataset.i;
    renderMods(); showMod();
  };
}
function modWarnings({ info }) {
  const feed = num("t_f"), top = Math.round(info.max_s * (num("t_m") ?? 1)), max = num("t_smax") ?? 1000, out = [];
  if (feed !== null && info.feeds.length > 1) out.push(`Set feed F ${feed} replaces ${info.feeds.length} speeds (${info.feeds.join(", ")}), cuts included. Leave it blank to keep them`);
  if (top > max) out.push(`Power limited to S${max}: it would have reached S${top}`);
  return out;
}
function modChips() {
  const m = mods[modSel]; if (!m) return;
  statChips($("#st_tools"), m.info, mods.flatMap(x => modWarnings(x).map(w => ["⚠", mods.length > 1 ? `${x.name}: ${w}` : w, "warn"])));
}
["#t_f", "#t_m", "#t_smax"].forEach(s => $(s).addEventListener("input", modChips));
function showMod() { const m = mods[modSel]; if (!m) return; views.tools.set(m.info.toolpath); modChips(); }
$("#t_go").onclick = () => {
  if (!mods.length) return toast("Add files first", true);
  const warnings = mods.map(modWarnings);
  openViewer(api("/api/gcode/modify", { files: mods, feed: num("t_f"), power_mult: num("t_m"), max_s: num("t_smax") })
    .then(r => r.files.map((f, i) => ({ ...f, warnings: warnings[i] }))));
};

// ── boot ────────────────────────────────────────────────────────────────────
renderParts(); badge(); genShape();

// ── machine & material quick setup (MaterialDB.csv) ─────────────────────────
// Power in the DB is a percentage; it is scaled by the controller's max S. Every field it fills stays editable.
let MAT = [];
const matCards = [];
const gMat = { model: localStorage.getItem("sc.model") || "Longer RAY5 5W", material: localStorage.getItem("sc.material") || "plywood", smax: +localStorage.getItem("sc.smax") || 1000 };
const lc = s => (s || "").toLowerCase();
const fire = id => $("#" + id).dispatchEvent(new Event("input", { bubbles: true }));
const setVal = (id, v) => { $("#" + id).value = v; fire(id); };

function makeMatCard(host, cfg) {
  host.className = "mat";
  host.innerHTML = `<h3>Quick setup · your engraver</h3>
    <input class="m-search" type="text" placeholder="🔍 Search your engraver model…">
    <select class="m-model"></select>
    <select class="m-action" hidden><option>Engrave</option><option>Cut</option></select>
    ${cfg.fixed ? "" : `<div class="seg m-seg"><button data-a="Cut">✂ Cut</button><button data-a="Engrave">◐ Engrave</button></div>`}
    <label>Controller max S<input class="m-smax" type="number" min="1" value="${gMat.smax}" title="GRBL: \$30 (usually 1000)"></label>
    <select class="m-material"></select>
    <select class="m-setting"></select>
    <div class="m-note muted">Pick a model to fill power, speed and passes automatically. You can still edit every value below.</div>`;
  const q = s => $(s, host), card = { host, refresh };
  q(".m-action").value = cfg.action;
  const syncSeg = () => $$(".m-seg button", host).forEach(b => b.classList.toggle("on", b.dataset.a === q(".m-action").value));
  $$(".m-seg button", host).forEach(b => b.onclick = () => { q(".m-action").value = b.dataset.a; syncSeg(); refresh(true); });
  syncSeg();
  const opts = (sel, first, list) => { sel.innerHTML = `<option value="">${first}</option>` + list.map(([v, l]) => `<option value="${v}">${l}</option>`).join(""); };
  const rows = () => MAT.filter(r => r.model === gMat.model && r.action === q(".m-action").value);

  function refresh(actionChanged) {
    if (actionChanged === true) card.thick = card.list?.[+q(".m-setting").value]?.thickness ?? card.thick;
    const terms = lc(q(".m-search").value).split(/\s+/).filter(Boolean);
    const models = [...new Set(MAT.map(r => r.model))].sort((a, b) => a.localeCompare(b))
      .filter(m => terms.every(t => lc(m).includes(t)));
    opts(q(".m-model"), models.length ? `— ${models.length} model${models.length > 1 ? "s" : ""} —` : "No model matches", models.map(m => [m, m]));
    q(".m-model").value = models.includes(gMat.model) ? gMat.model : "";
    const mats = new Map();
    rows().forEach(r => { if (!mats.has(lc(r.material))) mats.set(lc(r.material), r.material); });
    const list = [...mats].sort((a, b) => a[1].localeCompare(b[1])).map(([k, l]) => [k, l]);
    const prev = gMat.material;                       // material is shared by all panels
    opts(q(".m-material"), gMat.model ? (list.length ? "— material —" : `No ${q(".m-action").value} presets for this model`) : "— choose a model first —", list);
    if (mats.has(prev)) q(".m-material").value = prev;
    q(".m-material").disabled = !list.length;
    settings();
  }
  function settings() {
    const m = q(".m-material").value, list = rows().filter(r => lc(r.material) === m);
    opts(q(".m-setting"), m ? "— thickness / setting —" : "— choose a material first —",
      list.map((r, i) => [i, `${r.thickness || "any thickness"} · ${r.power}% · ${r.speed} mm/min · ${r.cycles}×`]));
    q(".m-setting").disabled = !list.length;
    card.list = list;
    if (list.length) {
      const same = list.findIndex(r => r.thickness === card.thick);       // keep the same thickness when toggling Cut/Engrave
      q(".m-setting").value = String(same >= 0 ? same : 0); apply();
    }
  }
  function apply() {
    const r = card.list?.[+q(".m-setting").value];
    if (!r || q(".m-setting").value === "") return;
    const S = Math.round(r.power * gMat.smax / 100);
    cfg.apply({ S, feed: r.speed, passes: r.cycles });
    q(".m-note").innerHTML = `<b>${r.material}${r.thickness ? " " + r.thickness : ""}</b> → <b>${r.power}%</b> (S${S}) · F${r.speed} · ${r.cycles} pass${r.cycles > 1 ? "es" : ""}` +
      (r.remarks ? `<br>${r.remarks}` : "") + `<br>Applied. Edit the values below to fine-tune.`;
  }
  q(".m-search").addEventListener("input", () => refresh());
  q(".m-model").addEventListener("change", e => { gMat.model = e.target.value; localStorage.setItem("sc.model", gMat.model); matCards.forEach(c => c.refresh()); });

  q(".m-material").addEventListener("change", e => {
    gMat.material = e.target.value; localStorage.setItem("sc.material", gMat.material);
    matCards.forEach(c => c.refresh());               // every panel re-applies its own Cut/Engrave preset
  });
  q(".m-setting").addEventListener("change", () => { card.thick = card.list?.[+q(".m-setting").value]?.thickness; apply(); });
  q(".m-smax").addEventListener("input", e => {
    gMat.smax = Math.max(1, +e.target.value || 1000); localStorage.setItem("sc.smax", gMat.smax);
    matCards.forEach(c => { c.host.querySelector(".m-smax").value = gMat.smax; });
    apply();
  });
  matCards.push(card);
  return card;
}
makeMatCard($("#mat_engrave"), { action: "Engrave", fixed: true, apply: ({ S, feed, passes }) => { setVal("e_pmin", 0); setVal("e_pmax", S); setVal("e_f", feed); setVal("e_pa", passes); } });
makeMatCard($("#mat_shapes"), { action: "Cut", apply: ({ S, feed, passes }) => { setVal("s_p", S); setVal("s_f", feed); setVal("s_pa", passes); } });
makeMatCard($("#mat_minis_e"), { action: "Engrave", fixed: true, apply: ({ S, feed, passes }) => { setVal("m_pmin", 0); setVal("m_pmax", S); setVal("m_ef", feed); setVal("m_epa", passes); } });
makeMatCard($("#mat_sl_e"), { action: "Engrave", fixed: true, apply: ({ S, feed, passes }) => { setVal("sl_ep", S); setVal("sl_ef", feed); setVal("sl_epa", passes); } });
makeMatCard($("#mat_sl_c"), { action: "Cut", fixed: true, apply: ({ S, feed, passes }) => { setVal("sl_cp", S); setVal("sl_cf", feed); setVal("sl_cpa", passes); } });
makeMatCard($("#mat_bx_e"), { action: "Engrave", fixed: true, apply: ({ S, feed, passes }) => { setVal("bx_pmin", 0); setVal("bx_pmax", S); setVal("bx_ef", feed); setVal("bx_epa", passes); } });
makeMatCard($("#mat_bx_c"), { action: "Cut", fixed: true, apply: ({ S, feed, passes }) => { setVal("bx_cp", S); setVal("bx_cf", feed); setVal("bx_cpa", passes); } });
makeMatCard($("#mat_minis_c"), { action: "Cut", fixed: true, apply: ({ S, feed, passes }) => { setVal("m_cp", S); setVal("m_cf", feed); setVal("m_cpa", passes); } });
makeMatCard($("#mat_svg"), { action: "Cut", apply: ({ S, feed, passes }) => { setVal("g_p", S); setVal("g_f", feed); setVal("g_pa", passes); } });
(async function loadMaterials(tries = 0) {
  try {
    if (window.scOnline) { matCards.forEach(c => { c.host.hidden = true; }); return; }   // no MaterialDB.csv online
    const ctl = new AbortController(), t = setTimeout(() => ctl.abort(), 4000);   // a stalled socket must not block the UI
    const r = await fetch("/api/materials", { signal: ctl.signal }); clearTimeout(t);
    const rows = await r.json();
    if (rows.error) throw new Error(rows.error);
    MAT = rows;
    matCards.forEach(c => { c.host.hidden = !MAT.length; c.refresh(); });      // presets are optional
  } catch (e) {
    if (tries < 5) return setTimeout(() => loadMaterials(tries + 1), 300 * (tries + 1));
    toast("Could not load MaterialDB.csv: " + e.message, true);
  }
})();
