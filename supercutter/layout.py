"""Combine G-code parts: sequential concatenation or automatic nesting on a cutting bed."""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import gcode


@dataclass
class Part:
    name: str
    text: str
    qty: int
    bbox: tuple
    w: float
    h: float


def load_parts(files) -> list[Part]:
    parts = []
    for f in files:
        qty = max(1, int(f.get("qty", 1)))
        a = gcode.analyze(f["text"])
        if not a["bbox"]:
            raise ValueError(f"'{f['name']}': no cutting moves found")
        parts.append(Part(f["name"], f["text"], qty, a["bbox"], a["width"], a["height"]))
    return parts


def _wrap(body: list[str], name: str, placed: str = "") -> str:
    return "\n".join(body) + "\n"


def _header(title: str):
    return ["G21 ( mm )", "G90 ( absolute )", f"( {title} )", "M5"]


def _footer():
    return ["M5", "G0 X0 Y0", "M30"]


def concatenate(files, start_x=0.0, start_y=0.0, step_x=0.0, step_y=0.0,
                auto_step: str | None = None, gap=5.0) -> dict:
    """Chain parts in order. Part k is shifted by start + k*step.
    auto_step 'x'/'y': step is derived from each part's size + gap instead."""
    parts = load_parts(files)
    body = _header("Concatenated by TheSuperCutter")
    placements = []
    ox, oy = start_x, start_y
    k = 0
    for p in parts:
        for q in range(p.qty):
            text = gcode.prepare_for_merge(p.text)
            text = gcode.transform(text, ox, oy)
            body += [f"( --- {p.name} #{q + 1} offset {gcode.fmt(ox)},{gcode.fmt(oy)} --- )", "G90",
                     text.rstrip("\n")]
            placements.append({"name": p.name, "x": p.bbox[0] + ox, "y": p.bbox[1] + oy,
                               "w": p.w, "h": p.h, "rot": False})
            if auto_step == "x":
                ox += p.w + gap
            elif auto_step == "y":
                oy += p.h + gap
            else:
                ox += step_x
                oy += step_y
            k += 1
    body += _footer()
    text = "\n".join(body) + "\n"
    return {"sheets": [{"name": "concatenated_output.nc", "gcode": text, "placements": placements,
                        "utilization": None}], "unplaced": []}


# ── MaxRects (best short side fit) ───────────────────────────────────────────

class _MaxRects:
    def __init__(self, w, h, rotate):
        self.w, self.h, self.rotate = w, h, rotate
        self.free = [(0.0, 0.0, w, h)]

    def insert(self, w, h):
        best = None
        for rot in ((False, True) if self.rotate and abs(w - h) > 1e-9 else (False,)):
            rw, rh = (h, w) if rot else (w, h)
            for fx, fy, fw, fh in self.free:
                if rw <= fw + 1e-9 and rh <= fh + 1e-9:
                    key = (min(fw - rw, fh - rh), max(fw - rw, fh - rh), fy, fx)
                    if best is None or key < best[0]:
                        best = (key, fx, fy, rw, rh, rot)
        if not best:
            return None
        _, x, y, rw, rh, rot = best
        new_free = []
        for fx, fy, fw, fh in self.free:
            if x >= fx + fw - 1e-9 or x + rw <= fx + 1e-9 or y >= fy + fh - 1e-9 or y + rh <= fy + 1e-9:
                new_free.append((fx, fy, fw, fh))
                continue
            if x > fx + 1e-9:
                new_free.append((fx, fy, x - fx, fh))
            if x + rw < fx + fw - 1e-9:
                new_free.append((x + rw, fy, fx + fw - x - rw, fh))
            if y > fy + 1e-9:
                new_free.append((fx, fy, fw, y - fy))
            if y + rh < fy + fh - 1e-9:
                new_free.append((fx, y + rh, fw, fy + fh - y - rh))
        # prune contained rectangles
        pruned = []
        for i, a in enumerate(new_free):
            if not any(i != j and b[0] <= a[0] + 1e-9 and b[1] <= a[1] + 1e-9 and
                       b[0] + b[2] >= a[0] + a[2] - 1e-9 and b[1] + b[3] >= a[1] + a[3] - 1e-9 and
                       (b != a or j < i) for j, b in enumerate(new_free)):
                pruned.append(a)
        self.free = pruned
        return x, y, rot


