"""Finger-jointed wooden box generator, with optional engraved images on the faces.

Outside dimensions W (x) x D (y) x H (z), material thickness t. Every panel is drawn as seen
from OUTSIDE, so an engraved image is never mirrored. Joint layout:

- bottom (and top, if closed) are full W x D plates that own the four corner cubes;
- walls stand on / under them with fingers (odd segments) along x in [t, W-t] (or y in [t, D-t]);
- front/back walls own the even segments of the vertical corners, left/right walls the odd ones.

The cut path is the outline offset by kerf/2 so parts come out at nominal size (press fit).
"""
from __future__ import annotations

import base64
import io
import math

import numpy as np

from PIL import Image, ImageOps
from shapely import affinity
from shapely.geometry import box
from shapely.ops import unary_union

from . import engrave, mesh3d
from .gcode import fmt

FACES = ("front", "back", "left", "right", "bottom", "top")
LIDS = ("open", "flat", "closed")      # open top | loose flat lid resting on the walls | glued top plate


def _segments(length: float, finger: float, least: int = 1):
    """Odd number of equal segments, (start, width) list."""
    n = max(least, round(length / finger))
    if n % 2 == 0:
        n = n - 1 if n - 1 >= least else n + 1
    w = length / n
    return [(i * w, w) for i in range(n)]


def _panels(W, D, H, t, finger, lid):
    """Nominal (kerf-free) polygons in local mm, plus each panel's face-up image box."""
    if min(W - 2 * t, D - 2 * t) <= 0 or H <= t * (3 if lid == "closed" else 2):
        raise ValueError("Box too small for this thickness")
    top = lid == "closed"
    z0, z1 = t, (H - t if top else H)
    hv = z1 - z0
    vert = _segments(hv, finger)
    out = {}

    def wall(length, along_len, owns_even_vertical):
        poly = box(0, z0, length, z1)
        tabs = []
        for s, w in _segments(along_len - 2 * t, finger, 3)[1::2]:      # fingers into bottom / top plate
            tabs.append(box(t + s, z0 - t, t + s + w, z0))
            if top:
                tabs.append(box(t + s, z1, t + s + w, z1 + t))
        poly = unary_union([poly, *tabs])
        notch = [box(x, z0 + s, x + t, z0 + s + w) for s, w in vert[(1 if owns_even_vertical else 0)::2]
                 for x in (0, length - t)]
        return poly.difference(unary_union(notch)) if notch else poly

    out["front"] = wall(W, W, True)
    out["back"] = wall(W, W, True)
    out["left"] = wall(D, D, False)
    out["right"] = wall(D, D, False)

    def plate(inward):
        poly = box(0, 0, W, D)
        cuts = []
        for s, w in _segments(W - 2 * t, finger, 3)[1::2]:
            cuts += [box(t + s, 0, t + s + w, t), box(t + s, D - t, t + s + w, D)]
        for s, w in _segments(D - 2 * t, finger, 3)[1::2]:
            cuts += [box(0, t + s, t, t + s + w), box(W - t, t + s, W, t + s + w)]
        return poly.difference(unary_union(cuts))

    out["bottom"] = plate(True)
    if lid == "closed":
        out["top"] = plate(True)
    elif lid == "flat":
        out["top"] = box(0, 0, W, D)
    # panel -> (nominal visible rect used for images)
    rects = {"front": (0, z0, W, z1), "back": (0, z0, W, z1), "left": (0, z0, D, z1), "right": (0, z0, D, z1),
             "bottom": (0, 0, W, D), "top": (0, 0, W, D)}
    return out, rects


def _prep_image(data: bytes, rot: int, bw: float, bh: float, scale: float):
    """Rotate, then fit inside the (bw x bh) box * scale. Returns (png bytes, w_mm, h_mm)."""
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        bg.alpha_composite(im)
        im = bg
    im = im.convert("L")
    if rot % 360:
        im = im.rotate(-rot, expand=True, fillcolor=255)
    k = min(bw / im.width, bh / im.height) * scale
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue(), im.width * k, im.height * k


