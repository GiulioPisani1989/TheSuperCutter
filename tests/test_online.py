"""The web version must give the same G-code as the local one. Needs the network and Playwright (skipped without it).

Run: python -m unittest tests.test_online
"""
import base64
import functools
import json
import tempfile
import threading
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from shapely import hausdorff_distance
from shapely.geometry import MultiLineString

from supercutter.server import ROUTES
from tools.build_site import build

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ASSETS = Path(__file__).resolve().parent.parent / "docs" / "media" / "assets"
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><g transform="translate(5 5) rotate(20)">'
       '<path d="M1 1 C 10 20 20 -5 30 12 L9 30 Z"/><circle cx="12" cy="12" r="6"/></g></svg>')


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def data_url(name):
    return "data:;base64," + base64.b64encode((ASSETS / name).read_bytes()).decode()


@unittest.skipUnless(sync_playwright, "playwright is not installed")
class Online(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        site = build(Path(cls.tmp.name) / "site")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=site))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        cls.page = cls.browser.new_context(**cls.pw.devices["Pixel 7"]).new_page()
        cls.page.set_default_timeout(90000)
        cls.page.goto(f"http://127.0.0.1:{cls.server.server_port}/")
        cls.page.click("#oSafety button")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def web(self, path, body):
        return self.page.evaluate("([p, b]) => scOnline(p, b)", [path, body])

    def image(self, name):
        body = {"data": data_url(name)}
        return self.web("/api/image", body)["image_id"], ROUTES["/api/image"](body)["image_id"]

    def same(self, path, web_body, local_body=None):
        web, local = self.web(path, web_body), json.loads(json.dumps(ROUTES[path](local_body or web_body)))
        pick = lambda r: [f.get("gcode") or f.get("svg") or f for f in r.get("files") or r.get("sheets") or [r]]
        a, b = pick(web), pick(local)
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            if x != y and isinstance(x, str):
                p, q = x.splitlines(), y.splitlines()
                diff = [(m, n) for m, n in zip(p, q) if m != n]
                self.fail(f"{path}: {len(p)} and {len(q)} lines, {len(diff)} differ, first {diff[:2]}")
            self.assertTrue(x == y, path)
        return local

    def test_shapes_and_layout(self):
        self.same("/api/shape/rect", {"width": 50, "height": 30, "corner": 4})
        self.same("/api/shape/circle", {"diameter": 33.3})
        r = self.same("/api/shape/polygon", {"points": [[0, 0], [40, 0], [40, 25], [15, 40]], "closed": True, "radius": 4})
        files = [{"name": f"{n}.nc", "text": r["gcode"], "qty": 2} for n in "ab"]
        for path in ("/api/layout/nest", "/api/layout/concat", "/api/gcode/analyze"):
            self.same(path, {"files": files})
        self.same("/api/gcode/modify", {"files": files, "feed": 300, "power_mult": 0.5})
        self.same("/api/gcode/modify", {"files": files, "power_mult": 1.5, "max_s": 900})

    def test_box(self):
        self.same("/api/box/generate", {})
        web, local = self.image("badge.png")
        face = lambda i: {"lid": "flat", "faces": {"front": {"image_id": i, "scale": 0.8, "rot": 90}}}
        self.same("/api/box/generate", face(web), face(local))

    def test_engrave(self):
        web, local = self.image("badge.png")
        self.same("/api/engrave/generate", {"image_id": web, "width": 40}, {"image_id": local, "width": 40})

    def test_minis(self):
        web, local = self.image("knight.png")
        body = lambda i: {"images": [{"image_id": i, "name": "k"}]}
        self.same("/api/minis/generate", body(web), body(local))

    def test_vectorize(self):
        web, local = self.image("logo.png")
        self.same("/api/vectorize/image", {"image_id": web}, {"image_id": local})
        self.same("/api/svg/gcode", {"files": [{"name": "a.svg", "text": SVG}]})
        self.same("/api/svg/gcode", {"files": [{"name": "a.svg", "text": SVG}], "optimize": False})

    def test_sliceform(self):
        # Rounding can leave an extra point on a straight line, so this compares the cuts and not the text.
        path = "/api/sliceform/generate"
        body = {"name": "m.stl", "data": data_url("mushroom.stl"), "size": 80, "pitch": 12, "thickness": 3}
        web, local = self.web(path, body), ROUTES[path](body)
        self.assertEqual([f["name"] for f in web["files"]], [f["name"] for f in local["files"]])
        for x, y in zip(web["files"], local["files"]):
            a, b = (MultiLineString([p for p in f["toolpath"]["cut"] if len(p) > 1]) for f in (x, y))
            self.assertEqual(len(a.geoms), len(b.geoms))
            self.assertAlmostEqual(a.length, b.length, 6)
            self.assertLess(hausdorff_distance(a, b, densify=0.1), 1e-6)

    def test_phone_page(self):
        page = self.page
        page.click("button[data-tab=box]")
        page.click("#bx_go")
        page.wait_for_function("!document.querySelector('#bx_dl').disabled")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        with page.expect_popup() as popup:
            page.click("#bx_dl")
        with popup.value.expect_download() as d:
            popup.value.click("#dl")
        self.assertEqual(Path(d.value.path()).read_text(), ROUTES["/api/box/generate"]({
            "width": 100, "depth": 80, "height": 60})["files"][0]["gcode"])
        popup.value.close()

    def test_touch(self):
        page = self.page
        page.click("button[data-tab=shapes]")
        page.wait_for_function("!document.querySelector('#s_dl').disabled && views.shapes.W")
        box = page.locator("#cv_shapes").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        cdp = page.context.new_cdp_session(page)
        touch = lambda kind, *pts: cdp.send("Input.dispatchTouchEvent", {
            "type": kind, "touchPoints": [{"x": x + dx, "y": y, "id": n} for n, dx in enumerate(pts)]})
        state = lambda: page.evaluate("[views.shapes.ox, views.shapes.s]")
        ox, s = state()
        touch("touchStart", 0), touch("touchMove", 20), touch("touchMove", 40), touch("touchEnd")
        self.assertAlmostEqual(state()[0], ox + 40, delta=1)
        self.assertEqual(state()[1], s)
        touch("touchStart", -30, 30), touch("touchMove", -45, 45), touch("touchMove", -60, 60), touch("touchEnd")
        self.assertAlmostEqual(state()[1], s * 2, delta=s * 0.05)

    def test_errors_reach_the_page(self):
        with self.assertRaisesRegex(Exception, "must be ≤ 30"):
            self.web("/api/box/preview", {"thickness": 40})


if __name__ == "__main__":
    unittest.main()
