"""Local HTTP server: serves the HTML GUI and a small JSON API. Standard library only."""
from __future__ import annotations

import base64
import gzip
import importlib
import json
import mimetypes
import re
import socket
import threading
import traceback
import uuid
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import boxes, engrave, gcode, layout, materials, shapes


class _Lazy:
    """Module imported at first use: cv2, trimesh and svgpathtools are heavy, and big downloads online."""

    def __init__(self, name):
        self._name = name

    def __getattr__(self, attr):
        return getattr(importlib.import_module(f"{__package__}.{self._name}"), attr)


minis, sliceform, vectorize = _Lazy("minis"), _Lazy("sliceform"), _Lazy("vectorize")

WEB = Path(__file__).parent / "web"
MAX_BODY = 400 * 1024 * 1024

_images: "OrderedDict[str, bytes]" = OrderedDict()
_lock = threading.Lock()


# ── helpers ──────────────────────────────────────────────────────────────────

def f(d, k, default=None, lo=None, hi=None):
    v = d.get(k, default)
    if v in ("", None):
        return default
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"'{k}' must be a number")
    if lo is not None and v < lo:
        raise ValueError(f"'{k}' must be ≥ {lo}")
    if hi is not None and v > hi:
        raise ValueError(f"'{k}' must be ≤ {hi}")
    return v


def i(d, k, default=None, lo=None, hi=None):
    v = f(d, k, default, lo, hi)
    return None if v is None else int(round(v))


def result(text: str, name: str, extra=None) -> dict:
    a = gcode.analyze(text)
    out = {"name": name, "gcode": text, "stats": {k: a[k] for k in
           ("width", "height", "cut_length", "travel_length", "minutes", "lines", "warnings")},
           "bbox": a["bbox"], "toolpath": gcode.toolpath(text)}
    if extra:
        out.update(extra)
    return out


def image_bytes(d) -> bytes:
    with _lock:
        data = _images.get(d.get("image_id"))
    if data is None:
        raise ValueError("Image not found; load it again")
    return data


# ── endpoints ────────────────────────────────────────────────────────────────

def api_image(d):
    raw = base64.b64decode(d["data"].split(",", 1)[-1])
    from PIL import Image
    import io
    with Image.open(io.BytesIO(raw)) as im:
        w, h = im.size
    iid = uuid.uuid4().hex
    with _lock:
        _images[iid] = raw
        while len(_images) > 24:
            _images.popitem(last=False)
    return {"image_id": iid, "px_width": w, "px_height": h}


def api_rect(d):
    w, h, x, y, r = f(d, "width", 10), f(d, "height", 10), f(d, "x", 0), f(d, "y", 0), f(d, "corner", 0, 0)
    t = shapes.rectangle(w, h, x, y, r, i(d, "passes", 1, 1, 50), f(d, "feed", 65, 1), f(d, "power", 1000, 0))
    return result(t, f"rect_{gcode.fmt(w)}x{gcode.fmt(h)}.nc")


def api_circle(d):
    dia = f(d, "diameter", 10)
    t = shapes.circle(f(d, "cx", 10), f(d, "cy", 10), dia, i(d, "passes", 1, 1, 50),
                      f(d, "feed", 65, 1), f(d, "power", 1000, 0))
    return result(t, f"circle_D{gcode.fmt(dia)}.nc")


def api_polygon(d):
    pts = [(float(p[0]), float(p[1])) for p in d.get("points", [])]
    t = shapes.polygon(pts, bool(d.get("closed")), f(d, "radius", 0, 0), i(d, "passes", 1, 1, 50),
                       f(d, "feed", 65, 1), f(d, "power", 1000, 0))
    return result(t, f"polygon_{len(pts)}pts.nc")


def _engrave_gray(d):
    return engrave.load_gray(
        image_bytes(d), f(d, "width", 100, 0.1), f(d, "height"),
        f(d, "brightness", 100, 0, 400) / 100, f(d, "contrast", 100, 0, 400) / 100,
        f(d, "gamma", 1.0, 0.1, 5), dpi=300)


def api_engrave_preview(d):
    gray = _engrave_gray(d)
    pmin, pmax = f(d, "pmin", 0), f(d, "pmax", 190)
    inv = bool(d.get("inverted"))
    return {"image": engrave.heatmap_png(gray, pmin, pmax, inv),
            "width_mm": round(gray.shape[1] * 25.4 / 300, 2), "height_mm": round(gray.shape[0] * 25.4 / 300, 2)}


