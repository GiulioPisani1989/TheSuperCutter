// Runs the Python package in the browser (Pyodide). It calls the same functions as the local server.
const V = "__V__", CDN = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/";
// What each group downloads, and its unpacked size in bytes for the progress bar.
const GROUPS = {
  core: { packages: ["numpy", "pillow", "shapely"], files: ["app.zip"], bytes: 17161601 },
  scipy: { packages: ["scipy"], bytes: 14029750 },
  cv2: { packages: ["opencv-python"], bytes: 10675764 },
  svg: { packages: ["svgwrite"], files: ["svgpathtools.whl"], bytes: 135468 },
  mesh: { files: ["trimesh.whl"], bytes: 761788 },
};
const needs = (path, body) => {
  if (path === "/api/engrave/generate") return ["scipy"];
  if (path === "/api/box/generate") return Object.keys(body.faces || {}).length ? ["scipy"] : [];
  if (path === "/api/minis/preview") return ["cv2"];
  if (path === "/api/minis/generate") return ["cv2", "scipy"];
  if (path.startsWith("/api/vectorize/") || path.startsWith("/api/svg/")) return ["cv2", "scipy", "svg"];
  if (path.startsWith("/api/sliceform/")) return ["scipy", "mesh"];
  return [];
};

let done = 0, total = 0, py, call;
const report = () => postMessage({ progress: { done: Math.min(done, total), total } });
const realFetch = self.fetch.bind(self);
self.fetch = async (...a) => {                         // counts the bytes of every download
  const r = await realFetch(...a);
  if (!r.ok || !r.body) return r;
  const count = new TransformStream({ transform(chunk, c) { done += chunk.byteLength; report(); c.enqueue(chunk); } });
  return new Response(r.body.pipeThrough(count), { status: r.status, statusText: r.statusText, headers: r.headers });
};

const loaded = {};
function load(name) {
  return loaded[name] ||= (async () => {
    const g = GROUPS[name];
    total += g.bytes; report();
    if (name === "core") {
      const { loadPyodide } = await import(CDN + "pyodide.mjs");
      py = await loadPyodide({ indexURL: CDN });
    }
    if (g.packages) {
      const got = await py.loadPackage(g.packages, { messageCallback() {}, errorCallback: console.error });
      if (got.length < g.packages.length) throw new Error("A library did not download");
    }
    for (const f of g.files || []) {
      const r = await fetch(`${f}?v=${V}`);
      if (!r.ok) throw new Error(`${f}: ${r.status}`);
      py.unpackArchive(await r.arrayBuffer(), "zip", { extractDir: "/home/pyodide" });
    }
    py.runPython("import importlib; importlib.invalidate_caches()");
    if (name === "core") call = py.runPython(`
import json, traceback
from supercutter.server import ROUTES

def _call(path, body):
    try:
        return json.dumps({"ok": ROUTES[path](json.loads(body))})
    except Exception as exc:
        traceback.print_exc()
        return json.dumps({"error": str(exc) or exc.__class__.__name__})
_call`);
  })().catch(e => { delete loaded[name]; total -= GROUPS[name].bytes; throw e; });
}

let queue = load("core").then(() => postMessage({ ready: true }), e => { postMessage({ failed: String(e.message || e) }); throw e; });
queue.catch(() => {});
onmessage = ({ data: { id, path, body } }) => {
  queue = queue.then(async () => {
    try {
      const groups = needs(path, JSON.parse(body)).filter(g => !loaded[g]);
      if (groups.length) {
        done = total = 0;
        try { await Promise.all(groups.map(load)); } finally { postMessage({ ready: true }); }
      }
      postMessage({ id, result: call(path, body) });
    } catch (e) { postMessage({ id, result: JSON.stringify({ error: `Could not run this in the browser: ${e.message || e}` }) }); }
  });
  queue.catch(() => {});
};