def build(W, D, H, thickness, kerf, finger, lid="open", faces=None, sheet_w=600.0, sheet_h=400.0, gap=3.0,
          images=None):
    """images: {face: {"data": bytes, "scale": 0..1, "rot": 0|90|180|270}}.

    Returns {"placed": [dict], "sheets": int, "warnings": [...]}.
    """
    if lid not in LIDS:
        raise ValueError("lid must be open, flat or closed")
    if min(W, D, H, thickness, finger) <= 0 or kerf < 0:
        raise ValueError("Dimensions must be positive")
    polys, rects = _panels(W, D, H, thickness, finger, lid)
    warnings = []
    images = images or {}
    wall = H - thickness * (2 if lid == "closed" else 1)
    if len(_segments(wall, finger)) < 3:
        best = math.floor((wall / 2.5 - 1e-6) * 2) / 2          # three segments need wall / finger > 2.5
        warnings.append("No fingers on the vertical corners: " + (
            f"finger width {finger:g} mm is too large for this height, use {best:g} mm or less" if best >= 2
            else "the box is too low"))
    if "top" in images and "top" not in polys:
        warnings.append("The picture on the top is ignored: an open box has no lid")
    items = []
    for name, poly in polys.items():
        minx, miny, _, _ = poly.bounds
        poly = affinity.translate(poly, -minx, -miny)
        cut = poly.buffer(kerf / 2, join_style=2, mitre_limit=2) if kerf else poly
        rx0, ry0, rx1, ry1 = rects[name]
        img = None
        if name in images:
            m = thickness                                   # keep the picture clear of the finger ends
            bx0, by0, bx1, by1 = rx0 + m, ry0 + m, rx1 - m, ry1 - m
            if name in ("front", "back", "left", "right") and lid == "open":
                by1 = ry1 - m / 2
            spec = images[name]
            png, w, h = _prep_image(spec["data"], int(spec.get("rot", 0)), bx1 - bx0, by1 - by0,
                                    max(0.05, min(1.0, float(spec.get("scale", 1.0)))))
            cx, cy = (bx0 + bx1) / 2 - minx, (by0 + by1) / 2 - miny
            img = {"png": png, "x": cx - w / 2, "y": cy - h / 2, "w": w, "h": h}
        items.append({"name": name, "poly": poly, "cut": cut, "image": img, "origin": (minx, miny)})

    # shelf packing, tallest first
    items.sort(key=lambda it: -it["cut"].bounds[3] + it["cut"].bounds[1])
    sheets = 0
    x = y = row_h = 0.0
    sheet = 0
    m = 5.0
    x, y = m, m
    for it in items:
        b = it["cut"].bounds
        w, h = b[2] - b[0], b[3] - b[1]
        if w > sheet_w - 2 * m or h > sheet_h - 2 * m:
            raise ValueError(f"Panel '{it['name']}' ({w:.0f} x {h:.0f} mm) does not fit the {sheet_w:g} x {sheet_h:g} sheet")
        if x + w > sheet_w - m:
            x, y, row_h = m, y + row_h + gap, 0.0
        if y + h > sheet_h - m:
            sheet += 1
            x, y, row_h = m, m, 0.0
        it["sheet"], it["dx"], it["dy"] = sheet, x - b[0], y - b[1]
        x += w + gap
        row_h = max(row_h, h)
    sheets = sheet + 1
    return {"placed": items, "sheets": sheets, "warnings": warnings, "sheet_w": sheet_w, "sheet_h": sheet_h,
            "dims": (W, D, H, thickness), "outside": outside_size(W, D, H, thickness, lid), "lid": lid}


def outside_size(W, D, H, thickness, lid):
    """Real outside size: a loose lid lies on top of the walls, so it adds its own thickness."""
    return (W, D, H + thickness if lid == "flat" else H)


def _ring(coords):
    pts = list(coords)
    return pts[:-1] if pts[0] == pts[-1] else pts


def preview_svg(res: dict, number: int | None = None) -> str:
    """Layout drawing; images are embedded so you can check where they land."""
    sw, sh = res["sheet_w"], res["sheet_h"]
    sheets = []
    for n in range(res["sheets"]):
        if number is not None and n != number:
            continue
        out = []
        out.append(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                   f'width="{sw:g}mm" height="{sh:g}mm" viewBox="0 0 {sw:g} {sh:g}"><rect width="{sw:g}" height="{sh:g}" fill="#e8d5b0"/>')
        for it in res["placed"]:
            if it["sheet"] != n:
                continue
            tx, ty = it["dx"], it["dy"]
            if it["image"]:
                im = it["image"]
                href = "data:image/png;base64," + base64.b64encode(im["png"]).decode()
                out.append(f'<image x="{im["x"] + tx:.2f}" y="{sh - (im["y"] + im["h"] + ty):.2f}" width="{im["w"]:.2f}" '
                           f'height="{im["h"]:.2f}" preserveAspectRatio="none" href="{href}" style="mix-blend-mode:multiply;opacity:.8"/>')
            poly = affinity.translate(it["cut"], tx, ty)
            for r in (poly.exterior, *poly.interiors):
                d = "M" + " L".join(f"{px:.3f},{sh - py:.3f}" for px, py in _ring(r.coords)) + " Z"
                out.append(f'<path d="{d}" fill="none" stroke="#c00" stroke-width="0.3"/>')
            b = poly.bounds
            out.append(f'<text x="{(b[0] + b[2]) / 2:.1f}" y="{sh - (b[1] + b[3]) / 2:.1f}" font-size="5" fill="#555" '
                       f'text-anchor="middle" font-family="sans-serif">{it["name"]}</text>')
        out.append("</svg>")
        sheets.append("\n".join(out))
    return sheets[0] if number is not None else sheets


