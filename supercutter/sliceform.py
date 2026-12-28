"""Sliceform (waffle) generator: 3D model -> interlocking laser-cut skeleton.

Pure functions, no GUI and no file access: `run(data, file_type, params)` takes the
model bytes and a dict of parameters and returns strings, so it can also run in
Pyodide (LaserForge). The command line lives in `sliceform_cli.py`.

Conventions (mm, Z up):
- "X" pieces lie on planes x = const and are drawn as (y, z), seen from +X.
- "Y" pieces lie on planes y = const and are drawn as (x, z), seen from -Y.
- At each crossing a height `s` is chosen: the X piece is slotted from `s` up,
  the Y piece from `s` down. Y pieces therefore always drop in from above.
"""
import io
import math

import numpy as np
import shapely
import trimesh
from shapely import affinity
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Polygon, box
from shapely.ops import unary_union

from . import mesh3d
from .gcode import fmt

CUT_COLOR = "#ff0000"
ENGRAVE_COLOR = "#0000ff"

DEFAULTS = {
    "thickness": 3.0,        # material thickness
    "kerf": 0.15,            # width burnt by the beam
    "slot_adjust": 0.0,      # added to the drawn slot width (thickness - kerf)
    "size": 100.0,           # final size along size_axis; None keeps the model size
    "size_axis": "max",      # max | x | y | z
    "pitch": 15.0,           # distance between slices, on both axes
    "pitch_x": None,         # overrides pitch for the X slices
    "pitch_y": None,
    "slices_x": None,        # number of slices, overrides the pitch
    "slices_y": None,
    "sheet_width": 600.0,
    "sheet_height": 400.0,
    "sheet_margin": 5.0,
    "spacing": 2.0,          # minimum gap between nested pieces
    "nest_resolution": 1.0,
    "min_area": 100.0,       # smaller pieces are discarded (mm2)
    "min_width": 3.0,        # anything thinner counts as fragile
    "fragile_action": "thicken",  # thicken | drop | warn
    "label_height": 6.0,
    "simplify": 0.02,
}
_OPTIONAL = {"size", "pitch_x", "pitch_y", "slices_x", "slices_y"}
_CHOICES = {"size_axis": ("max", "x", "y", "z"), "fragile_action": ("thicken", "drop", "warn")}
_MAY_BE_ZERO = {"kerf", "sheet_margin", "spacing", "min_area", "simplify"}
MAX_SLICES = 200
MAX_THICKENING = 5  # attempts on the same slice before giving up


def check_params(params):
    """Fill in the defaults and reject unknown or invalid values."""
    unknown = set(params) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"Parametri sconosciuti: {', '.join(sorted(unknown))}")
    p = {**DEFAULTS, **params}
    for key, value in p.items():
        if key in _CHOICES:
            if value not in _CHOICES[key]:
                raise ValueError(f"{key}: valori ammessi {', '.join(_CHOICES[key])}")
            continue
        if value is None and key in _OPTIONAL:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{key}: serve un numero")
        if key != "slot_adjust" and (value < 0 or (value == 0 and key not in _MAY_BE_ZERO)):
            raise ValueError(f"{key}: deve essere positivo")
    for key in ("slices_x", "slices_y"):
        if p[key] is not None and p[key] != int(p[key]):
            raise ValueError(f"{key}: serve un numero intero")
    if slot_width(p) <= 0:
        raise ValueError("Fessura di larghezza nulla: controlla thickness, kerf e slot_adjust")
    if min(p["sheet_width"], p["sheet_height"]) <= 2 * p["sheet_margin"]:
        raise ValueError("sheet_margin: non resta spazio utile sul foglio")
    return p


def slot_width(p):
    """Drawn width: the beam widens the slot by one kerf, so it ends up as wide as the material."""
    return p["thickness"] - p["kerf"] + p["slot_adjust"]


# --------------------------------------------------------------------- model

def load_mesh(data, file_type, p):
    """Load STL/OBJ bytes, scale to the final size, min corner in the origin.

    Returns (mesh, original min corner, scale).
    """
    file_type = file_type.lower().lstrip(".")
    if file_type not in ("stl", "obj"):
        raise ValueError("Formato non supportato: usa STL oppure OBJ")
    options = {"skip_materials": True} if file_type == "obj" else {}
    mesh = trimesh.load(io.BytesIO(data), file_type=file_type, force="mesh", **options)
    if len(getattr(mesh, "faces", ())) == 0:
        raise ValueError("Il modello non contiene facce")
    extents = mesh.extents
    if min(extents) <= 0:
        raise ValueError("Il modello è piatto: serve un solido")
    reference = max(extents) if p["size_axis"] == "max" else extents["xyz".index(p["size_axis"])]
    corner = mesh.bounds[0].copy()
    scale = p["size"] / reference if p["size"] else 1.0
    mesh.apply_translation(-corner)
    mesh.apply_scale(scale)
    return mesh, corner, scale