_SORTS = {
    "area": lambda it: -(it[1] * it[2]),
    "long": lambda it: -max(it[1], it[2]),
    "height": lambda it: -it[2],
    "width": lambda it: -it[1],
    "perimeter": lambda it: -(it[1] + it[2]),
}


def _pack_one_sheet(items, bw, bh, rotate):
    """items: (idx, w, h) already inflated by the gap. Tries several orderings, keeps the best."""
    area = {i: w * h for i, w, h in items}
    best = None
    for key in _SORTS.values():
        mr = _MaxRects(bw, bh, rotate)
        placed, left = [], []
        for it in sorted(items, key=key):
            r = mr.insert(it[1], it[2])
            if r:
                placed.append((it[0], r[0], r[1], r[2]))
            else:
                left.append(it)
        score = (sum(area[p[0]] for p in placed), len(placed))
        if best is None or score > best[0]:
            best = (score, placed, left)
    return best[1], best[2]


def nest(files, bed_w, bed_h, margin=5.0, gap=3.0, rotate=True, max_sheets=20) -> dict:
    if bed_w <= 0 or bed_h <= 0:
        raise ValueError("Bed size must be positive")
    parts = load_parts(files)
    inst = []                                    # (instance id, part index)
    for pi, p in enumerate(parts):
        inst += [(len(inst) + k, pi) for k in range(p.qty)]
    avail_w, avail_h = bed_w - 2 * margin, bed_h - 2 * margin
    if avail_w <= 0 or avail_h <= 0:
        raise ValueError("Margin is larger than the bed")

    unplaced = []
    pending = []
    for iid, pi in inst:
        p = parts[pi]
        fits = (p.w <= avail_w and p.h <= avail_h) or (rotate and p.h <= avail_w and p.w <= avail_h)
        (pending if fits else unplaced).append((iid, pi))

    sheets = []
    # bin is grown by `gap` so the trailing gap of the last part may touch the margin
    while pending and len(sheets) < max_sheets:
        items = [(iid, parts[pi].w + gap, parts[pi].h + gap) for iid, pi in pending]
        placed, left = _pack_one_sheet(items, avail_w + gap, avail_h + gap, rotate)
        if not placed:
            unplaced += pending
            break
        by_id = {iid: pi for iid, pi in pending}
        sheets.append([(by_id[iid], x, y, rot) for iid, x, y, rot in placed])
        left_ids = {it[0] for it in left}
        pending = [(iid, pi) for iid, pi in pending if iid in left_ids]
    unplaced += pending

    out = []
    for n, sheet in enumerate(sheets, 1):
        sheet = _tour(sheet, parts, margin)
        body = _header(f"Nested sheet {n}/{len(sheets)} bed {gcode.fmt(bed_w)}x{gcode.fmt(bed_h)}")
        placements = []
        used = 0.0
        for pi, x, y, rot in sheet:
            p = parts[pi]
            px, py = x + margin, y + margin
            if rot:
                # rotate 90 CCW: bbox minx' = -maxy, miny' = minx
                dx, dy = px - (-p.bbox[3]), py - p.bbox[0]
                w, h = p.h, p.w
            else:
                dx, dy = px - p.bbox[0], py - p.bbox[1]
                w, h = p.w, p.h
            text = gcode.transform(gcode.prepare_for_merge(p.text), dx, dy, rot90=rot)
            body += [f"( --- {p.name}{' rotated' if rot else ''} at {gcode.fmt(px)},{gcode.fmt(py)} --- )",
                     "G90", text.rstrip("\n")]
            placements.append({"name": p.name, "x": px, "y": py, "w": w, "h": h, "rot": rot})
            used += w * h
        body += _footer()
        out.append({"name": f"nested_sheet_{n}.nc", "gcode": "\n".join(body) + "\n",
                    "placements": placements, "utilization": round(100 * used / (avail_w * avail_h), 1)})
    return {"sheets": out, "bed": [bed_w, bed_h],
            "unplaced": [parts[pi].name for _, pi in unplaced]}


def _tour(sheet, parts, margin):
    """Order parts on a sheet with a nearest-neighbour tour from the origin to cut travel."""
    left = list(sheet)
    cur = (0.0, 0.0)
    out = []
    while left:
        i = min(range(len(left)), key=lambda k: math.hypot(left[k][1] - cur[0], left[k][2] - cur[1]))
        it = left.pop(i)
        out.append(it)
        cur = (it[1], it[2])
    return out
