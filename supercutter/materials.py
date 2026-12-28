"""Optional machine/material presets from the user's own MaterialDB.csv (power in %, speed in mm/min).

Columns: Model, Material, Thickness, Action (Cut/Engrave), Power, Speed, Cycles, Remarks. No presets are bundled.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

# next to TheSuperCutter.py, or in the home folder (survives plugin updates)
USER_DBS = (Path(__file__).parent.parent / "MaterialDB.csv", Path.home() / ".supercutter" / "MaterialDB.csv")

_cache: dict = {"key": None, "rows": []}


def _thickness(t: str) -> str:
    t = (t or "").strip()
    if t in ("", "-"):
        return ""
    return t + "mm" if re.fullmatch(r"\d+(\.\d+)?", t) else t


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def load() -> list[dict]:
    path = next((p for p in USER_DBS if p.is_file()), None)
    if path is None:
        return []
    key = (str(path), path.stat().st_mtime)
    if _cache["key"] == key:
        return _cache["rows"]
    rows, seen = [], set()
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if (r.get("Visible") or "true").strip().lower() == "false":
                continue
            row = {
                "model": (r.get("Model") or "").strip(),
                "material": (r.get("Material") or "").strip(),
                "thickness": _thickness(r.get("Thickness")),
                "action": (r.get("Action") or "").strip().capitalize(),
                "power": _num(r.get("Power")),
                "speed": _num(r.get("Speed")),
                "cycles": max(1, int(_num(r.get("Cycles"), 1))),
                "remarks": (r.get("Remarks") or "").strip(),
            }
            k = tuple(row[x] for x in ("model", "material", "thickness", "action", "power", "speed", "cycles"))
            if row["model"] and row["material"] and row["action"] and k not in seen:
                seen.add(k)
                rows.append(row)
    _cache.update(key=key, rows=rows)
    return rows