def slice_positions(length, pitch, count):
    """Slices centred on the model, at least half a pitch from both ends."""
    if count is None:
        count = max(1, int(length / pitch + 1e-9))
    else:
        count, pitch = int(count), length / count
    if count > MAX_SLICES:
        raise ValueError(f"Troppe fette ({count}): il massimo è {MAX_SLICES}")
    first = (length - (count - 1) * pitch) / 2
    return [first + i * pitch for i in range(count)]


def section(mesh, axis, position, simplify=0.0):
    """Solid region of the mesh on the plane axis = position.

    Uses the non-zero winding rule, so overlapping bodies are merged.
    Returns (geometry, closed); closed is False when the outline has gaps.
    """
    normal = np.zeros(3)
    normal[axis] = 1.0
    origin = np.zeros(3)
    origin[axis] = position + 1e-5  # stay off vertices lying exactly on the plane
    segments, faces = trimesh.intersections.mesh_plane(mesh, normal, origin, return_faces=True)
    if len(segments) == 0:
        return Polygon(), True
    horizontal = 1 - axis
    uv = np.round(segments[:, :, [horizontal, 2]], 5)
    outward = mesh.face_normals[faces][:, horizontal]
    keep = np.any(uv[:, 0] != uv[:, 1], axis=1)
    uv, outward = uv[keep], outward[keep]
    if len(uv) == 0:
        return Polygon(), True

    lines = unary_union(MultiLineString([LineString(s) for s in uv]))
    faces_2d, dangles, cuts, _ = shapely.polygonize_full([lines])
    closed = (dangles.length + cuts.length) < 0.01
    a, b = uv[:, 0], uv[:, 1]
    solid = []
    for face in faces_2d.geoms:
        point = face.representative_point()
        crosses = (a[:, 1] > point.y) != (b[:, 1] > point.y)
        pa, pb, sign = a[crosses], b[crosses], np.sign(outward[crosses])
        u = pa[:, 0] + (point.y - pa[:, 1]) * (pb[:, 0] - pa[:, 0]) / (pb[:, 1] - pa[:, 1])
        if sign[u > point.x].sum() != 0:
            solid.append(face)
    return unary_union(solid).simplify(simplify).buffer(0), closed


# --------------------------------------------------------------------- slots

def _polygons(geometry):
    return [g for g in getattr(geometry, "geoms", [geometry])
            if g.geom_type == "Polygon" and not g.is_empty]


def _z_intervals(region, u, width):
    """Vertical extents of the material inside the slot strip centred on u."""
    x0, z0, x1, z1 = region.bounds
    strip = region.intersection(box(u - width / 2, z0 - 1, u + width / 2, z1 + 1))
    merged = []
    for low, high in sorted((g.bounds[1], g.bounds[3]) for g in _polygons(strip)):
        if merged and low <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], high)
        else:
            merged.append([low, high])
    return merged


def _overlaps(first, second):
    pairs = ((max(a[0], b[0]), min(a[1], b[1])) for a in first for b in second)
    return [(low, high) for low, high in pairs if high - low > 0.01]


def find_crossings(regions, positions, width):
    """Return {(i, j): (split height, number of separate intervals)}."""
    crossings = {}
    for i, x in enumerate(positions[0]):
        for j, y in enumerate(positions[1]):
            region_x, region_y = regions[0, i], regions[1, j]
            if region_x.is_empty or region_y.is_empty:
                continue
            common = _overlaps(_z_intervals(region_x, y, width), _z_intervals(region_y, x, width))
            if common:
                low, high = max(common, key=lambda c: c[1] - c[0])
                crossings[i, j] = ((low + high) / 2, len(common))
    return crossings


def cut_slots(regions, positions, crossings, width):
    """Subtract the slots. They run to infinity, so nothing blocks the assembly."""
    slots = {key: [] for key in regions}
    far = 1e5
    for (i, j), (split, _) in crossings.items():
        x, y = positions[0][i], positions[1][j]
        slots[0, i].append(box(y - width / 2, split, y + width / 2, far))
        slots[1, j].append(box(x - width / 2, -far, x + width / 2, split))
    return {key: region.difference(unary_union(slots[key])) if slots[key] else region
            for key, region in regions.items()}


def _thin_parts(geometry, width):
    """Parts of the shape narrower than width, ignoring sharp corners."""
    # Reopen slightly more than eroded, otherwise curved outlines leave slivers.
    opened = geometry.buffer(-width / 2).buffer(width / 2 + 0.02)
    return [g for g in _polygons(geometry.difference(opened)) if g.area > 0.25 * width ** 2]


