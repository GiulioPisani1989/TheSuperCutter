import math, re, unittest
from supercutter import gcode, shapes, layout, vectorize, engrave, minis

def part(w, h):
    return shapes.rectangle(w, h, 3, 4)

class Core(unittest.TestCase):
    def test_bbox_rect(self):
        a = gcode.analyze(shapes.rectangle(20, 10, 5, 6, corner=2))
        self.assertEqual([round(v, 2) for v in a["bbox"]], [5, 6, 25, 16])

    def test_bbox_circle(self):
        a = gcode.analyze(shapes.circle(10, 10, 8))
        self.assertAlmostEqual(a["bbox"][0], 6, 2); self.assertAlmostEqual(a["bbox"][3], 14, 2)

    def test_translate_keeps_comments(self):
        t = gcode.transform("G1 X1 Y2 F10 ( X5 )\nG1 X3 ; Y9\n", 10, 20)
        self.assertIn("X11 Y22", t); self.assertIn("( X5 )", t); self.assertIn("X13", t); self.assertIn("; Y9", t)

    def test_rotate(self):
        t = gcode.transform("M3 S100\nG1 X10 Y0 F5\nG1 X10 Y5\n", 0, 0, rot90=True)
        a = gcode.analyze(t)
        self.assertEqual([round(v, 3) for v in a["bbox"]], [-5, 0, 0, 10])

    def test_rotate_arc(self):
        t = gcode.transform(shapes.circle(10, 0, 4), 0, 0, rot90=True)
        a = gcode.analyze(t)
        self.assertAlmostEqual((a["bbox"][1] + a["bbox"][3]) / 2, 10, 2)
        self.assertAlmostEqual(a["width"], 4, 1)

    def test_fillet(self):
        a = gcode.analyze(shapes.polygon([(0, 0), (20, 0), (20, 20), (0, 20)], closed=True, radius=4))
        self.assertAlmostEqual(a["width"], 20, 2); self.assertAlmostEqual(a["height"], 20, 2)
        self.assertIn("G3", shapes.polygon([(0, 0), (20, 0), (20, 20), (0, 20)], True, 4))

    def test_modify(self):
        t = gcode.modify("G1 X1 F100 S10 (F5 S5)\n", 500, 2.0)
        self.assertIn("F500", t); self.assertIn("S20", t); self.assertIn("(F5 S5)", t)

    def test_modify_never_exceeds_max_s(self):
        t = gcode.modify("M3 S1000\nG1 X1 F65\nM3 S190 ( S5000 )\nG1 X2 F2200\n", power_mult=1.2, max_s=1000)
        self.assertIn("M3 S1000\n", t); self.assertIn("M3 S228 ( S5000 )", t); self.assertIn("F65", t)
        self.assertIn("S255", gcode.modify("M3 S900\n", max_s=255))
        self.assertEqual(gcode.feeds_and_max_s("M3 S1000\nG1 X1 F65\nG1 X2 F2200 ( F9 S9999 )\nG1 X3 F65\n"), ([65, 2200], 1000))

    def test_nest_no_overlap(self):
        files = [{"name": "a", "text": part(40, 30), "qty": 4}, {"name": "b", "text": part(25, 70), "qty": 3}]
        r = layout.nest(files, 200, 120, margin=5, gap=3)
        self.assertEqual(r["unplaced"], [])
        for s in r["sheets"]:
            pl = s["placements"]
            for p in pl:
                self.assertGreaterEqual(p["x"], 5 - 1e-6); self.assertLessEqual(p["x"] + p["w"], 195 + 1e-6)
                self.assertLessEqual(p["y"] + p["h"], 115 + 1e-6)
            for n, p in enumerate(pl):
                for q in pl[n + 1:]:
                    sep = (p["x"] + p["w"] + 3 - 1e-6 <= q["x"] or q["x"] + q["w"] + 3 - 1e-6 <= p["x"] or
                           p["y"] + p["h"] + 3 - 1e-6 <= q["y"] or q["y"] + q["h"] + 3 - 1e-6 <= p["y"])
                    self.assertTrue(sep, (p, q))
            # real gcode bbox must match the claimed placements
            a = gcode.analyze(s["gcode"])
            self.assertAlmostEqual(a["bbox"][0], min(p["x"] for p in pl), 2)
            self.assertAlmostEqual(a["bbox"][3], max(p["y"] + p["h"] for p in pl), 2)

    def test_nest_multi_sheet_and_too_big(self):
        files = [{"name": "a", "text": part(90, 90), "qty": 3}, {"name": "huge", "text": part(500, 500), "qty": 1}]
        r = layout.nest(files, 100, 100, margin=2, gap=2)
        self.assertEqual(len(r["sheets"]), 3); self.assertEqual(r["unplaced"], ["huge"])

    def test_concat(self):
        files = [{"name": "a", "text": part(10, 10)}, {"name": "b", "text": part(10, 10)}]
        r = layout.concatenate(files, 0, 0, 30, 0)
        self.assertEqual(r["sheets"][0]["placements"][1]["x"], 33)
        self.assertEqual(r["sheets"][0]["gcode"].count("M30"), 1)

    def test_svg(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/>' \
              '<path d="M0 0 Q 5 10 10 0"/></svg>'
        a = gcode.analyze(vectorize.svg_to_gcode(svg, 100))
        self.assertAlmostEqual(a["width"], 100, 0); self.assertTrue(a["cut_length"] > 100)

    def test_svg_holes_before_their_outline(self):
        ring = lambda x, y, s: f'<path d="M{x} {y} h{s} v{s} h-{s} Z"/>'
        # outline, a frame inside it with its own hole, a hole far from the start, an open line; then a second piece
        rings = [(1, 1, 60), (20, 20, 30), (30, 30, 8), (3, 50, 5), (70, 1, 25), (80, 10, 5)]
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">' + "".join(ring(*r) for r in rings) + '<path d="M55 5 L55 15"/></svg>'
        for optimize in (True, False):
            with self.subTest(optimize=optimize):
                t = vectorize.svg_to_gcode(svg, 100, flip_y=False, optimize=optimize, passes=2)
                first = [tuple(float(v) for v in m) for m in re.findall(r"G0 X(\S+) Y(\S+)", t)]
                self.assertEqual(len(first), 14)
                for cut in (first[:7], first[7:]):
                    at = {r: cut.index(r[:2]) for r in rings}
                    line = next(n for n, p in enumerate(cut) if p in ((55, 5), (55, 15)))
                    a, b, c, d, e, g = (at[r] for r in rings)
                    self.assertLess(c, b); self.assertLess(b, a); self.assertLess(d, a); self.assertLess(line, a); self.assertLess(g, e)

    def test_svg_nested_transforms(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><defs><rect width="99" height="99"/></defs>' \
              '<g transform="translate(10,20)"><g transform="scale(2,-1)">' \
              '<circle transform="translate(5,0)" cx="10" cy="-30" r="5"/></g></g></svg>'
        (circle,), _ = vectorize.svg_to_polylines(svg)
        xs, ys = zip(*circle)
        for got, want in zip((min(xs), max(xs), min(ys), max(ys)), (30, 50, 45, 55)):
            self.assertAlmostEqual(got, want, 1)

    def test_svg_subpaths_closed_and_joined_with_laser_off(self):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">' \
              '<path d="M 10 10 L 90 10 L 90 90 L 10 90 Z M 30 30 L 60 30"/></svg>'
        self.assertAlmostEqual(gcode.analyze(vectorize.svg_to_gcode(svg, 100))["cut_length"], 350, 1)

    def test_engrave(self):
        import numpy as np
        g = np.tile(np.linspace(0, 255, 120).astype("uint8"), (60, 1))
        t = engrave.generate(g, dpi=300, spacing=0.5, pmax=200)
        a = gcode.analyze(t)
        self.assertTrue(a["cut_length"] > 0 and a["lines"] > 10)

class Materials(unittest.TestCase):
    def test_load(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from supercutter import materials
        with tempfile.TemporaryDirectory() as d:
            db = Path(d) / "MaterialDB.csv"
            with mock.patch.object(materials, "USER_DBS", (db,)):
                self.assertEqual(materials.load(), [])             # presets are optional
                db.write_text("Model,Material,Thickness,Action,Power,Speed,Cycles\nMine,Plywood,3,cut,80,200,2\n")
                (row,) = materials.load()
        self.assertEqual((row["thickness"], row["action"], row["power"], row["cycles"]), ("3mm", "Cut", 80, 2))

    def test_minis_single_outline_and_tab(self):
        import io
        from PIL import Image, ImageDraw
        im = Image.new("L", (200, 300), 255); d = ImageDraw.Draw(im)
        d.ellipse((30, 20, 90, 80), fill=0); d.ellipse((110, 20, 170, 80), fill=0)      # two detached heads
        d.rectangle((60, 100, 140, 280), fill=0)
        b = io.BytesIO(); im.save(b, "PNG")
        g = minis.build(b.getvalue(), height=50, offset=5)
        self.assertEqual(g["warnings"], [])
        txt = minis.mini_gcode(g, cut_power=1000, cut_feed=100, cut_passes=1,
                               eng=dict(pmin=0, pmax=190, feed=2000, spacing=0.3, passes=1, direction="horizontal"))
        self.assertEqual(txt.count("M3 S1000"), 1)                 # exactly one cut contour
        base = gcode.analyze(minis.base_gcode(g, cut_power=1000, cut_feed=100, cut_passes=1))
        self.assertEqual([round(v, 2) for v in base["bbox"]], [0, 0, 25.4, 25.4])
        self.assertEqual((round(g["slot"][0], 2), round(g["slot"][1], 2)), (7, 4))

class BoxTests(unittest.TestCase):
    def test_box_parts_interlock(self):
        from supercutter import boxes
        for lid in ("open", "flat", "closed"):
            res = boxes.build(100, 80, 60, 3, 0, 9, lid)
            names = {it["name"] for it in res["placed"]}
            self.assertEqual(names, {"front", "back", "left", "right", "bottom"} | (set() if lid == "open" else {"top"}))
            for it in res["placed"]:
                self.assertTrue(it["poly"].is_valid and it["poly"].geom_type == "Polygon")
        # area balance of one corner: front + left notches are complementary (no overlap, no gap)
        r = {it["name"]: it["poly"] for it in boxes.build(100, 80, 60, 3, 0, 9, "open")["placed"]}
        self.assertAlmostEqual(r["front"].area, r["back"].area)

    def test_box_warns_when_corners_lose_their_fingers(self):
        from supercutter import boxes
        warn = lambda finger, h=50, lid="flat": boxes.build(120, 90, h, 3, 0.15, finger, lid)["warnings"]
        self.assertEqual(warn(9), [])
        (w,) = warn(20)
        self.assertIn("No fingers on the vertical corners", w)
        self.assertIn("use 18.5 mm or less", w)
        for lid in boxes.LIDS:                                   # the suggested value must really work
            for h in range(20, 121, 5):
                for text in warn(60, h, lid):
                    self.assertEqual(warn(float(text.split("use ")[1].split()[0]), h, lid), [])

    def test_box_warns_when_the_top_picture_has_no_lid(self):
        import io
        from PIL import Image
        from supercutter import boxes
        b = io.BytesIO(); Image.new("L", (20, 20)).save(b, "PNG")
        warn = lambda lid, face: boxes.build(100, 80, 60, 3, 0.15, 9, lid, images={face: {"data": b.getvalue()}})["warnings"]
        self.assertIn("picture on the top is ignored", warn("open", "top")[0])
        self.assertEqual(warn("flat", "top") + warn("closed", "top") + warn("open", "front"), [])

    def test_box_loose_lid_lies_on_top_of_the_walls(self):
        from supercutter import boxes
        for lid, height in (("open", 50), ("closed", 50), ("flat", 53)):
            res = boxes.build(120, 90, 50, 3, 0.15, 9, lid)
            self.assertEqual(res["outside"], (120, 90, height))
            self.assertEqual(boxes.assembled_mesh(res)["bounds"][1], [120, 90, height])

    def test_box_gcode(self):
        from supercutter import boxes
        res = boxes.build(60, 50, 40, 3, 0.15, 8, "closed")
        g = boxes.sheet_gcode(res, 0, dict(pmin=0, pmax=190, feed=2200, spacing=0.2, passes=1), dict(power=700, feed=100, passes=1))
        self.assertIn("M3 S700", g)


class Mesh3D(unittest.TestCase):
    def test_box_mesh_bounds(self):
        from supercutter import boxes
        m = boxes.assembled_mesh(boxes.build(100, 80, 60, 3, 0.15, 9, "closed"))
        self.assertEqual(m["bounds"], [[0, 0, 0], [100, 80, 60]])
        self.assertEqual(len(m["pos"]), len(m["nor"]))


if __name__ == "__main__":
    unittest.main()
