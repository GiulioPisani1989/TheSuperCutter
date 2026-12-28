"""Headless command line for TheSuperCutter: the same generators as the GUI, files in / files out.

    python -m supercutter.cli box --width 100 --depth 80 --height 60 --lid closed --image front=logo.png --out out/
    python -m supercutter.cli sliceform --model model.stl --size 120 --pitch 10 --out out/
    python -m supercutter.cli rect --width 80 --height 50 --corner 5 --out out/
    python -m supercutter.cli circle --diameter 60 --out out/
    python -m supercutter.cli engrave --image photo.jpg --width 100 --out out/
    python -m supercutter.cli minis --image fig.png --height 50 --out out/
    python -m supercutter.cli svg --svg drawing.svg --width 100 --out out/
    python -m supercutter.cli gui

Every command except gui writes .nc G-code files plus preview files and prints a JSON summary on the last line.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import boxes, engrave, gcode, minis, shapes, sliceform, vectorize


def _laser(a, cut=(729, 110, 3), eng=(190, 2200, 1)):
    return (dict(power=a.cut_power or cut[0], feed=a.cut_feed or cut[1], passes=a.cut_passes or cut[2]),
            dict(pmin=0, pmax=a.eng_power or eng[0], feed=a.eng_feed or eng[1], spacing=a.line_gap, passes=a.eng_passes or eng[2]))


def _write(out: Path, name: str, text: str, files: list):
    path = out / name
    path.write_text(text, encoding="utf-8")
    a = gcode.analyze(text)
    files.append({"file": str(path), "width_mm": a["width"], "height_mm": a["height"], "cut_length_mm": a["cut_length"],
                  "minutes": a["minutes"]})


def render_png(mesh: dict, path: Path, title: str = "", size=(960, 720), yaw=-0.7, pitch=0.5):
    """Picture of a mesh from the viewer: small numpy z-buffer rasteriser, flat shading, 2x supersampling."""
    import numpy as np
    from PIL import Image
    pos = np.array(mesh["pos"], dtype=float).reshape(-1, 3, 3)
    nor = np.array(mesh["nor"], dtype=float).reshape(-1, 3, 3)[:, 0]
    col = np.array(mesh["col"], dtype=float).reshape(-1, 3, 3)[:, 0]
    lo, hi = np.array(mesh["bounds"][0]), np.array(mesh["bounds"][1])
    ctr, rad = (lo + hi) / 2, np.linalg.norm(hi - lo) / 2
    cp, sp, cy, sy = np.cos(pitch), np.sin(pitch), np.cos(yaw), np.sin(yaw)
    zc = np.array([cp * sy, -cp * cy, sp])                      # camera looks along -zc
    xc = np.array([cy, sy, 0.0]); yc = np.cross(zc, xc)
    W, H = size[0] * 2, size[1] * 2
    scale = min(W, H) / (rad * 2.25)
    rel = pos - ctr
    sx = rel @ xc * scale + W / 2; sy_ = H / 2 - rel @ yc * scale; sz = rel @ zc          # larger sz = nearer
    light = np.array([-0.4, -0.6, 0.8]); light /= np.linalg.norm(light)
    shade = 0.36 + 0.62 * np.clip(nor @ light, 0, 1) + 0.14 * np.clip(nor[:, 1], 0, 1)
    rgb = np.clip(col * shade[:, None], 0, 1)
    img = np.full((H, W, 3), (9, 11, 16), dtype=float) / 255 if False else np.ones((H, W, 3))
    zbuf = np.full((H, W), -1e18)
    facing = (nor @ zc) > -0.2                                    # skip clearly back-facing faces
    for t in np.nonzero(facing)[0]:
        x, y, z = sx[t], sy_[t], sz[t]
        x0, x1 = max(int(np.floor(x.min())), 0), min(int(np.ceil(x.max())) + 1, W)
        y0, y1 = max(int(np.floor(y.min())), 0), min(int(np.ceil(y.max())) + 1, H)
        if x0 >= x1 or y0 >= y1:
            continue
        d = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
        if abs(d) < 1e-9:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        l0 = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / d
        l1 = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / d
        l2 = 1 - l0 - l1
        inside = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
        depth = l0 * z[0] + l1 * z[1] + l2 * z[2]
        sub = zbuf[y0:y1, x0:x1]
        win = inside & (depth > sub)
        sub[win] = depth[win]
        img[y0:y1, x0:x1][win] = rgb[t]
    for d in mesh.get("decals", []):                                # engraved pictures
        import base64, io
        tex = np.asarray(Image.open(io.BytesIO(base64.b64decode(d["png"].split(",", 1)[1]))).convert("RGBA"), dtype=float) / 255
        th, tw = tex.shape[:2]
        q = (np.array(d["quad"], dtype=float).reshape(4, 3) - ctr)
        qx, qy, qz = q @ xc * scale + W / 2, H / 2 - q @ yc * scale, q @ zc
        for tri, uvs in (((0, 1, 2), ((0, 1), (1, 1), (1, 0))), ((0, 2, 3), ((0, 1), (1, 0), (0, 0)))):
            x, y, z = qx[list(tri)], qy[list(tri)], qz[list(tri)]
            uv = np.array(uvs, dtype=float)
            x0, x1 = max(int(np.floor(x.min())), 0), min(int(np.ceil(x.max())) + 1, W)
            y0, y1 = max(int(np.floor(y.min())), 0), min(int(np.ceil(y.max())) + 1, H)
            dd = (y[1] - y[2]) * (x[0] - x[2]) + (x[2] - x[1]) * (y[0] - y[2])
            if x0 >= x1 or y0 >= y1 or abs(dd) < 1e-9:
                continue
            gx, gy = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
            l0 = ((y[1] - y[2]) * (gx - x[2]) + (x[2] - x[1]) * (gy - y[2])) / dd
            l1 = ((y[2] - y[0]) * (gx - x[2]) + (x[0] - x[2]) * (gy - y[2])) / dd
            l2 = 1 - l0 - l1
            inside = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6)
            depth = l0 * z[0] + l1 * z[1] + l2 * z[2]
            win = inside & (depth >= zbuf[y0:y1, x0:x1] - 0.4)
            uu = np.clip((l0 * uv[0, 0] + l1 * uv[1, 0] + l2 * uv[2, 0]) * (tw - 1), 0, tw - 1).astype(int)
            vv = np.clip((l0 * uv[0, 1] + l1 * uv[1, 1] + l2 * uv[2, 1]) * (th - 1), 0, th - 1).astype(int)
            texel = tex[vv, uu]
            a = (texel[..., 3] * win)[..., None]
            region = img[y0:y1, x0:x1]
            region[:] = region * (1 - a) + texel[..., :3] * a
    pic = Image.fromarray((img * 255).astype("uint8")).resize(size, Image.LANCZOS)
    if title:
        from PIL import ImageDraw
        ImageDraw.Draw(pic).text((12, 10), title, fill=(60, 60, 60))
    pic.save(path)


def cmd_box(a, out, files):
    images = {}
    for spec in a.image or []:
        face, _, rest = spec.partition("=")
        m = re.fullmatch(r"(.*?)(?::(\d+(?:\.\d+)?))?(?::(\d+))?", rest)      # path[:scale%[:rotation]] (C:\ safe)
        bits = [m.group(1), *[g for g in m.groups()[1:] if g is not None]]
        if face not in boxes.FACES:
            raise SystemExit(f"--image face must be one of {', '.join(boxes.FACES)}")
        images[face] = {"data": Path(bits[0]).read_bytes(), "scale": float(bits[1]) / 100 if len(bits) > 1 else 1.0,
                        "rot": int(bits[2]) if len(bits) > 2 else 0}
    res = boxes.build(a.width, a.depth, a.height, a.thickness, a.kerf, a.finger, a.lid, sheet_w=a.sheet_width,
                      sheet_h=a.sheet_height, gap=a.gap, images=images)
    cut, eng = _laser(a)
    for n in range(res["sheets"]):
        _write(out, f"box_sheet_{n + 1}.nc", boxes.sheet_gcode(res, n, eng, cut), files)
        (out / f"box_layout_{n + 1}.svg").write_text(boxes.preview_svg(res, n), encoding="utf-8")
    render_png(boxes.assembled_mesh(res), out / "box_3d.png", " x ".join(f"{v:g}" for v in res["outside"]) + " mm")
    return {"sheets": res["sheets"], "outside_mm": res["outside"], "panels": [it["name"] for it in res["placed"]], "warnings": res["warnings"]}


def cmd_sliceform(a, out, files):
    import trimesh
    if a.model.startswith("demo:"):
        mesh = {"demo:sphere": lambda: trimesh.creation.icosphere(subdivisions=4),
                "demo:cube": lambda: trimesh.creation.box((1, 1, 1))}[a.model]()
        data, ext = mesh.export(file_type="stl"), "stl"
    else:
        path = Path(a.model)
        data, ext = path.read_bytes(), path.suffix
    params = {"size": a.size, "pitch": a.pitch, "thickness": a.thickness, "kerf": a.kerf, "sheet_width": a.sheet_width,
              "sheet_height": a.sheet_height, "size_axis": a.size_axis, "fragile_action": a.fragile}
    res = sliceform.run(data, ext, params)
    cut, eng = _laser(a)
    cut = {**cut, "feed": cut["feed"]}
    for n in range(res["report"]["sheet_count"]):
        _write(out, f"sliceform_sheet_{n + 1}.nc", sliceform.sheet_gcode(res["pieces"], n, eng | {"power": eng["pmax"]}, cut), files)
        (out / f"sliceform_sheet_{n + 1}.svg").write_text(res["sheets"][n], encoding="utf-8")
    test, tp = sliceform.slot_test_piece(res["report"]["params"])
    test["sheet"] = 0
    _write(out, "sliceform_slot_test.nc", sliceform.sheet_gcode([test], 0, eng | {"power": eng["pmax"]}, cut), files)
    (out / "sliceform_assembly_guide.svg").write_text(res["assembly"], encoding="utf-8")
    render_png(sliceform.assembled_mesh(res["pieces"], res["report"]["params"]["thickness"]), out / "sliceform_3d.png")
    rep = res["report"]
    (out / "sliceform_report.json").write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
    return {"pieces": len(rep["pieces"]), "sheets": rep["sheet_count"], "slot_width_mm": rep["slot_width"], "warnings": rep["warnings"]}


def cmd_rect(a, out, files):
    cut, _ = _laser(a, cut=(1000, 65, 1))
    _write(out, "rectangle.nc", shapes.rectangle(a.width, a.height, a.x, a.y, a.corner, cut["passes"], cut["feed"], cut["power"]), files)
    return {}


def cmd_circle(a, out, files):
    cut, _ = _laser(a, cut=(1000, 65, 1))
    r = a.diameter / 2
    _write(out, "circle.nc", shapes.circle(a.x + r, a.y + r, a.diameter, cut["passes"], cut["feed"], cut["power"]), files)
    return {}


def cmd_engrave(a, out, files):
    _, eng = _laser(a)
    gray = engrave.load_gray(Path(a.image).read_bytes(), a.width, a.height, dpi=300)
    text = engrave.generate(gray, dpi=300, passes=eng["passes"], direction=a.direction, x_offset=a.x, y_offset=a.y, feed=eng["feed"],
                            pmin=eng["pmin"], pmax=eng["pmax"], spacing=eng["spacing"], inverted=False, subsample=1, bidirectional=True)
    _write(out, Path(a.image).stem + "_engrave.nc", text, files)
    return {}


def cmd_minis(a, out, files):
    cut, eng = _laser(a, cut=(1000, 65, 2))
    for img in a.image:
        g = minis.build(Path(img).read_bytes(), height=a.height, offset=a.offset, thickness=a.thickness, base_d=a.base_d)
        stem = Path(img).stem
        _write(out, f"{stem}_mini.nc", minis.mini_gcode(g, cut_power=cut["power"], cut_feed=cut["feed"], cut_passes=cut["passes"],
                                                        eng={**eng, "direction": "horizontal"}), files)
        _write(out, f"{stem}_base.nc", minis.base_gcode(g, cut_power=cut["power"], cut_feed=cut["feed"], cut_passes=cut["passes"]), files)
    return {}


def cmd_svg(a, out, files):
    cut, _ = _laser(a, cut=(1000, 1900, 1))
    text = vectorize.svg_to_gcode(Path(a.svg).read_text(encoding="utf-8"), a.width, None, cut["power"], cut["feed"], 20, True, True, cut["passes"])
    _write(out, Path(a.svg).stem + ".nc", text, files)
    return {}


def parser():
    ap = argparse.ArgumentParser(prog="supercutter", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--out", default="supercutter_out", help="output folder")
        p.add_argument("--cut-power", type=float, help="cut S value")
        p.add_argument("--cut-feed", type=float, help="cut mm/min")
        p.add_argument("--cut-passes", type=int)
        p.add_argument("--eng-power", type=float, help="engrave max S")
        p.add_argument("--eng-feed", type=float)
        p.add_argument("--eng-passes", type=int)
        p.add_argument("--line-gap", type=float, default=0.2, help="engrave line spacing mm")

    p = sub.add_parser("box", help="finger-jointed box, optional engraved images")
    common(p)
    p.add_argument("--width", type=float, default=100); p.add_argument("--depth", type=float, default=80); p.add_argument("--height", type=float, default=60)
    p.add_argument("--thickness", type=float, default=3); p.add_argument("--kerf", type=float, default=0.15); p.add_argument("--finger", type=float, default=9)
    p.add_argument("--lid", choices=boxes.LIDS, default="open")
    p.add_argument("--image", action="append", metavar="FACE=FILE[:SCALE%[:ROT]]", help="front/back/left/right/top/bottom")
    p.add_argument("--sheet-width", type=float, default=600); p.add_argument("--sheet-height", type=float, default=400); p.add_argument("--gap", type=float, default=3)
    p.set_defaults(fn=cmd_box)

    p = sub.add_parser("sliceform", help="STL/OBJ -> interlocking slices")
    common(p)
    p.add_argument("--model", required=True, help="STL/OBJ path, or demo:sphere / demo:cube")
    p.add_argument("--size", type=float, default=100); p.add_argument("--size-axis", default="max", choices=["max", "x", "y", "z"])
    p.add_argument("--pitch", type=float, default=12); p.add_argument("--thickness", type=float, default=3); p.add_argument("--kerf", type=float, default=0.15)
    p.add_argument("--sheet-width", type=float, default=600); p.add_argument("--sheet-height", type=float, default=400)
    p.add_argument("--fragile", choices=["thicken", "drop", "warn"], default="thicken")
    p.set_defaults(fn=cmd_sliceform)

    p = sub.add_parser("rect", help="rectangle outline"); common(p)
    p.add_argument("--width", type=float, required=True); p.add_argument("--height", type=float, required=True)
    p.add_argument("--x", type=float, default=0); p.add_argument("--y", type=float, default=0); p.add_argument("--corner", type=float, default=0)
    p.set_defaults(fn=cmd_rect)

    p = sub.add_parser("circle", help="circle outline"); common(p)
    p.add_argument("--diameter", type=float, required=True); p.add_argument("--x", type=float, default=0); p.add_argument("--y", type=float, default=0)
    p.set_defaults(fn=cmd_circle)

    p = sub.add_parser("engrave", help="raster-engrave an image"); common(p)
    p.add_argument("--image", required=True); p.add_argument("--width", type=float, required=True); p.add_argument("--height", type=float)
    p.add_argument("--x", type=float, default=0); p.add_argument("--y", type=float, default=0)
    p.add_argument("--direction", choices=["horizontal", "vertical"], default="horizontal")
    p.set_defaults(fn=cmd_engrave)

    p = sub.add_parser("minis", help="engraved wooden miniature(s) with a base"); common(p)
    p.add_argument("--image", action="append", required=True)
    p.add_argument("--height", type=float, default=50); p.add_argument("--offset", type=float, default=5)
    p.add_argument("--thickness", type=float, default=4); p.add_argument("--base-d", type=float, default=25.4)
    p.set_defaults(fn=cmd_minis)

    p = sub.add_parser("svg", help="SVG paths -> cut G-code"); common(p)
    p.add_argument("--svg", required=True); p.add_argument("--width", type=float, required=True)
    p.set_defaults(fn=cmd_svg)
    p = sub.add_parser("gui", help="open the graphical interface in the browser (runs until stopped)")
    p.add_argument("--port", type=int, default=8765); p.add_argument("--no-browser", action="store_true")
    return ap


def main(argv=None):
    a = parser().parse_args(argv)
    if a.cmd == "gui":
        from .server import run
        run(a.port, not a.no_browser)
        return 0
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    files: list = []
    try:
        extra = a.fn(a, out, files)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    previews = sorted(str(p) for p in out.iterdir() if p.suffix in (".svg", ".png"))
    print(json.dumps({"gcode": files, "previews": previews, **extra}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