def _necks(polygon, width):
    """Parts narrower than width that join two solid parts (or the whole piece, if all thin)."""
    core = [c for c in _polygons(polygon.buffer(-width / 2)) if c.area > 0.02 * polygon.area]
    if not core:
        return [polygon]
    if len(core) == 1:
        return []
    solid = [c.buffer(width / 2 + 0.01) for c in core]
    rest = _polygons(polygon.difference(unary_union(solid)))
    return [g for g in rest if sum(g.distance(s) < 0.05 for s in solid) > 1]


def _thicken(region, thin, width):
    """Grow the thin parts by half of width per side, never below the base of the model."""
    grown = unary_union([region, *(g.buffer(width / 2) for g in thin)])
    return grown.intersection(box(-1e5, 0, 1e5, 1e5))


def _defect(polygon, has_joint, p):
    """Reason why a piece cannot be used, or None."""
    if polygon.area < p["min_area"]:
        return "small", "troppo piccolo"
    if not has_joint:
        return "loose", "nessun incastro lo tiene"
    if _necks(polygon, p["min_width"]):
        return "fragile", f"più sottile di {p['min_width']:g} mm"
    return None


def build_pieces(mesh, p):
    """Slice, slot and filter. Returns (pieces, positions, discarded, warnings)."""
    warnings = []
    if not mesh.is_watertight:
        warnings.append("Il modello non è chiuso (non watertight): controlla le sagome.")
    size = mesh.extents
    width = slot_width(p)
    positions = []
    for axis, name in enumerate("xy"):
        pos = slice_positions(size[axis], p[f"pitch_{name}"] or p["pitch"], p[f"slices_{name}"])
        gap = pos[1] - pos[0] if len(pos) > 1 else size[axis]
        if gap < width + p["min_width"]:
            raise ValueError(f"Fette {name.upper()} troppo fitte: passo {gap:.1f} mm, "
                             f"minimo {width + p['min_width']:.1f} mm")
        positions.append(pos)

    regions = {}
    for axis in (0, 1):
        for i, position in enumerate(positions[axis]):
            region, closed = section(mesh, axis, position, p["simplify"])
            regions[axis, i] = region
            if not closed:
                warnings.append(f"{'XY'[axis]}{i + 1}: contorno aperto nel modello, sagoma incompleta.")

    # Thin parts of the model itself (legs, ears, muzzles), before the slots.
    thickened = {}
    if p["fragile_action"] != "drop":
        for (axis, i), region in regions.items():
            solid = unary_union([g for g in _polygons(region) if g.area >= p["min_area"]])
            thin = [] if solid.is_empty else _thin_parts(solid, p["min_width"])
            thin = [g for g in thin if g.area > p["min_width"] ** 2]
            if thin and p["fragile_action"] == "thicken":
                regions[axis, i] = _thicken(region, thin, p["min_width"])
                thickened[axis, i] = 0
            elif thin:
                warnings.append(f"{'XY'[axis]}{i + 1}: {len(thin)} parti più sottili di {p['min_width']:g} mm.")

    # Discarding a piece removes its slots from the others, so repeat until stable.
    fragile_kept = {}
    discarded = []
    while True:
        crossings = find_crossings(regions, positions, width + p["kerf"])
        cut = cut_slots(regions, positions, crossings, width)
        changed = False
        fragile_kept.clear()
        for (axis, i), region in cut.items():
            for polygon in _polygons(region):
                joints = _joints_of(polygon, axis, i, crossings, positions, width)
                defect = _defect(polygon, bool(joints), p)
                if defect is None:
                    continue
                kind, reason = defect
                name = f"{'XY'[axis]}{i + 1}"
                if kind == "fragile" and p["fragile_action"] == "warn":
                    fragile_kept[name] = f"{name}: pezzo fragile, {reason}."
                    continue
                if kind == "fragile" and p["fragile_action"] == "thicken" \
                        and thickened.get((axis, i), 0) < MAX_THICKENING:
                    regions[axis, i] = _thicken(regions[axis, i], _necks(polygon, p["min_width"]), p["min_width"])
                    thickened[axis, i] = thickened.get((axis, i), 0) + 1
                    changed = True
                    break  # the shape has changed: cut this slice again
                # Without its main part a section is useless: drop all of it, not just the fragment.
                inside = polygon.representative_point()
                whole = next((g for g in _polygons(regions[axis, i]) if g.contains(inside)), polygon)
                if polygon.area > 0.3 * whole.area:
                    polygon = whole
                remaining = regions[axis, i].difference(polygon.buffer(1e-4))
                remaining = unary_union([g for g in _polygons(remaining) if g.area > 1e-2])
                regions[axis, i] = remaining
                changed = True
                if polygon.area > 1:
                    c = polygon.centroid
                    discarded.append({"slice": name, "u": round(c.x, 1), "z": round(c.y, 1),
                                      "area": round(polygon.area, 1), "reason": reason})
        if not changed:
            break
    for reason in sorted({d["reason"] for d in discarded}):
        hit = [d["slice"] for d in discarded if d["reason"] == reason]
        warnings.append(f"Scartati {len(hit)} pezzi, {reason}: " +
                        ", ".join(f"{n} (x{hit.count(n)})" if hit.count(n) > 1 else n for n in dict.fromkeys(hit)) + ".")
    warnings.extend(fragile_kept.values())
    names = [f"{'XY'[axis]}{i + 1}" for axis, i in sorted(thickened) if not cut[axis, i].is_empty]
    if names:
        warnings.append(f"Parti sottili ingrossate su: {', '.join(names)}.")

    pieces = []
    for (axis, i), region in cut.items():
        polygons = sorted(_polygons(region), key=lambda g: (g.bounds[0], g.bounds[1]))
        for n, polygon in enumerate(polygons, 1):
            name = f"{'XY'[axis]}{i + 1}" + (f".{n}" if len(polygons) > 1 else "")
            pieces.append({"id": name, "axis": axis, "index": i, "position": positions[axis][i],
                           "polygon": polygon,
                           "joints": _joints_of(polygon, axis, i, crossings, positions, width)})
    if not pieces:
        raise ValueError("Nessun pezzo utilizzabile: aumenta size o riduci pitch, min_area, min_width.")

    partial = [f"X{i + 1}/Y{j + 1}" for (i, j), (_, count) in crossings.items() if count > 1]
    if partial:
        warnings.append("Vuoti in altezza, incastro su un solo tratto: " + ", ".join(partial) + ".")
    teeth = [q["id"] for q in pieces if any(
        g.area > p["min_width"] ** 2 for g in _thin_parts(q["polygon"], p["min_width"]))]
    if teeth:
        warnings.append(f"Denti sottili accanto alle fessure, maneggia con cura: {', '.join(teeth)}.")
    loose = _unlocked(pieces)
    if loose:
        warnings.append(f"Non bloccati dallo scheletro, da incollare o togliere: {', '.join(loose)}.")
    return pieces, positions, discarded, warnings


