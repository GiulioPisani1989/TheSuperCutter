"""Raster engraving: image -> power map -> compact G-code (fully vectorised with numpy)."""
from __future__ import annotations

import base64
import io

import numpy as np
from PIL import Image, ImageEnhance, ImageOps

from .gcode import fmt

MAX_PIXELS = 60_000_000


def load_gray(data: bytes, width_mm: float, height_mm: float | None = None,
              brightness=1.0, contrast=1.0, gamma=1.0, dpi=300) -> np.ndarray:
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        bg.alpha_composite(im)
        im = bg
    im = im.convert("L")
    if width_mm <= 0:
        raise ValueError("Width must be positive")
    if not height_mm:
        height_mm = width_mm * im.height / im.width
    tw, th = max(1, round(width_mm * dpi / 25.4)), max(1, round(height_mm * dpi / 25.4))
    if tw * th > MAX_PIXELS:
        raise ValueError("Image too large for this DPI; reduce size")
    im = im.resize((tw, th), Image.LANCZOS)
    if brightness != 1.0:
        im = ImageEnhance.Brightness(im).enhance(brightness)
    if contrast != 1.0:
        im = ImageEnhance.Contrast(im).enhance(contrast)
    arr = np.asarray(im, dtype=np.uint8)
    if gamma != 1.0:
        lut = (255 * (np.arange(256) / 255.0) ** (1.0 / gamma)).clip(0, 255).astype(np.uint8)
        arr = lut[arr]
    return arr


def power_map(gray: np.ndarray, pmin: float, pmax: float, inverted: bool) -> np.ndarray:
    prop = (255.0 - gray.astype(np.float32)) / 255.0
    p = pmax - prop * (pmax - pmin) if inverted else pmin + prop * (pmax - pmin)
    return np.clip(p, min(pmin, pmax), max(pmin, pmax))


_EMBER = np.array([[0, 0, 0], [60, 8, 8], [170, 30, 10], [255, 120, 0], [255, 210, 60], [255, 255, 230]], dtype=np.float32)


def heatmap_png(gray: np.ndarray, pmin, pmax, inverted, max_side=1000) -> str:
    p = power_map(gray, pmin, pmax, inverted)
    span = (pmax - pmin) or 1.0
    t = np.clip((p - pmin) / span, 0, 1)
    pos = t * (len(_EMBER) - 1)
    lo = np.floor(pos).astype(int).clip(0, len(_EMBER) - 2)
    frac = (pos - lo)[..., None]
    rgb = (_EMBER[lo] * (1 - frac) + _EMBER[lo + 1] * frac).astype(np.uint8)
    im = Image.fromarray(rgb)
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _emit(lines, p, order, pos, feed, thr):
    """One scan line. p = integer powers along the line, order = sample index order."""
    pw = p[order]
    idx = np.flatnonzero(pw > thr)
    if idx.size < 2:
        return
    for run in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1):
        if run.size < 2:
            continue
        x, y = pos(order[run[0]])
        lines.append(f"G0 X{x} Y{y}")
        pr = pw[run[1:]]
        starts = np.concatenate(([0], np.flatnonzero(np.diff(pr)) + 1))
        ends = np.concatenate((starts[1:] - 1, [pr.size - 1]))
        for s, e in zip(starts, ends):
            lines.append(f"M3 S{int(pr[s])}")
            x, y = pos(order[run[1 + e]])
            lines.append(f"G1 X{x} Y{y} F{feed}")
        lines.append("M5")


def generate(gray: np.ndarray, *, dpi=300, passes=1, direction="horizontal",
             x_offset=0.0, y_offset=0.0, feed=2200, pmin=0, pmax=190,
             spacing=0.2, inverted=False, subsample=1, bidirectional=True,
             threshold_frac=0.125) -> str:
    from scipy.ndimage import gaussian_filter, map_coordinates    # heavy: loaded only when engraving
    smooth = gaussian_filter(gray.astype(np.float32), sigma=1)
    h_px, w_px = smooth.shape
    mm = 25.4 / dpi
    height_mm = h_px * mm
    thr = max(pmin, pmax) * threshold_frac
    step = spacing / mm
    sub = step / max(1, subsample)
    feed = int(feed)

    lines = ["G21 ( mm )", "G90 ( absolute )", "M5"]
    ys_all = np.arange(0, h_px, step)
    xs_all = np.arange(0, w_px, sub)
    ys_dense = np.arange(0, h_px, sub)
    xs_lines = np.arange(0, w_px, step)

    def block(rows, cols, transpose):
        yy, xx = np.meshgrid(rows, cols, indexing="ij")
        v = map_coordinates(smooth, [yy, xx], order=1, mode="nearest")
        p = power_map(v, pmin, pmax, inverted)
        return p.astype(np.int32)

    for ps in range(passes):
        if direction in ("horizontal", "horizontal/vertical"):
            for c0 in range(0, len(ys_all), 128):
                rows = ys_all[c0:c0 + 128]
                P = block(rows, xs_all, False)
                for k, y in enumerate(rows):
                    yv = fmt(y_offset + height_mm - y * mm)
                    flip = bidirectional and (c0 + k) % 2 == 1
                    order = np.arange(len(xs_all))[::-1] if flip else np.arange(len(xs_all))
                    _emit(lines, P[k], order, lambda i, yv=yv: (fmt(x_offset + xs_all[i] * mm), yv), feed, thr)
        if direction in ("vertical", "horizontal/vertical"):
            for c0 in range(0, len(xs_lines), 128):
                cols = xs_lines[c0:c0 + 128]
                P = block(ys_dense, cols, True).T
                for k, x in enumerate(cols):
                    xv = fmt(x_offset + x * mm)
                    flip = bidirectional and (c0 + k) % 2 == 1
                    order = np.arange(len(ys_dense))[::-1] if flip else np.arange(len(ys_dense))
                    _emit(lines, P[k], order,
                          lambda i, xv=xv: (xv, fmt(y_offset + height_mm - ys_dense[i] * mm)), feed, thr)
    lines.append("M5")
    return "\n".join(lines) + "\n"