def api_engrave(d):
    gray = _engrave_gray(d)
    text = engrave.generate(
        gray, dpi=300, passes=i(d, "passes", 1, 1, 20), direction=d.get("direction", "horizontal"),
        x_offset=f(d, "x", 0), y_offset=f(d, "y", 0), feed=f(d, "feed", 2200, 1),
        pmin=f(d, "pmin", 0), pmax=f(d, "pmax", 190), spacing=f(d, "spacing", 0.2, 0.02, 5),
        inverted=bool(d.get("inverted")), subsample=i(d, "subsample", 1, 1, 8),
        bidirectional=bool(d.get("bidirectional", True)))
    a = gcode.analyze(text)
    return {"name": f"engrave_{gcode.fmt(a['width'])}x{gcode.fmt(a['height'])}.nc", "gcode": text,
            "stats": {k: a[k] for k in ("width", "height", "cut_length", "travel_length", "minutes",
                                         "lines", "warnings")}, "bbox": a["bbox"]}


def api_vectorize_image(d):
    svg = vectorize.image_to_svg(
        image_bytes(d), i(d, "threshold", 128, 0, 255), i(d, "blur", 3, 1, 51), f(d, "scale", 1, 0.01),
        f(d, "detail", 0.3, 0, 1), f(d, "min_area", 20, 0), f(d, "stroke", 1, 0.01),
        bool(d.get("holes", True)), bool(d.get("invert")))
    return {"name": "vector.svg", "svg": svg}


def api_svg_gcode(d):
    out = []
    for fl in d.get("files", []):
        t = vectorize.svg_to_gcode(
            fl["text"], f(d, "width", 100, 0.1), f(d, "height"), f(d, "power", 1000, 0),
            f(d, "feed", 1900, 1), i(d, "bezier_points", 20, 2, 500), bool(d.get("flip_y", True)),
            bool(d.get("optimize", True)), i(d, "passes", 1, 1, 50))
        out.append(result(t, fl["name"].rsplit(".", 1)[0] + ".nc"))
    return {"files": out}


def api_analyze(d):
    out = []
    for fl in d.get("files", []):
        a = gcode.analyze(fl["text"])
        feeds, max_s = gcode.feeds_and_max_s(fl["text"])
        out.append({"name": fl["name"], "feeds": feeds, "max_s": max_s, **{k: a[k] for k in ("bbox", "width", "height", "cut_length",
                                                               "minutes", "lines", "warnings")},
                    "toolpath": gcode.toolpath(fl["text"], 40_000)})
    return {"files": out}


def _with_paths(res, limit=250_000):
    for s in res["sheets"]:
        s["toolpath"] = gcode.toolpath(s["gcode"], limit)
        a = gcode.analyze(s["gcode"])
        s["stats"] = {k: a[k] for k in ("cut_length", "travel_length", "minutes", "lines", "warnings")}
    return res


def api_concat(d):
    res = layout.concatenate(
        d["files"], f(d, "start_x", 0), f(d, "start_y", 0), f(d, "step_x", 0), f(d, "step_y", 0),
        d.get("auto_step") or None, f(d, "gap", 5, 0))
    return _with_paths(res)


def api_nest(d):
    res = layout.nest(d["files"], f(d, "bed_w", 300, 1), f(d, "bed_h", 200, 1), f(d, "margin", 5, 0),
                      f(d, "gap", 3, 0), bool(d.get("rotate", True)))
    return _with_paths(res)


def api_modify(d):
    feed = f(d, "feed")
    mult = f(d, "power_mult", 1.0, 0)
    max_s = f(d, "max_s", 1000, 1)
    return {"files": [{"name": fl["name"], "gcode": gcode.modify(fl["text"], feed, mult, max_s)}
                      for fl in d.get("files", [])]}


def _minis_geom(d, image_id):
    return minis.build(
        image_bytes({"image_id": image_id}), height=f(d, "height", 50, 5), offset=f(d, "offset", 5, 0, 30),
        thickness=f(d, "thickness", 4, 0.5, 30), tab_w=f(d, "tab_w", 7, 1), tab_len=f(d, "tab_len", 4, 0.5),
        base_d=f(d, "base_d", 25.4, 5), clearance=f(d, "clearance", 0, 0, 2), threshold=i(d, "threshold", 128, 1, 254))