def _joints_of(polygon, axis, index, crossings, positions, width):
    """Crossings where this polygon holds the other piece: slot bottom and both walls."""
    found = []
    for (i, j), (split, _) in crossings.items():
        if (i, j)[axis] != index:
            continue
        u = positions[1 - axis][(i, j)[1 - axis]]
        up = 1 if axis == 0 else -1  # direction in which the slot opens
        bottom = shapely.Point(u, split - 0.05 * up)
        walls = [shapely.Point(u + side * (width / 2 + 0.05), split + 0.3 * up) for side in (-1, 1)]
        if all(polygon.contains(point) for point in (bottom, *walls)):
            found.append((i, j))
    return found


def _unlocked(pieces):
    """Ids outside the largest group of pieces that lock each other from both sides."""
    parent = list(range(len(pieces)))

    def root(n):
        while parent[n] != n:
            n = parent[n]
        return n

    owner = {}
    for n, piece in enumerate(pieces):
        for joint in piece["joints"]:
            if joint in owner:
                parent[root(n)] = root(owner[joint])
            else:
                owner[joint] = n
    roots = [root(n) for n in range(len(pieces))]
    largest = max(set(roots), key=roots.count)
    return [piece["id"] for piece, r in zip(pieces, roots) if r != largest]


# -------------------------------------------------------------------- labels

# Single-stroke font on a 4 x 6 grid, origin bottom left.
_FONT = {
    "0": [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)]],
    "1": [[(1, 5), (2, 6), (2, 0)], [(1, 0), (3, 0)]],
    "2": [[(0, 6), (4, 6), (4, 3), (0, 3), (0, 0), (4, 0)]],
    "3": [[(0, 6), (4, 6), (4, 0), (0, 0)], [(1, 3), (4, 3)]],
    "4": [[(0, 6), (0, 3), (4, 3)], [(4, 6), (4, 0)]],
    "5": [[(4, 6), (0, 6), (0, 3), (4, 3), (4, 0), (0, 0)]],
    "6": [[(4, 6), (0, 6), (0, 0), (4, 0), (4, 3), (0, 3)]],
    "7": [[(0, 6), (4, 6), (1.5, 0)]],
    "8": [[(0, 0), (4, 0), (4, 6), (0, 6), (0, 0)], [(0, 3), (4, 3)]],
    "9": [[(4, 3), (0, 3), (0, 6), (4, 6), (4, 0), (0, 0)]],
    "X": [[(0, 0), (4, 6)], [(0, 6), (4, 0)]],
    "Y": [[(0, 6), (2, 3), (4, 6)], [(2, 3), (2, 0)]],
    ".": [[(1.5, 0), (2.5, 0)]],
    "-": [[(0.5, 3), (3.5, 3)]],
    "+": [[(0.5, 3), (3.5, 3)], [(2, 1.5), (2, 4.5)]],
}


