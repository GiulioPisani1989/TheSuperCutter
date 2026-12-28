"""Tiny extruder: shapely polygons -> flat-shaded triangle soup for the WebGL viewer."""
from __future__ import annotations

import numpy as np
import shapely
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.polygon import orient


def extrude(poly, thickness: float) -> np.ndarray:
    """Triangles (N, 3, 3) of poly (u, v) extruded along w in [0, thickness]. Outward-facing."""
    tris = []
    parts = poly.geoms if isinstance(poly, MultiPolygon) else [poly]
    for part in parts:
        part = orient(part, 1.0)                       # exterior CCW, holes CW: material on the left
        for tri in shapely.constrained_delaunay_triangles(part).geoms:
            a, b, c = list(orient(tri, 1.0).exterior.coords)[:3]
            tris.append([(*a, thickness), (*b, thickness), (*c, thickness)])      # top, faces +w
            tris.append([(*a, 0), (*c, 0), (*b, 0)])                             # bottom, faces -w
        for ring in (part.exterior, *part.interiors):
            pts = list(ring.coords)
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                if (x0, y0) == (x1, y1):
                    continue
                tris.append([(x0, y0, 0), (x1, y1, 0), (x1, y1, thickness)])
                tris.append([(x0, y0, 0), (x1, y1, thickness), (x0, y0, thickness)])
    return np.array(tris, dtype=float)


def place(tris: np.ndarray, matrix, offset) -> np.ndarray:
    """Apply a 3x3 matrix (columns = where u, v, w go) and an offset; keep outward winding."""
    m = np.asarray(matrix, dtype=float)
    out = tris @ m.T + np.asarray(offset, dtype=float)
    if np.linalg.det(m) < 0:
        out = out[:, [0, 2, 1], :]
    return out


def pack(parts) -> dict:
    """parts: [(triangles, (r, g, b))] -> {"pos": [...], "nor": [...], "col": [...], "bounds": [min, max]}."""
    pos, nor, col = [], [], []
    for tris, rgb in parts:
        if not len(tris):
            continue
        n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        length = np.linalg.norm(n, axis=1, keepdims=True)
        n = np.divide(n, length, out=np.zeros_like(n), where=length > 1e-12)
        pos.append(tris.reshape(-1, 3))
        nor.append(np.repeat(n, 3, axis=0))
        col.append(np.tile(np.asarray(rgb, dtype=float), (len(tris) * 3, 1)))
    if not pos:
        raise ValueError("Nothing to show")
    pos, nor, col = np.vstack(pos), np.vstack(nor), np.vstack(col)
    return {"pos": np.round(pos, 3).ravel().tolist(), "nor": np.round(nor, 2).ravel().tolist(),
            "col": np.round(col, 3).ravel().tolist(),
            "bounds": [pos.min(axis=0).round(2).tolist(), pos.max(axis=0).round(2).tolist()]}
