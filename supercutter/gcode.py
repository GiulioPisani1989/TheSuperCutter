"""G-code toolkit: parsing, analysis, transformation and toolpath extraction.

Everything here works on plain text so the web layer never touches the disk.
Comments ("( ... )" and "; ...") are never interpreted and are preserved.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

SEGS = re.compile(r"(\([^)]*\)|;.*)")
WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")

RAPID_MM_MIN = 3000.0      # assumed G0 speed for time estimates
DEFAULT_FEED = 1000.0


def fmt(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def split_line(line: str):
    """Return (parts, words). parts alternates code/comment, always starts and ends with code."""
    parts = SEGS.split(line)
    words = [(m.group(1).upper(), float(m.group(2)))
             for code in parts[0::2] for m in WORD.finditer(code)]
    return parts, words


@dataclass
class Move:
    kind: int            # 0..3
    x0: float
    y0: float
    x1: float
    y1: float
    i: float = 0.0
    j: float = 0.0
    cut: bool = False
    feed: float = 0.0
    line: int = 0


class Interp:
    """Minimal modal G-code interpreter (XY plane, G90/G91, G0-G3, M3/M4/M5, S, F)."""

    def __init__(self):
        self.x = self.y = 0.0
        self.rel = False
        self.motion = 0
        self.laser = False
        self.s = 0.0
        self.f = 0.0
        self.ended = False
        self.warnings: set[str] = set()

    def step(self, words, lineno=0) -> Move | None:
        d: dict[str, float] = {}
        for letter, v in words:
            if letter == "G":
                g = round(v, 2)
                if g in (0, 1, 2, 3):
                    self.motion = int(g)
                elif g == 90:
                    self.rel = False
                elif g == 91:
                    self.rel = True
                elif g in (92, 53, 54):
                    self.warnings.add(f"G{fmt(g)} is not interpreted")
            elif letter == "M":
                m = round(v)
                if m in (3, 4):
                    self.laser = True
                elif m == 5:
                    self.laser = False
                elif m in (2, 30):
                    self.ended = True
            else:
                d[letter] = v
        if "S" in d:
            self.s = d["S"]
        if "F" in d:
            self.f = d["F"]
        if "R" in d and self.motion in (2, 3):
            self.warnings.add("R-format arcs are treated as straight lines")
        arc = self.motion in (2, 3) and "R" not in d
        has = any(k in d for k in "XY") or (arc and any(k in d for k in "IJ"))
        if not has:
            return None
        if self.rel:
            self.warnings.add("relative (G91) moves are not offset/rotated")
        nx = (self.x + d["X"] if self.rel else d["X"]) if "X" in d else self.x
        ny = (self.y + d["Y"] if self.rel else d["Y"]) if "Y" in d else self.y
        kind = self.motion if (arc or self.motion < 2) else 1
        mv = Move(kind, self.x, self.y, nx, ny,
                  d.get("I", 0.0) if arc else 0.0, d.get("J", 0.0) if arc else 0.0,
                  cut=kind != 0 and self.laser and self.s > 0,
                  feed=self.f, line=lineno)
        self.x, self.y = nx, ny
        return mv


def iter_moves(text: str):
    it = Interp()
    for n, line in enumerate(text.splitlines()):
        _, words = split_line(line)
        mv = it.step(words, n)
        if mv:
            yield mv, it


def arc_points(m: Move, step_deg: float = 3.0):
    cx, cy = m.x0 + m.i, m.y0 + m.j
    r = math.hypot(m.i, m.j)
    if r < 1e-9:
        return [(m.x0, m.y0), (m.x1, m.y1)]
    a0 = math.atan2(m.y0 - cy, m.x0 - cx)
    a1 = math.atan2(m.y1 - cy, m.x1 - cx)
    if m.kind == 2:                      # clockwise
        sweep = (a1 - a0) % (2 * math.pi) - 2 * math.pi
        if abs(m.x1 - m.x0) < 1e-9 and abs(m.y1 - m.y0) < 1e-9:
            sweep = -2 * math.pi
    else:
        sweep = (a1 - a0) % (2 * math.pi)
        if abs(m.x1 - m.x0) < 1e-9 and abs(m.y1 - m.y0) < 1e-9:
            sweep = 2 * math.pi
    n = max(2, int(abs(sweep) / math.radians(step_deg)) + 1)
    pts = [(cx + r * math.cos(a0 + sweep * k / n), cy + r * math.sin(a0 + sweep * k / n))
           for k in range(n + 1)]
    pts[-1] = (m.x1, m.y1)
    return pts


def move_points(m: Move):
    return arc_points(m) if m.kind in (2, 3) else [(m.x0, m.y0), (m.x1, m.y1)]


def _path_len(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))


def analyze(text: str) -> dict:
    """Bounding box of the *cutting* moves, lengths, time estimate, warnings."""
    cut_pts = []
    any_pts = []
    cut_len = travel_len = t_min = 0.0
    it = None
    for mv, it in iter_moves(text):
        pts = move_points(mv)
        ln = _path_len(pts)
        if mv.cut:
            cut_len += ln
            t_min += ln / (mv.feed or DEFAULT_FEED)
            cut_pts.extend(pts)
        else:
            travel_len += ln
            t_min += ln / (mv.feed if mv.kind and mv.feed else RAPID_MM_MIN)
            if mv.kind:
                any_pts.extend(pts)
    pts = cut_pts or any_pts
    bbox = None
    if pts:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        bbox = (min(xs), min(ys), max(xs), max(ys))
    return {
        "bbox": bbox,
        "width": bbox[2] - bbox[0] if bbox else 0.0,
        "height": bbox[3] - bbox[1] if bbox else 0.0,
        "cut_length": round(cut_len, 2),
        "travel_length": round(travel_len, 2),
        "minutes": round(t_min, 2),
        "lines": text.count("\n") + 1,
        "warnings": sorted(it.warnings) if it else [],
    }


def toolpath(text: str, max_points: int = 150_000) -> dict:
    """Polylines for previews: {"cut": [[[x,y],...]], "travel": [...]}."""
    cut, travel = [], []
    cur, cur_kind = None, None
    last = None
    total = 0
    for mv, _ in iter_moves(text):
        pts = move_points(mv)
        kind = "cut" if mv.cut else "travel"
        if kind != cur_kind or last is None or math.hypot(last[0] - pts[0][0], last[1] - pts[0][1]) > 1e-6:
            cur = [list(map(lambda v: round(v, 3), pts[0]))]
            (cut if kind == "cut" else travel).append(cur)
            cur_kind = kind
        for p in pts[1:]:
            cur.append([round(p[0], 3), round(p[1], 3)])
        total += len(pts) - 1
        last = pts[-1]
    if total > max_points:
        k = math.ceil(total / max_points)
        for group in (cut, travel):
            for poly in group:
                if len(poly) > 3:
                    poly[:] = poly[::k] + ([poly[-1]] if (len(poly) - 1) % k else [])
    return {"cut": cut, "travel": travel}


def transform(text: str, dx: float = 0.0, dy: float = 0.0, rot90: bool = False) -> str:
    """Rotate 90 deg CCW about the origin (optional), then translate by (dx, dy)."""
    it = Interp()
    out = []

    def tp(x, y):
        return ((-y, x) if rot90 else (x, y))

    for n, line in enumerate(text.splitlines()):
        parts, words = split_line(line)
        was_rel = it.rel
        mv = it.step(words, n)
        if mv is None or was_rel or it.rel:
            if mv is not None and rot90:
                raise ValueError("Cannot rotate G-code that uses relative (G91) moves")
            out.append(line)
            continue
        nx, ny = tp(mv.x1, mv.y1)
        nx += dx
        ny += dy
        ni, nj = tp(mv.i, mv.j) if mv.kind in (2, 3) else (0.0, 0.0)
        repl = {"X": nx, "Y": ny, "I": ni, "J": nj}
        seen = set()

        def sub(m):
            L = m.group(1).upper()
            if L in repl and not (L in "IJ" and mv.kind not in (2, 3)):
                seen.add(L)
                return f"{m.group(1)}{fmt(repl[L])}"
            return m.group(0)

        for k in range(0, len(parts), 2):
            parts[k] = WORD.sub(sub, parts[k])
        need = []
        if rot90:
            need = ["X", "Y"] + (["I", "J"] if mv.kind in (2, 3) else [])
        extra = "".join(f" {L}{fmt(repl[L])}" for L in need if L not in seen)
        if extra:
            for k in range(0, len(parts), 2):
                if parts[k].strip():
                    parts[k] = parts[k].rstrip() + extra + " "
                    break
            else:
                parts[0] = extra.lstrip() + parts[0]
        out.append("".join(parts).rstrip())
    return "\n".join(out) + "\n"


def prepare_for_merge(text: str) -> str:
    """Drop program-end codes and travel moves after the last cut, so parts can be chained."""
    lines = text.splitlines()
    it = Interp()
    last_cut = -1
    for n, line in enumerate(lines):
        _, words = split_line(line)
        mv = it.step(words, n)
        if mv and mv.cut:
            last_cut = n
    kept = []
    it = Interp()
    for n, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("%"):
            continue
        _, words = split_line(line)
        if any(l == "M" and round(v) in (2, 30) for l, v in words):
            continue
        mv = it.step(words, n)
        if mv and last_cut >= 0 and n > last_cut:
            continue
        kept.append(line)
    return "\n".join(kept) + "\n"


def feeds_and_max_s(text: str) -> tuple[list[float], float]:
    """Every different F value in the file, and the highest S, ignoring comments."""
    feeds, max_s = set(), 0.0
    for line in text.splitlines():
        for letter, v in split_line(line)[1]:
            if letter == "F":
                feeds.add(v)
            elif letter == "S":
                max_s = max(max_s, v)
    return sorted(feeds), max_s


def modify(text: str, feed: float | None = None, power_mult: float = 1.0, max_s: float | None = None) -> str:
    """Set every F word and scale every S word up to max_s, ignoring comments."""
    out = []
    for line in text.splitlines():
        parts = SEGS.split(line)

        def sub(m):
            L = m.group(1).upper()
            if L == "F" and feed is not None:
                return f"F{fmt(feed)}"
            if L == "S":
                s = float(m.group(2)) * power_mult
                if max_s is not None and s > max_s:
                    return f"S{fmt(max_s)}"
                if power_mult != 1.0:
                    return f"S{int(round(s))}"
            return m.group(0)

        for k in range(0, len(parts), 2):
            parts[k] = WORD.sub(sub, parts[k])
        out.append("".join(parts))
    return "\n".join(out) + "\n"