def text_strokes(text, height):
    """Strokes of the text, centred on the origin."""
    unit = height / 6
    total = (len(text) * 6 - 2) * unit
    return [[(x * unit + n * 6 * unit - total / 2, y * unit - height / 2) for x, y in stroke]
            for n, char in enumerate(text) for stroke in _FONT[char]]


def place_label(polygon, text, height):
    """Biggest label (up to `height`) that fits inside the piece, or None."""
    for h in (height, height * 0.75, height * 0.5, height * 0.35):
        if h < 1.5 and h != height:
            break
        half_w, half_h = (len(text) * 6 - 2) * h / 12 + 1, h / 2 + 1
        x0, y0, x1, y1 = polygon.bounds
        xs = np.linspace(x0 + half_w, x1 - half_w, 25) if x1 - x0 > 2 * half_w else []
        ys = np.linspace(y0 + half_h, y1 - half_h, 25) if y1 - y0 > 2 * half_h else []
        if len(xs) == 0 or len(ys) == 0:
            continue
        gx, gy = (g.ravel() for g in np.meshgrid(xs, ys))
        shapely.prepare(polygon)
        fits = shapely.contains(polygon, shapely.box(gx - half_w, gy - half_h, gx + half_w, gy + half_h))
        if fits.any():
            c = polygon.centroid
            best = np.where(fits, np.hypot(gx - c.x, gy - c.y), np.inf).argmin()
            return [[(x + gx[best], y + gy[best]) for x, y in s] for s in text_strokes(text, h)]
    return None


# ------------------------------------------------------------------- nesting

def nest(pieces, p):
    """True-shape bottom-left nesting on a grid. Adds sheet/placed/label_placed to each piece.

    Pieces are rasterised after growing them by spacing/2 plus half a cell diagonal:
    two disjoint masks guarantee the requested spacing.
    """
    res = p["nest_resolution"]
    grow = p["spacing"] / 2 + res * 0.7072
    pad = math.ceil(grow / res)
    usable_w = p["sheet_width"] - 2 * p["sheet_margin"]
    usable_h = p["sheet_height"] - 2 * p["sheet_margin"]
    cols, rows = int(usable_w / res) + 2 * pad + 1, int(usable_h / res) + 2 * pad + 1
    if cols * rows > 4_000_000:
        raise ValueError("Foglio troppo grande per nest_resolution: aumenta nest_resolution")
    sheets = []  # occupancy grids

    for piece in sorted(pieces, key=lambda q: -q["polygon"].area):
        options = []
        for angle in (0, 90, 180, 270):
            shape = affinity.rotate(piece["polygon"], angle, origin=(0, 0))
            x0, y0, x1, y1 = shape.bounds
            w, h = x1 - x0, y1 - y0
            if w > usable_w + 1e-9 or h > usable_h + 1e-9:
                continue
            grown = affinity.translate(shape, -x0, -y0).buffer(grow)
            shapely.prepare(grown)
            nx, ny = math.ceil(w / res) + 2 * pad + 1, math.ceil(h / res) + 2 * pad + 1
            gx, gy = np.meshgrid((np.arange(nx) - pad) * res, (np.arange(ny) - pad) * res)
            mask = shapely.contains_xy(grown, gx, gy)
            # number of grid offsets that keep the piece inside the usable area
            steps = int((usable_w - w) / res + 1e-9) + 1, int((usable_h - h) / res + 1e-9) + 1
            options.append((angle, x0, y0, h, mask, steps))
        if not options:
            raise ValueError(f"Il pezzo {piece['id']} non entra nel foglio: riduci size o usa un foglio più grande")

        best = None
        for number in range(len(sheets) + 1):
            if number == len(sheets):
                sheets.append(np.zeros((rows, cols), dtype=bool))
            spectrum = np.fft.rfft2(sheets[number])
            for option in options:
                angle, x0, y0, h, mask, (sx, sy) = option
                small = mask[:rows, :cols]
                hits = np.fft.irfft2(spectrum * np.conj(np.fft.rfft2(small, s=(rows, cols))), s=(rows, cols))
                free = np.argwhere(hits[:sy, :sx] < 0.5)
                if len(free):
                    row, col = free[0]
                    score = (row * res + h, col)
                    if best is None or score < best[0]:
                        best = (score, number, option, row, col)
            if best:
                break
        _, number, (angle, x0, y0, _, mask, _), row, col = best
        small = mask[:rows - row, :cols - col]
        sheets[number][row:row + small.shape[0], col:col + small.shape[1]] |= small
        dx = p["sheet_margin"] + col * res - x0
        dy = p["sheet_margin"] + row * res - y0

        def move(geometry):
            return affinity.translate(affinity.rotate(geometry, angle, origin=(0, 0)), dx, dy)

        piece["sheet"] = number
        piece["angle"] = angle
        piece["placed"] = move(piece["polygon"])
        piece["label_placed"] = [list(move(LineString(s)).coords) for s in piece["label"] or []]
    return len(sheets)


