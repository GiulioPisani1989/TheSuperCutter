"""Browser test of the GUI. Needs: pip install playwright && playwright install chromium (skipped without it)."""
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from supercutter.server import Handler

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ASSETS = Path(__file__).resolve().parent.parent / "docs" / "media" / "assets"
SVG = {"name": "a.svg", "mimeType": "image/svg+xml",
       "buffer": b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M1 1 L9 1 L9 9 Z"/></svg>'}


@unittest.skipUnless(sync_playwright, "playwright is not installed")
class StaleGcode(unittest.TestCase):
    """Changing a value switches the download buttons off until the G-code is generated again."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.goto(f"http://127.0.0.1:{self.server.server_port}/")

    def on(self, *buttons):
        for b in buttons:
            self.page.wait_for_function("s => !document.querySelector(s).disabled", arg=b, timeout=20000)

    def off(self, *buttons):
        for b in buttons:
            self.assertTrue(self.page.is_disabled(b), b)

    def check(self, tab, go, buttons, fields, load=None):
        self.page.click(f"button[data-tab={tab}]")
        if load:
            self.page.set_input_files(*load)
            self.page.wait_for_timeout(500)
        for field, value in fields:
            self.page.click(go)
            self.on(*buttons)
            self.page.fill(field, value)
            self.off(*buttons)
        self.page.click(go)
        self.on(*buttons)

    def test_box(self):
        self.check("box", "#bx_go", ("#bx_dl", "#bx_send"), [("#bx_cp", "500"), ("#bx_ls", "0.3")])
        self.page.fill("#bx_t", "30")                    # invalid: the old file must not come back
        self.page.wait_for_timeout(700)
        self.off("#bx_dl", "#bx_send")
        self.assertIn("too small", self.page.inner_text("#st_box"))
        self.page.fill("#bx_t", "3")
        self.page.click("#bx_go")                        # the late preview must not switch the new file off
        self.on("#bx_dl")
        self.page.wait_for_timeout(700)
        self.on("#bx_dl", "#bx_send")
        self.page.set_input_files("#bx_faces .bx-face[data-face=front] input[type=file]", ASSETS / "badge.png")
        self.off("#bx_dl", "#bx_send")

    def test_value_changed_while_generating(self):
        self.page.click("button[data-tab=box]")
        self.page.wait_for_timeout(500)
        self.page.evaluate("document.querySelector('#bx_go').click(); setVal('bx_cp', 321)")
        self.page.wait_for_function("document.querySelector('#toast').innerText.includes('generate again')")
        self.off("#bx_dl", "#bx_send")

    def test_engrave(self):
        self.check("engrave", "#e_go", ("#e_dl", "#e_send"), [("#e_pmax", "150"), ("#e_x", "4")], ("#dz_img input", ASSETS / "badge.png"))

    def test_minis(self):
        self.check("minis", "#m_go", ("#m_dl", "#m_send"), [("#m_cp", "500"), ("#m_h", "45")], ("#dz_minis input", ASSETS / "knight.png"))

    def test_sliceform(self):
        self.check("slice", "#sl_go", ("#sl_dl", "#sl_send"), [("#sl_cp", "500")], ("#dz_slice input", ASSETS / "mushroom.stl"))

    def test_shapes(self):
        self.on("#s_dl", "#s_send")
        self.page.evaluate("setVal('s_p', 432)")
        self.off("#s_dl", "#s_send")
        self.on("#s_dl", "#s_send")                      # this page regenerates by itself
        self.assertIn("M3 S432", self.page.evaluate("shapeRes.gcode"))

    def test_svg_and_layout(self):
        self.page.click("button[data-tab=vector]")
        self.page.set_input_files("#dz_svg input", SVG)
        self.page.wait_for_timeout(300)
        with self.page.expect_popup() as popup:
            self.page.click("#g_go")
        popup.value.close()
        self.on("#g_send")
        self.page.click("#g_send")
        self.page.wait_for_function("parts.length === 1")
        self.page.fill("#g_p", "555")
        self.off("#g_send")
        self.check("layout", "#l_go", ("#l_dl", "#l_dlall"), [("#n_w", "250"), ("#partList input[type=number]", "2")])
        self.page.click("#l_clear")
        self.off("#l_dl", "#l_dlall")

    def test_tools_warn_about_speeds_and_power(self):
        self.page.click("button[data-tab=tools]")
        self.assertEqual(self.page.input_value("#t_f"), "")
        self.assertEqual(self.page.input_value("#t_smax"), "1000")
        job = b"M3 S190\nG1 X10 Y0 F2200\nM3 S1000\nG1 X10 Y10 F65\nM5\n"
        self.page.set_input_files("#dz_mod input", {"name": "tag.nc", "mimeType": "text/plain", "buffer": job})
        self.page.wait_for_function("mods.length === 1")
        chips = lambda: self.page.inner_text("#st_tools")

        def result():
            with self.page.expect_popup() as popup:
                self.page.click("#t_go")
            popup.value.wait_for_selector("#stats .chip")
            text, code = popup.value.inner_text("#stats"), self.page.evaluate("__viewerFiles[0].gcode")
            popup.value.close()
            return text, code

        self.assertNotIn("⚠", chips())
        text, code = result()
        self.assertNotIn("⚠", text)
        self.assertEqual(code.encode(), job)

        self.page.fill("#t_f", "2200")
        self.assertIn("replaces 2 speeds (65, 2200)", chips())
        self.assertIn("replaces 2 speeds (65, 2200)", result()[0])

        self.page.fill("#t_f", "")
        self.page.fill("#t_m", "1.2")
        self.assertIn("Power limited to S1000: it would have reached S1200", chips())
        text, code = result()
        self.assertIn("Power limited to S1000", text)
        self.assertIn("M3 S228", code); self.assertIn("M3 S1000", code); self.assertIn("F65", code)

        self.page.set_viewport_size({"width": 390, "height": 844})     # on a phone the warning is in sight too
        box = self.page.locator("#st_tools .warn").bounding_box()
        self.assertGreaterEqual(box["x"], 0); self.assertLessEqual(box["x"] + box["width"], 390)

        self.page.fill("#t_m", "0.9")
        self.assertNotIn("⚠", chips())


if __name__ == "__main__":
    unittest.main()
