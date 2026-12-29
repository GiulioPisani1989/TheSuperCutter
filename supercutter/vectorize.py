"""Raster -> SVG (contour tracing) and SVG -> G-code (all segment types, NN path ordering)."""
from __future__ import annotations

import io
import math
import re
import xml.etree.ElementTree as ET

import cv2
import numpy as np
import svgpathtools
from PIL import Image, ImageOps
from svgpathtools.document import CONVERSIONS
from svgpathtools.parser import parse_transform

from .gcode import fmt


# ── image -> SVG ─────────────────────────────────────────────────────────────

def image_to_svg(data: bytes, threshold=128, blur=3, scale=1.0, detail=0.3,
                 min_area=20.0, stroke=1.0, holes=True, invert=False) -> str:
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        bg.alpha_composite(im)
        im = bg
    gray = np.asarray(im.convert("L"), dtype=np.uint8)
    if blur > 1:
        k = blur if blur % 2 else blur + 1
        gray = cv2.GaussianBlur(gray, (k, k), 0)
    mode = cv2.THRESH_BINARY if invert else cv2.THRESH_BINARY_INV
    _, binary = cv2.threshold(gray, threshold, 255, mode)
    contours, _ = cv2.findContours(binary, cv2.RETR_LIST if holes else cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    h, w = binary.shape
    ws, hs = max(1, round(w * scale)), max(1, round(h * scale))
    detail = max(0.0, min(1.0, detail))
    paths = []
    for c in contours:
        if cv2.contourArea(c) < min_area:
            continue
        eps = (1.0 - detail) * 0.10 * cv2.arcLength(c, True)
        ap = cv2.approxPolyDP(c, eps, True)
        if len(ap) < 2:
            continue
        pts = ap[:, 0] * scale
        d = "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in pts) + " Z"
        paths.append(f'  <path d="{d}"/>')
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{ws}" height="{hs}" viewBox="0 0 {ws} {hs}">\n'
            f'<g fill="none" stroke="#000" stroke-width="{stroke}">\n' + "\n".join(paths) + "\n</g>\n</svg>\n")


# ── SVG -> G-code ────────────────────────────────────────────────────────────

def _num(s):
    m = re.match(r"\s*([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", s or "")
    return float(m.group(1)) if m else None


def _sample(seg, n):
    if isinstance(seg, svgpathtools.Line):
        return [seg.end]
    return [seg.point(k / n) for k in range(1, n + 1)]


_NOT_DRAWN = {"defs", "clipPath", "mask", "pattern", "marker", "symbol"}


def _transformed_paths(element, matrix):
    """Yield (path, 3x3 matrix) in document order, composing the transform of every ancestor."""
    tag = element.tag.split("}")[-1] if isinstance(element.tag, str) else ""
    if not tag or tag in _NOT_DRAWN:
        return
    matrix = matrix @ parse_transform(element.get("transform"))
    if tag in CONVERSIONS:
        path = svgpathtools.parse_path(CONVERSIONS[tag](element))
        if len(path):
            yield path, matrix
    for child in element:
        yield from _transformed_paths(child, matrix)


def svg_to_polylines(svg_text: str, bezier_points=30):
    """Return (polylines in SVG units, (minx, miny, width, height))."""
    root = ET.fromstring(svg_text.encode("utf-8"))

    polylines = []
    for path, matrix in _transformed_paths(root, np.identity(3)):
        for sub in path.continuous_subpaths():
            if len(sub) == 0:
                continue
            pts = [sub[0].start]
            for seg in sub:
                pts += _sample(seg, bezier_points)
            polylines.append([tuple(float(v) for v in (matrix @ (p.real, p.imag, 1))[:2]) for p in pts])

    vb = root.attrib.get("viewBox")
    if vb:
        v = [float(t) for t in re.split(r"[\s,]+", vb.strip())]
        box = (v[0], v[1], v[2], v[3])
    else:
        w, h = _num(root.attrib.get("width")), _num(root.attrib.get("height"))
        if w and h:
            box = (0.0, 0.0, w, h)
        elif polylines:
            xs = [p[0] for pl in polylines for p in pl]
            ys = [p[1] for pl in polylines for p in pl]
            box = (min(xs), min(ys), max(xs) - min(xs) or 1.0, max(ys) - min(ys) or 1.0)
        else:
            raise ValueError("SVG contains no drawable paths")
    return polylines, box


