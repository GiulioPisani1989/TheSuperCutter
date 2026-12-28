"""Minis Maker: silhouette image -> standing wooden miniature.

For every picture (dark figure on a light background) it builds
  * one G-code job  = engrave the figure + cut ONE outline (figure offset by N mm, holes filled,
                      detached parts bridged) ending in a tab that plugs into the base;
  * one G-code job  = the round base (token disc) with the slot for that tab.
Everything is rasterised at SCALE px/mm and traced with OpenCV, so no extra dependency is needed.
"""
from __future__ import annotations

import base64
import io
import math

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import engrave
from .gcode import fmt

SCALE = 20          # work raster px per mm (0.05 mm)


def _load_gray(data: bytes) -> np.ndarray:
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        bg.alpha_composite(im)
        im = bg
    return np.asarray(im.convert("L"), dtype=np.uint8)


def _grow(mask: np.ndarray, r: float) -> np.ndarray:
    """Pixels within r px of the mask."""
    return cv2.distanceTransform((mask == 0).astype(np.uint8), cv2.DIST_L2, 5) <= r


def _shrink(mask: np.ndarray, r: float) -> np.ndarray:
    return cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5) > r


def _components(mask: np.ndarray) -> int:
    return cv2.connectedComponents(mask.astype(np.uint8), connectivity=8)[0] - 1


def _fill_external(mask: np.ndarray) -> np.ndarray:
    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = np.zeros(mask.shape, np.uint8)
    cv2.drawContours(out, cs, -1, 1, cv2.FILLED)
    return out.astype(bool)


