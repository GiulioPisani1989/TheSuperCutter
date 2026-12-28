"""Parametric cut generators: rectangle, circle, polygon with true-radius fillets."""
from __future__ import annotations

import math

from .gcode import fmt


def _hdr(comment: str):
    return ["G21 ( mm )", "G90 ( absolute )", f"( {comment} )", "M5"]


def rectangle(width, height, x=0.0, y=0.0, corner=0.0, passes=1, feed=65.0, power=1000.0) -> str:
    if width <= 0 or height <= 0:
        raise ValueError("Width and height must be positive")
    if corner < 0 or corner > min(width, height) / 2:
        raise ValueError("Corner radius must be between 0 and half of the smaller side")
    r = corner
    x2, y2 = x + width, y + height
    out = _hdr(f"Rectangle {fmt(width)}x{fmt(height)} at {fmt(x)},{fmt(y)} r={fmt(r)}")
    for p in range(passes):
        out.append(f"G0 X{fmt(x + r)} Y{fmt(y2)}")
        out.append(f"M3 S{fmt(power)}")
        if r == 0:
            out += [f"G1 X{fmt(x2)} Y{fmt(y2)} F{fmt(feed)}", f"G1 X{fmt(x2)} Y{fmt(y)}",
                    f"G1 X{fmt(x)} Y{fmt(y)}", f"G1 X{fmt(x)} Y{fmt(y2)}", f"G1 X{fmt(x + r)} Y{fmt(y2)}"]
        else:
            out += [
                f"G1 X{fmt(x2 - r)} Y{fmt(y2)} F{fmt(feed)}",
                f"G2 X{fmt(x2)} Y{fmt(y2 - r)} I0 J{fmt(-r)}",
                f"G1 X{fmt(x2)} Y{fmt(y + r)}",
                f"G2 X{fmt(x2 - r)} Y{fmt(y)} I{fmt(-r)} J0",
                f"G1 X{fmt(x + r)} Y{fmt(y)}",
                f"G2 X{fmt(x)} Y{fmt(y + r)} I0 J{fmt(r)}",
                f"G1 X{fmt(x)} Y{fmt(y2 - r)}",
                f"G2 X{fmt(x + r)} Y{fmt(y2)} I{fmt(r)} J0",
            ]
        out.append("M5")
    out.append("M5")
    return "\n".join(out) + "\n"


def circle(cx, cy, diameter, passes=1, feed=65.0, power=1000.0) -> str:
    if diameter <= 0:
        raise ValueError("Diameter must be positive")
    r = diameter / 2
    out = _hdr(f"Circle centre {fmt(cx)},{fmt(cy)} diameter {fmt(diameter)}")
    for _ in range(passes):
        out += [f"G0 X{fmt(cx + r)} Y{fmt(cy)}", f"M3 S{fmt(power)}",
                f"G2 X{fmt(cx - r)} Y{fmt(cy)} I{fmt(-r)} J0 F{fmt(feed)}",
                f"G2 X{fmt(cx + r)} Y{fmt(cy)} I{fmt(r)} J0", "M5"]
    return "\n".join(out) + "\n"


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = math.hypot(dx, dy)
    return (dx / d, dy / d, d) if d > 1e-12 else None


def polygon(points, closed=False, radius=0.0, passes=1, feed=65.0, power=1000.0) -> str:
    """Polyline/polygon through *points*; corners rounded with a true fillet of *radius*."""
    pts = [points[0]]
    for p in points[1:]:
        if math.hypot(p[0] - pts[-1][0], p[1] - pts[-1][1]) > 1e-9:
            pts.append(p)
    if closed and len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    if len(pts) < 2:
        raise ValueError("Need at least two distinct points")
    if closed and len(pts) < 3:
        raise ValueError("A closed shape needs at least three points")
    n = len(pts)

    def corner(i):
        """Fillet geometry at vertex i or None for a plain corner."""
        a, b, c = pts[(i - 1) % n], pts[i], pts[(i + 1) % n]
        u1, u2 = _unit(a, b), _unit(b, c)
        if radius <= 0 or not u1 or not u2:
            return None
        cross = u1[0] * u2[1] - u1[1] * u2[0]
        dot = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
        theta = math.acos(dot)             # turning angle
        if theta < 1e-4 or theta > math.pi - 1e-4:
            return None
        d = radius * math.tan(theta / 2)
        d = min(d, u1[2] / 2, u2[2] / 2)
        r = d / math.tan(theta / 2)
        entry = (b[0] - u1[0] * d, b[1] - u1[1] * d)
        exit_ = (b[0] + u2[0] * d, b[1] + u2[1] * d)
        left = cross > 0
        nrm = (-u1[1], u1[0]) if left else (u1[1], -u1[0])
        centre = (entry[0] + nrm[0] * r, entry[1] + nrm[1] * r)
        return entry, exit_, (centre[0] - entry[0], centre[1] - entry[1]), ("G3" if left else "G2")

    out = _hdr(f"Polygon {n} points{' closed' if closed else ''} r={fmt(radius)}")
    for _ in range(passes):
        if closed:
            sx = (pts[0][0] + pts[1][0]) / 2
            sy = (pts[0][1] + pts[1][1]) / 2
            order = list(range(1, n)) + [0]
        else:
            sx, sy = pts[0]
            order = list(range(1, n - 1))
        out += [f"G0 X{fmt(sx)} Y{fmt(sy)}", f"M3 S{fmt(power)}"]
        first = True
        for i in order:
            c = corner(i)
            f = f" F{fmt(feed)}" if first else ""
            first = False
            if c:
                (ex, ey), (xx, yy), (ci, cj), g = c
                out.append(f"G1 X{fmt(ex)} Y{fmt(ey)}{f}")
                out.append(f"{g} X{fmt(xx)} Y{fmt(yy)} I{fmt(ci)} J{fmt(cj)}")
            else:
                out.append(f"G1 X{fmt(pts[i][0])} Y{fmt(pts[i][1])}{f}")
        if closed:
            out.append(f"G1 X{fmt(sx)} Y{fmt(sy)}")
        else:
            out.append(f"G1 X{fmt(pts[-1][0])} Y{fmt(pts[-1][1])}" + (f" F{fmt(feed)}" if first else ""))
        out.append("M5")
    return "\n".join(out) + "\n"