# -------------------------------------------------------------------- output

def _path(points, closed, height):
    """SVG path data; Y is flipped because SVG points down."""
    points = list(points)[:-1] if closed else list(points)
    return "M" + " L".join(f"{x:.3f},{height - y:.3f}" for x, y in points) + (" Z" if closed else "")


def sheet_svg(pieces, number, p):
    """One sheet, 1 user unit = 1 mm: engraving first, then holes, then outlines."""
    w, h = p["sheet_width"], p["sheet_height"]
    mine = [q for q in pieces if q["sheet"] == number]
    mine.sort(key=lambda q: (round(q["placed"].bounds[1] / 20), q["placed"].bounds[0]))

    def element(d, color):
        return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="0.1"/>'

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:g}mm" height="{h:g}mm" viewBox="0 0 {w:g} {h:g}">',
           '<g id="engrave">']
    out += [element(_path(s, False, h), ENGRAVE_COLOR) for q in mine for s in q["label_placed"]]
    out += ["</g>", '<g id="cut">']
    for q in mine:
        rings = [*q["placed"].interiors, q["placed"].exterior]
        out += [element(_path(r.coords, True, h), CUT_COLOR) for r in rings]
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


def slot_test_svg(p):
    test, sheet_params = slot_test_piece(p)
    return sheet_svg([test], 0, sheet_params)


def slot_test_piece(p):
    """Comb with 5 slots; the number under each one is the slot_adjust value to use."""
    pitch, height, depth = max(20.0, p["thickness"] + 15), 40.0, 22.0
    piece = box(5, 5, 5 + 5 * pitch, 5 + height)
    strokes = []
    for n, step in enumerate((-0.2, -0.1, 0.0, 0.1, 0.2)):
        adjust = round(p["slot_adjust"] + step, 3)
        width = slot_width({**p, "slot_adjust": adjust})
        if width <= 0:
            continue
        u = 5 + (n + 0.5) * pitch
        piece = piece.difference(box(u - width / 2, 5 + height - depth, u + width / 2, 100))
        text = f"{adjust:+g}" if adjust else "0"
        size = min(4.0, 12 * (pitch - 3) / (len(text) * 6 - 2) / 2)
        strokes += [[(x + u, y + 13) for x, y in s] for s in text_strokes(text, size)]
    test = {"sheet": 0, "placed": piece, "label_placed": strokes}
    return test, {**p, "sheet_width": 5 * pitch + 10, "sheet_height": height + 10}


def pieces_svg(pieces, corner, scale, p):
    """Pieces in model coordinates with data-* attributes, for tools that rebuild the model in 3D.

    This is the input format of design-factory/laser-slices/render_assembly.py. The
    coordinates match the source model only when it was not rescaled.
    """
    out, x_cursor, height = [], 5, max(q["polygon"].bounds[3] for q in pieces) + 10
    slices = {}
    for q in pieces:  # separate pieces of the same slice go in one group
        slices.setdefault((q["axis"], q["index"]), []).append(q)
    for (axis, i), group in slices.items():
        q = {"id": f"{'XY'[axis]}{i + 1}", "axis": axis, "position": group[0]["position"]}
        u0, v0 = corner[1 - axis] * scale, corner[2] * scale
        shape = affinity.translate(MultiPolygon([g["polygon"] for g in group]), u0, v0)
        d = " ".join(_path(ring.coords, True, 0) for g in shape.geoms for ring in (g.exterior, *g.interiors))
        left, _, right, _ = shape.bounds
        out.append(f'<g data-piece="{q["id"]}" data-axis="{"xy"[q["axis"]]}" '
                   f'data-pos="{q["position"] + corner[q["axis"]] * scale:.3f}" data-thickness="{p["thickness"]:g}" '
                   f'transform="translate({x_cursor - left:.3f} {height - 5 + v0:.3f})"><path d="{d}"/></g>')
        x_cursor += right - left + 5
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{x_cursor:.0f}mm" height="{height:.0f}mm" '
            f'viewBox="0 0 {x_cursor:.0f} {height:.0f}" fill="none" stroke="{CUT_COLOR}" stroke-width="0.1">\n'
            + "\n".join(out) + "\n</svg>\n")