def api_minis_preview(d):
    g = _minis_geom(d, d.get("image_id"))
    return {"image": minis.preview_png(g), "warnings": g["warnings"],
            "plate": [round(g["plate_w"], 1), round(g["plate_h"], 1)]}


def api_minis_generate(d):
    eng = dict(pmin=f(d, "pmin", 0), pmax=f(d, "pmax", 190), feed=f(d, "e_feed", 2200, 1), spacing=f(d, "spacing", 0.2, 0.02, 5),
               passes=i(d, "e_passes", 1, 1, 20), direction=d.get("direction", "horizontal"))
    cut = dict(cut_power=f(d, "power", 1000, 0), cut_feed=f(d, "feed", 65, 1), cut_passes=i(d, "passes", 1, 1, 50))
    files, warnings = [], []
    for it in d.get("images", []):
        g = _minis_geom(d, it["image_id"])
        warnings += [f"{it['name']}: {w}" for w in g["warnings"]]
        files.append(result(minis.mini_gcode(g, eng=eng, **cut), f"{it['name']}_mini.nc",
                            {"plate": [round(g["plate_w"], 1), round(g["plate_h"], 1)]}))
        files.append(result(minis.base_gcode(g, **cut), f"{it['name']}_base.nc"))
    return {"files": files, "warnings": warnings}


def api_sliceform(d):
    name = str(d.get("name") or "model.stl")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else "stl"
    raw = base64.b64decode(d["data"].split(",", 1)[-1])
    keys = ("thickness", "kerf", "slot_adjust", "size", "pitch", "sheet_width", "sheet_height",
            "sheet_margin", "spacing", "min_width", "label_height")
    params = {k: f(d, k) for k in keys if f(d, k) is not None}
    params["size_axis"] = d.get("size_axis", "max")
    params["fragile_action"] = d.get("fragile_action", "thicken")
    for k in ("pitch_x", "pitch_y"):
        if f(d, k):
            params[k] = f(d, k)
    for k in ("slices_x", "slices_y"):
        if i(d, k):
            params[k] = i(d, k)
    eng = dict(power=f(d, "e_power", 190, 0), feed=f(d, "e_feed", 2200, 1), passes=i(d, "e_passes", 1, 1, 20))
    cut = dict(power=f(d, "c_power", 729, 0), feed=f(d, "c_feed", 110, 1), passes=i(d, "c_passes", 3, 1, 50))
    res = sliceform.run(raw, ext, params)
    p, pieces = res["report"]["params"], res["pieces"]
    files = [result(sliceform.sheet_gcode(pieces, n, eng, cut), f"sliceform_sheet_{n + 1}.nc")
             for n in range(res["report"]["sheet_count"])]
    test, tp = sliceform.slot_test_piece(p)
    test["sheet"] = 0
    files.append(result(sliceform.sheet_gcode([test], 0, eng, cut), "sliceform_slot_test.nc"))
    rep = res["report"]
    return {"files": files, "sheets": res["sheets"], "assembly": res["assembly"], "pieces_svg": res["pieces_svg"],
            "slot_test": res["slot_test"], "warnings": rep["warnings"], "pieces": rep["pieces"],
            "slot_width": rep["slot_width"], "slot_after": rep["slot_width_after_cut"],
            "model_size": rep["model_size"], "mesh": sliceform.assembled_mesh(pieces, p["thickness"]), "sheet_count": rep["sheet_count"], "cut_length": rep["cut_length_mm"]}


def _box(d):
    imgs = {}
    for face, spec in (d.get("faces") or {}).items():
        if face in boxes.FACES and spec and spec.get("image_id"):
            imgs[face] = {"data": image_bytes(spec), "scale": f(spec, "scale", 1, 0.05, 1), "rot": i(spec, "rot", 0) % 360}
    return boxes.build(f(d, "width", 100, 10), f(d, "depth", 80, 10), f(d, "height", 60, 5), f(d, "thickness", 3, 0.5, 30),
                       f(d, "kerf", 0.15, 0, 2), f(d, "finger", 9, 2), d.get("lid", "open"), sheet_w=f(d, "sheet_width", 600, 20),
                       sheet_h=f(d, "sheet_height", 400, 20), gap=f(d, "gap", 3, 0), images=imgs)