def build(data: bytes, *, height=50.0, offset=5.0, thickness=4.0, tab_w=7.0, tab_len=4.0,
          base_d=25.4, clearance=0.0, threshold=128) -> dict:
    """Geometry only. Returns the outline polygon (mm, Y up, origin = bottom-left of the plate) etc."""
    if height <= 0 or offset < 0 or tab_w <= 0 or tab_len <= 0 or thickness <= 0 or base_d <= 0:
        raise ValueError("Sizes must be positive")
    gray = _load_gray(data)
    ink = gray < threshold
    # drop dust / JPEG specks: components smaller than 0.3 % of the ink
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
    if n < 2:
        raise ValueError("No dark figure found (try a different threshold)")
    keep = np.zeros(n, bool)
    big = st[1:, cv2.CC_STAT_AREA].max()
    keep[1:] = st[1:, cv2.CC_STAT_AREA] >= max(4, 0.003 * big)
    ink = keep[lab]
    ys, xs = np.nonzero(ink)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    ink = ink[y0:y1, x0:x1]
    clean = np.where(ink, gray[y0:y1, x0:x1], 255).astype(np.uint8)       # specks whitened, used for engraving
    ch, cw = ink.shape
    h_mm = float(height)
    w_mm = h_mm * cw / ch
    fw, fh = max(1, round(w_mm * SCALE)), max(1, round(h_mm * SCALE))

    # figure on a padded work canvas
    pad = math.ceil((offset + 2) * SCALE)
    pad_b = math.ceil((offset + tab_len + 2) * SCALE)
    big_ink = cv2.resize(ink.astype(np.uint8) * 255, (fw, fh), interpolation=cv2.INTER_AREA) >= 128
    H, W = fh + pad + pad_b, fw + 2 * pad
    mask = np.zeros((H, W), bool)
    mask[pad:pad + fh, pad:pad + fw] = big_ink

    warnings = []
    region = _grow(mask, offset * SCALE) if offset > 0 else mask.copy()
    # one single cut: bridge detached pieces by morphological closing of growing radius
    r = 1.0
    while _components(region) > 1 and r <= 40:
        r *= 2
        region = _shrink(_grow(region, r * SCALE), r * SCALE) | region
    if _components(region) > 1:
        warnings.append("Figure has parts too far apart to join into one cut")
    region = _fill_external(region)

    # plug tab under the figure, centred on the centre of mass of its lower part
    rows = np.flatnonzero(region.any(axis=1))
    y_low = rows.max()
    lower = region[max(rows.min(), y_low - int(0.12 * (y_low - rows.min()))):y_low + 1]
    cx = np.nonzero(lower)[1].mean()
    half = tab_w * SCALE / 2
    c0, c1 = int(round(cx - half)), int(round(cx + half))
    full = np.flatnonzero(region[:, c0:c1].all(axis=1))
    if not full.size:
        raise ValueError("Could not place the base tab: figure too narrow at the feet")
    t_top = max(0, full.max() - SCALE)                  # sink 1 mm into the body so the union is solid
    t_bot = y_low + int(round(tab_len * SCALE))
    region[t_top:t_bot, c0:c1] = True

    smooth = cv2.GaussianBlur(region.astype(np.float32), (0, 0), 1.0) >= 0.5
    cs, _ = cv2.findContours(smooth.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs:
        raise ValueError("Empty outline")
    c = max(cs, key=cv2.contourArea)
    c = cv2.approxPolyDP(c, 0.5, True)[:, 0, :].astype(float)
    mn, mx = c.min(axis=0), c.max(axis=0)
    # mm, Y up, origin at the bottom-left of the outline bounding box
    pts = [((x - mn[0]) / SCALE, (mx[1] - y) / SCALE) for x, y in c]
    plate_w, plate_h = (mx[0] - mn[0]) / SCALE, (mx[1] - mn[1]) / SCALE
    fig_x = (pad - mn[0]) / SCALE
    fig_y = (mx[1] - (pad + fh)) / SCALE
    return {
        "outline": pts, "plate_w": plate_w, "plate_h": plate_h, "fig_x": fig_x, "fig_y": fig_y,
        "fig_w": w_mm, "fig_h": h_mm, "clean": clean, "ink_mask": mask, "region": smooth,
        "tab": (c0, c1, t_top, t_bot), "pad": pad, "warnings": warnings,
        "slot": (tab_w + clearance, thickness + clearance), "base_d": base_d,
    }


def _png_bytes(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, "PNG")
    return buf.getvalue()


def preview_png(g: dict, max_side=900) -> str:
    """Figure + cut outline + the base disc drawn next to it."""
    region, ink = g["region"], g["ink_mask"]
    H, W = region.shape
    d, (sl, sw) = int(round(g["base_d"] * SCALE)), g["slot"]
    gap = 4 * SCALE
    img = np.full((max(H, d + 2 * gap), W + gap + d + gap, 3), 255, np.uint8)
    img[:H, :W][region] = (255, 232, 214)
    img[:H, :W][ink] = (30, 30, 30)
    cs, _ = cv2.findContours(region.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(img, cs, -1, (255, 90, 31), 3)
    cx, cy = W + gap + d // 2, max(H, d + 2 * gap) // 2
    cv2.circle(img, (cx, cy), d // 2, (255, 90, 31), 3)
    cv2.rectangle(img, (int(cx - sl * SCALE / 2), int(cy - sw * SCALE / 2)),
                  (int(cx + sl * SCALE / 2), int(cy + sw * SCALE / 2)), (255, 90, 31), -1)
    im = Image.fromarray(img)
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _cut_lines(pts, power, feed, passes):
    out = []
    for _ in range(passes):
        out.append(f"G0 X{fmt(pts[0][0])} Y{fmt(pts[0][1])}")
        out.append(f"M3 S{fmt(power)}")
        out.append(f"G1 X{fmt(pts[1][0])} Y{fmt(pts[1][1])} F{fmt(feed)}")
        out += [f"G1 X{fmt(x)} Y{fmt(y)}" for x, y in pts[2:]]
        out.append(f"G1 X{fmt(pts[0][0])} Y{fmt(pts[0][1])}")
        out.append("M5")
    return out


def mini_gcode(g: dict, *, cut_power, cut_feed, cut_passes, eng: dict) -> str:
    """Engrave the figure, then cut the outline (same frame, so they register)."""
    gray = engrave.load_gray(_png_bytes(g["clean"]), g["fig_w"], g["fig_h"],
                             eng.get("brightness", 1.0), eng.get("contrast", 1.0), eng.get("gamma", 1.0), dpi=300)
    text = engrave.generate(
        gray, dpi=300, passes=eng["passes"], direction=eng["direction"], x_offset=g["fig_x"], y_offset=g["fig_y"],
        feed=eng["feed"], pmin=eng["pmin"], pmax=eng["pmax"], spacing=eng["spacing"], inverted=False,
        subsample=1, bidirectional=True)
    cut = ["( cut outline: figure + offset + base tab )"] + _cut_lines(g["outline"], cut_power, cut_feed, cut_passes)
    return text + "\n".join(cut) + "\nM5\n"


def base_gcode(g: dict, *, cut_power, cut_feed, cut_passes) -> str:
    d = g["base_d"]
    r, (sl, sw) = d / 2, g["slot"]
    x0, x1, y0, y1 = r - sl / 2, r + sl / 2, r - sw / 2, r + sw / 2
    out = ["G21 ( mm )", "G90 ( absolute )", f"( base disc D{fmt(d)} with {fmt(sl)}x{fmt(sw)} slot )", "M5"]
    slot = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    out += _cut_lines(slot, cut_power, cut_feed, cut_passes)       # inner slot first, then the disc
    for _ in range(cut_passes):
        out += [f"G0 X{fmt(d)} Y{fmt(r)}", f"M3 S{fmt(cut_power)}",
                f"G2 X0 Y{fmt(r)} I{fmt(-r)} J0 F{fmt(cut_feed)}", f"G2 X{fmt(d)} Y{fmt(r)} I{fmt(r)} J0", "M5"]
    return "\n".join(out) + "\nM5\n"