def assembly_svg(pieces, positions, size):
    """Assembly sheet: plan of the slices, axonometric view and instructions."""
    scale = 300 / max(size)
    colors = ("#e0a458", "#5b8e7d")
    out = []

    def text(x, y, s, px=13, anchor="middle", color="#222", weight="normal"):
        out.append(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{px}" text-anchor="{anchor}" '
                   f'fill="{color}" font-weight="{weight}">{s}</text>')

    # Plan: X slices are vertical lines, Y slices horizontal, y grows upwards.
    left, top = 70, 100
    plan_w, plan_h = size[0] * scale, size[1] * scale
    text(left, 48, "Pianta (vista dall'alto)", 16, "start", weight="bold")
    out.append(f'<rect x="{left}" y="{top}" width="{plan_w:.1f}" height="{plan_h:.1f}" fill="none" '
               'stroke="#bbb" stroke-dasharray="4 4"/>')
    named = {}
    for q in pieces:
        named.setdefault((q["axis"], q["index"]), []).append(q)
    for (axis, i), group in named.items():
        at = positions[axis][i] * scale
        for q in group:
            a, b = q["polygon"].bounds[0] * scale, q["polygon"].bounds[2] * scale
            line = (left + at, top + plan_h - a, left + at, top + plan_h - b) if axis == 0 else \
                   (left + a, top + plan_h - at, left + b, top + plan_h - at)
            out.append('<line x1="{:.1f}" y1="{:.1f}" x2="{:.1f}" y2="{:.1f}" '.format(*line) +
                       f'stroke="{colors[axis]}" stroke-width="4"/>')
        if axis == 0:
            text(left + at, top - 8, f"X{i + 1}", 11, weight="bold")
        else:
            text(left - 22, top + plan_h - at + 4, f"Y{i + 1}", 11, weight="bold")

    # Axonometric view from (+x, -y, +z). Every piece is split at the crossings,
    # so that sorting the strips by depth draws them correctly.
    c30, s30 = math.cos(math.radians(30)), 0.5
    origin_x, base = left + plan_w + 90, top + (size[2] + (size[0] + size[1]) * s30) * scale

    def project(x, y, z):
        return origin_x + (x + y) * c30 * scale, base - (z + (y - x) * s30 + size[0] * s30) * scale

    strips = []
    for q in pieces:
        axis, at = q["axis"], q["position"]
        limits = [-1e4, *positions[1 - axis], 1e4]
        for a, b in zip(limits, limits[1:]):
            window = box(a, -1e4, b, 1e4)
            for part in _polygons(q["polygon"].intersection(window)):
                u = (max(a, part.bounds[0]) + min(b, part.bounds[2])) / 2
                x, y = (at, u) if axis == 0 else (u, at)
                to_3d = (lambda u, z, at=at: (at, u, z)) if axis == 0 else (lambda u, z, at=at: (u, at, z))
                edges = part.boundary.intersection(q["polygon"].boundary)
                strips.append((x - y, axis, part, edges, to_3d))
    for _, axis, part, edges, to_3d in sorted(strips, key=lambda s: s[0]):
        d = " ".join("M" + " L".join("{:.1f},{:.1f}".format(*project(*to_3d(*c))) for c in ring.coords) + "Z"
                     for ring in (part.exterior, *part.interiors))
        out.append(f'<path d="{d}" fill="{colors[axis]}" stroke="{colors[axis]}" stroke-width="0.5" fill-rule="evenodd"/>')
        for line in getattr(edges, "geoms", [edges]):
            if line.geom_type == "LineString":
                points = " ".join("{:.1f},{:.1f}".format(*project(*to_3d(*c))) for c in line.coords)
                out.append(f'<polyline points="{points}" fill="none" stroke="#333" stroke-width="0.8"/>')
    text(origin_x, 48, "Montato", 16, "start", weight="bold")

    width = max(760, origin_x + (size[0] + size[1]) * c30 * scale + 30)
    y = max(top + plan_h, base) + 45
    count = [sum(q["axis"] == a for q in pieces) for a in (0, 1)]
    ids = [", ".join(q["id"] for q in pieces if q["axis"] == a) for a in (0, 1)]
    for line in (
        f"1. Metti in piedi i {count[0]} pezzi X con le fessure in alto, nell'ordine della pianta.",
        f"2. Infila dall'alto i {count[1]} pezzi Y, con le fessure in basso.",
        "3. Numeri dritti: gli X si leggono da destra (+X), gli Y dal basso della pianta (-Y).",
        "4. Premi a fondo: i bordi devono finire a filo.",
    ):
        text(left, y, line, 14, "start")
        y += 22
    for label, names in zip("XY", ids):
        words, row = names.split(" "), f"Pezzi {label}:"
        for word in words:
            if len(row) + len(word) > 95:
                text(left, y, row, 12, "start", "#555")
                y, row = y + 17, "   "
            row += " " + word
        text(left, y, row, 12, "start", "#555")
        y += 17
    height = y + 10
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
            f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="sans-serif">\n'
            f'<rect width="100%" height="100%" fill="#fff"/>\n' + "\n".join(out) + "\n</svg>\n")