def api_box_preview(d):
    res = _box(d)
    return {"sheets": boxes.preview_svg(res), "warnings": res["warnings"], "mesh": boxes.assembled_mesh(res),
            "outside": res["outside"], "lid_adds": res["dims"][3] if res["lid"] == "flat" else 0}


def api_box_generate(d):
    res = _box(d)
    eng = dict(pmin=f(d, "pmin", 0), pmax=f(d, "pmax", 190), feed=f(d, "e_feed", 2200, 1), spacing=f(d, "spacing", 0.2, 0.02, 5),
               passes=i(d, "e_passes", 1, 1, 20))
    cut = dict(power=f(d, "power", 729, 0), feed=f(d, "feed", 110, 1), passes=i(d, "passes", 3, 1, 50))
    files = [result(boxes.sheet_gcode(res, n, eng, cut), f"box_sheet_{n + 1}.nc") for n in range(res["sheets"])]
    return {"files": files, "sheets": boxes.preview_svg(res), "warnings": res["warnings"]}


ROUTES = {
    "/api/box/preview": api_box_preview, "/api/box/generate": api_box_generate,
    "/api/sliceform/generate": api_sliceform,
    "/api/image": api_image, "/api/shape/rect": api_rect, "/api/shape/circle": api_circle,
    "/api/shape/polygon": api_polygon, "/api/engrave/preview": api_engrave_preview,
    "/api/engrave/generate": api_engrave, "/api/vectorize/image": api_vectorize_image,
    "/api/svg/gcode": api_svg_gcode, "/api/gcode/analyze": api_analyze, "/api/layout/concat": api_concat,
    "/api/layout/nest": api_nest, "/api/gcode/modify": api_modify,
    "/api/minis/preview": api_minis_preview, "/api/minis/generate": api_minis_generate,
}


# ── HTTP plumbing ────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "TheSuperCutter"
    protocol_version = "HTTP/1.1"      # keep-alive; closing right after a big write caused resets on Windows
    timeout = 60                       # frees idle keep-alive threads

    def log_message(self, *a):
        pass

    def _local_only(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
        if host not in ("127.0.0.1", "localhost", "::1"):
            return False
        origin = self.headers.get("Origin")
        return not origin or urlparse(origin).hostname in ("127.0.0.1", "localhost", "::1")

    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        if len(body) > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "")                 and ctype.split(";")[0] in ("application/json", "text/html", "text/css", "text/javascript",
                                            "application/javascript", "image/svg+xml"):
            body = gzip.compress(body, 5)
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._local_only():
            return self._send(403, b"forbidden", "text/plain")
        path = urlparse(self.path).path
        if path == "/api/materials":
            try:
                return self._send(200, json.dumps(materials.load()).encode())
            except Exception as exc:
                return self._send(500, json.dumps({"error": str(exc)}).encode())
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (WEB / rel).resolve()
        if WEB.resolve() not in target.parents or not target.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        body = target.read_bytes()
        if target.suffix == ".html":                 # cache-bust assets so a stale tab can never run old JS
            stamp = str(int(max(p.stat().st_mtime for p in WEB.iterdir())))
            body = re.sub(rb'((?:src|href)="[\w.-]+\.(?:js|css))"', rb'\1?v=' + stamp.encode() + b'"', body)
        self._send(200, body, ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))

    def do_POST(self):
        if not self._local_only():
            return self._send(403, b'{"error":"forbidden"}')
        fn = ROUTES.get(urlparse(self.path).path)
        if not fn:
            return self._send(404, b'{"error":"unknown endpoint"}')
        try:
            n = int(self.headers.get("Content-Length", 0))
            if n > MAX_BODY:
                raise ValueError("Upload too large")
            data = json.loads(self.rfile.read(n) or b"{}")
            out = fn(data)
            self._send(200, json.dumps(out).encode())
        except Exception as exc:                     # report every failure to the UI
            traceback.print_exc()
            self._send(400, json.dumps({"error": str(exc) or exc.__class__.__name__}).encode())


def _free_port(preferred: int) -> int:
    for p in (preferred, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return s.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free port")


def run(port: int = 8765, open_browser: bool = True):
    port = _free_port(port)
    ThreadingHTTPServer.request_queue_size = 128      # the page fires many parallel requests at load
    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"TheSuperCutter running at {url}  (Ctrl+C to quit)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