def sheet_gcode(res: dict, number: int, eng: dict, cut: dict) -> str:
    """Engrave the images of this sheet first, then cut every outline."""
    parts, lines = [], ["( cut )"]
    for it in res["placed"]:
        if it["sheet"] != number:
            continue
        if it["image"]:
            im = it["image"]
            gray = engrave.load_gray(im["png"], im["w"], im["h"], dpi=300)
            parts.append(engrave.generate(
                gray, dpi=300, passes=eng["passes"], direction="horizontal", x_offset=im["x"] + it["dx"],
                y_offset=im["y"] + it["dy"], feed=eng["feed"], pmin=eng["pmin"], pmax=eng["pmax"],
                spacing=eng["spacing"], inverted=False, subsample=1, bidirectional=True))
    for it in res["placed"]:
        if it["sheet"] != number:
            continue
        poly = affinity.translate(it["cut"], it["dx"], it["dy"])
        lines.append(f"( {it['name']} )")
        for r in (*poly.interiors, poly.exterior):           # holes first
            pts = _ring(r.coords)
            for _ in range(cut["passes"]):
                lines += [f"G0 X{fmt(pts[0][0])} Y{fmt(pts[0][1])}", f"M3 S{fmt(cut['power'])}",
                          f"G1 X{fmt(pts[1][0])} Y{fmt(pts[1][1])} F{fmt(cut['feed'])}"]
                lines += [f"G1 X{fmt(px)} Y{fmt(py)}" for px, py in pts[2:]]
                lines += [f"G1 X{fmt(pts[0][0])} Y{fmt(pts[0][1])}", "M5"]
    head = "" if parts else "G21 ( mm )\nG90 ( absolute )\nM5\n"
    return head + "".join(parts) + "\n".join(lines) + "\nG0 X0 Y0\nM5\n"


_TONES = {"front": (0.86, 0.68, 0.44), "back": (0.84, 0.66, 0.42), "left": (0.80, 0.62, 0.38),
          "right": (0.82, 0.64, 0.40), "bottom": (0.76, 0.58, 0.35), "top": (0.88, 0.70, 0.46)}


def _burn_png(png: bytes, side: int = 512) -> str:
    """Engraved look: dark brown where the image is dark, transparent elsewhere (data URL)."""
    im = Image.open(io.BytesIO(png)).convert("L")
    im.thumbnail((side, side), Image.LANCZOS)
    alpha = im.point(lambda v: int((255 - v) * 0.88))
    rgba = Image.new("RGBA", im.size, (52, 28, 10, 0))
    rgba.putalpha(alpha)
    buf = io.BytesIO()
    rgba.save(buf, "PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def assembled_mesh(res: dict) -> dict:
    """The finished box at real thickness (X right, Y back, Z up) plus the engraved images as decals.

    Every panel is mapped so that its local (u, v) reads correctly when seen from OUTSIDE the box.
    """
    W, D, H, t = res["dims"]
    H = res["outside"][2]
    eps = 0.06
    # name: (u axis, v axis, w axis (extrusion), offset, local w of the outside face)
    frames = {"front": ([1, 0, 0], [0, 0, 1], [0, 1, 0], (0, 0, 0), -eps),
              "back": ([-1, 0, 0], [0, 0, 1], [0, 1, 0], (W, D - t, 0), t + eps),
              "left": ([0, -1, 0], [0, 0, 1], [1, 0, 0], (0, D, 0), -eps),
              "right": ([0, 1, 0], [0, 0, 1], [1, 0, 0], (W - t, 0, 0), t + eps),
              "bottom": ([-1, 0, 0], [0, 1, 0], [0, 0, 1], (W, 0, 0), -eps),
              "top": ([1, 0, 0], [0, 1, 0], [0, 0, 1], (0, 0, H - t), t + eps)}
    parts, decals = [], []
    for it in res["placed"]:
        u, v, w, off, outside = frames[it["name"]]
        m = np.array([u, v, w]).T
        poly = affinity.translate(it["poly"], *it["origin"])
        parts.append((mesh3d.place(mesh3d.extrude(poly, t), m, off), _TONES[it["name"]]))
        if it["image"]:
            im, (ox, oy) = it["image"], it["origin"]
            u0, v0 = im["x"] + ox, im["y"] + oy
            corners = [(u0, v0), (u0 + im["w"], v0), (u0 + im["w"], v0 + im["h"]), (u0, v0 + im["h"])]
            quad = [round(float(c), 3) for uu, vv in corners for c in m @ np.array([uu, vv, outside]) + np.array(off)]
            decals.append({"quad": quad, "png": _burn_png(im["png"])})
    out = mesh3d.pack(parts)
    out["decals"] = decals
    return out