def run(data, file_type, params):
    """Whole job. Returns {"sheets": [svg], "assembly": svg, "slot_test": svg, "pieces_svg": svg, "report": dict, ...}."""
    p = check_params(params)
    mesh, corner, scale = load_mesh(data, file_type, p)
    pieces, positions, discarded, warnings = build_pieces(mesh, p)
    for piece in pieces:
        piece["label"] = place_label(piece["polygon"], piece["id"], p["label_height"])
        if piece["label"] is None:
            warnings.append(f"{piece['id']}: il numero non ci sta, pezzo senza incisione.")
    sheet_count = nest(pieces, p)
    size = [float(v) for v in mesh.extents]
    report = {
        "params": p,
        "model_size": [round(v, 2) for v in size],
        "slot_width": round(slot_width(p), 3),  # as drawn
        "slot_width_after_cut": round(slot_width(p) + p["kerf"], 3),
        "sheet_count": sheet_count,
        "cut_length_mm": round(sum(q["polygon"].length for q in pieces), 1),
        "pieces": [{
            "id": q["id"],
            "sheet": q["sheet"] + 1,
            "position": round(q["position"], 3),
            "width": round(q["polygon"].bounds[2] - q["polygon"].bounds[0], 2),
            "height": round(q["polygon"].bounds[3] - q["polygon"].bounds[1], 2),
            "joins": [f"{'YX'[q['axis']]}{joint[1 - q['axis']] + 1}" for joint in q["joints"]],
        } for q in pieces],
        "discarded": discarded,
        "warnings": warnings,
    }
    return {"sheets": [sheet_svg(pieces, n, p) for n in range(sheet_count)],
            "assembly": assembly_svg(pieces, positions, size),
            "slot_test": slot_test_svg(p),
            "pieces_svg": pieces_svg(pieces, corner, scale, p),
            "report": report, "pieces": pieces}


# ------------------------------------------------------------------- G-code

def sheet_gcode(pieces, number, eng, cut):
    """G-code for one sheet: engrave the numbers first, then cut holes before outlines.

    eng / cut: {"power": S, "feed": F, "passes": n}. Coordinates are already in machine
    orientation (Y up), the same ones sheet_svg draws flipped.
    """
    mine = [q for q in pieces if q["sheet"] == number]
    mine.sort(key=lambda q: (round(q["placed"].bounds[1] / 20), q["placed"].bounds[0]))
    out = ["G21 ( mm )", "G90 ( absolute )", "M5"]

    def stroke(points, setting):
        pts = list(points)
        out.append(f"G0 X{fmt(pts[0][0])} Y{fmt(pts[0][1])}")
        out.append(f"M3 S{fmt(setting['power'])}")
        out.append(f"G1 X{fmt(pts[1][0])} Y{fmt(pts[1][1])} F{fmt(setting['feed'])}")
        out.extend(f"G1 X{fmt(x)} Y{fmt(y)}" for x, y in pts[2:])
        out.append("M5")

    out.append("( engrave: piece numbers )")
    for _ in range(eng["passes"]):
        for q in mine:
            for s in q["label_placed"]:
                if len(s) > 1:
                    stroke(s, eng)
    out.append("( cut )")
    for _ in range(cut["passes"]):
        for q in mine:
            for ring in [*q["placed"].interiors, q["placed"].exterior]:
                stroke(ring.coords, cut)
    out += ["G0 X0 Y0", "M5"]
    return "\n".join(out) + "\n"


def assembled_mesh(pieces, thickness):
    """The finished skeleton at real thickness; each slice is centred on its position."""
    parts = []
    for q in pieces:
        at = q["position"] - thickness / 2
        if q["axis"] == 0:      # drawn as (y, z), thickness along x
            m, off, rgb = [[0, 1, 0], [0, 0, 1], [1, 0, 0]], (at, 0, 0), (0.88, 0.66, 0.35)
        else:                   # drawn as (x, z), thickness along y
            m, off, rgb = [[1, 0, 0], [0, 0, 1], [0, 1, 0]], (0, at, 0), (0.62, 0.74, 0.52)
        # m = images of u, v, w (the matrix columns)
        parts.append((mesh3d.place(mesh3d.extrude(q["polygon"], thickness), np.array(m).T, off), rgb))
    return mesh3d.pack(parts)