def _inside(polylines):
    """For each path, the paths drawn inside it. Only a closed path can hold others."""
    arrs = [np.asarray(pl, dtype=np.float64) for pl in polylines]
    lo, hi = np.array([a.min(0) for a in arrs]), np.array([a.max(0) for a in arrs])
    closed = [len(a) > 3 and math.dist(a[0], a[-1]) < 0.01 for a in arrs]
    area = np.array([abs(cv2.contourArea((a - a[0]).astype(np.float32))) if c else 0.0 for a, c in zip(arrs, closed)])
    out = []
    for i, a in enumerate(arrs):
        if not closed[i]:
            out.append([])
            continue
        ring = (a - a[0]).astype(np.float32)
        near = np.flatnonzero((area < area[i]) & (lo >= lo[i] - 0.001).all(1) & (hi <= hi[i] + 0.001).all(1))
        out.append([int(j) for j in near if all(
            cv2.pointPolygonTest(ring, (float(x), float(y)), True) >= -0.001 for x, y in arrs[j] - a[0])])
    return out


def _holes_first(polylines):
    """Keep the given order, but cut whatever is inside a path before the path itself."""
    inside, done, out = _inside(polylines), set(), []
    for i, pl in enumerate(polylines):
        # smaller paths first: a hole may hold paths of its own
        for j in sorted(inside[i], key=lambda j: (len(inside[j]), j)) + [i]:
            if j not in done:
                done.add(j)
                out.append(polylines[j])
    return out


def _order(polylines):
    """Greedy nearest-neighbour ordering (reversing paths when cheaper) to cut travel.

    A path waits until everything inside it is cut: a freed piece can move."""
    inside = _inside(polylines)
    waiting = [len(c) for c in inside]
    outer = [[] for _ in polylines]
    for i, c in enumerate(inside):
        for j in c:
            outer[j].append(i)
    left = list(enumerate(polylines))
    out, cur = [], (0.0, 0.0)
    while left:
        best, bi, brev = None, 0, False
        for i, (n, pl) in enumerate(left):
            if waiting[n]:
                continue
            for rev, pt in ((False, pl[0]), (True, pl[-1])):
                d = (pt[0] - cur[0]) ** 2 + (pt[1] - cur[1]) ** 2
                if best is None or d < best:
                    best, bi, brev = d, i, rev
        n, pl = left.pop(bi)
        for i in outer[n]:
            waiting[i] -= 1
        if brev:
            pl = pl[::-1]
        out.append(pl)
        cur = pl[-1]
    return out


def svg_to_gcode(svg_text: str, width_mm: float, height_mm: float | None = None,
                 power=1000, feed=1900, bezier_points=30, flip_y=True, optimize=True,
                 passes=1, x_offset=0.0, y_offset=0.0, min_segment=0.001) -> str:
    polylines, (vx, vy, vw, vh) = svg_to_polylines(svg_text, bezier_points)
    if not polylines:
        raise ValueError("SVG contains no drawable paths")
    sx = width_mm / vw
    sy = (height_mm / vh) if height_mm else sx

    def conv(p):
        x = (p[0] - vx) * sx
        y = (p[1] - vy) * sy
        if flip_y:
            y = vh * sy - y
        return (x + x_offset, y + y_offset)

    lines_ = []
    for pl in polylines:
        pts = [conv(pl[0])]
        for p in pl[1:]:
            q = conv(p)
            if math.hypot(q[0] - pts[-1][0], q[1] - pts[-1][1]) >= min_segment:
                pts.append(q)
        if len(pts) > 1:
            lines_.append(pts)
    lines_ = _order(lines_) if optimize else _holes_first(lines_)

    out = ["G21 ( mm )", "G90 ( absolute )",
           f"( SVG {fmt(width_mm)} x {fmt(vh * sy)} mm, {len(lines_)} paths )", "M5"]
    for _ in range(passes):
        for pts in lines_:
            out.append(f"G0 X{fmt(pts[0][0])} Y{fmt(pts[0][1])}")
            out.append(f"M3 S{fmt(power)}")
            out.append(f"G1 X{fmt(pts[1][0])} Y{fmt(pts[1][1])} F{fmt(feed)}")
            out += [f"G1 X{fmt(x)} Y{fmt(y)}" for x, y in pts[2:]]
            out.append("M5")
    return "\n".join(out) + "\n"
