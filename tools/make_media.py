"""Regenerate the promo screenshots and videos in docs/media/ by driving the real GUI.

    pip install playwright && playwright install chromium
    python tools/make_media.py [--only shots|videos]

Uses generated demo assets only (docs/media/assets), so nothing personal ends up in the repo.
"""
from __future__ import annotations

import argparse
import shutil
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
MEDIA = ROOT / "docs" / "media"
ASSETS = MEDIA / "assets"
PORT = 8790
URL = f"http://127.0.0.1:{PORT}/"


def make_assets():
    import numpy as np
    import trimesh
    from PIL import Image, ImageDraw, ImageFont
    ASSETS.mkdir(parents=True, exist_ok=True)

    def font(size):
        for name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "arial.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default()

    # sunrise-over-mountains logo (engraving demo, box faces)
    im = Image.new("RGB", (800, 600), "white")
    d = ImageDraw.Draw(im)
    for r, v in ((250, 225), (200, 170), (150, 110)):
        d.ellipse((400 - r, 330 - r, 400 + r, 330 + r), fill=(v, v, v))
    d.polygon([(0, 600), (0, 420), (170, 250), (260, 340), (400, 190), (560, 360), (650, 280), (800, 430), (800, 600)], fill="black")
    d.polygon([(400, 190), (440, 250), (400, 240), (370, 262)], fill="white")
    d.text((400, 530), "WOOD & LIGHT", fill="white", font=font(54), anchor="mm")
    im.save(ASSETS / "logo.png")

    # a second, simpler picture for the other faces
    im = Image.new("RGB", (600, 600), "white")
    d = ImageDraw.Draw(im)
    d.ellipse((60, 60, 540, 540), outline="black", width=22)
    d.text((300, 300), "SUPER\nCUTTER", fill="black", font=font(86), anchor="mm", align="center")
    im.save(ASSETS / "badge.png")

    # chess-knight-ish silhouette for the Minis Maker
    im = Image.new("RGB", (360, 640), "white")
    d = ImageDraw.Draw(im)
    d.polygon([(70, 620), (290, 620), (270, 560), (240, 520), (250, 380), (300, 300), (250, 170), (210, 70), (150, 20), (120, 60),
               (60, 140), (30, 215), (95, 235), (130, 190), (160, 200), (120, 280), (100, 400), (115, 520), (90, 560)], fill="black")
    d.ellipse((165, 78, 185, 98), fill="white")
    im.save(ASSETS / "knight.png")

    # mushroom (solid of revolution) for the sliceform demo
    profile = np.array([[0, 0], [20, 0], [19, 20], [20, 40], [44, 44], [58, 56], [60, 68], [50, 82], [28, 92], [0, 96]], float)
    trimesh.creation.revolve(profile, sections=64).export(ASSETS / "mushroom.stl")


def serve():
    from supercutter import server
    threading.Thread(target=server.run, kwargs=dict(port=PORT, open_browser=False), daemon=True).start()
    time.sleep(1.5)


def caption(page, text):
    page.evaluate("""t => { document.querySelectorAll('.panel').forEach(p => p.scrollTop = 0); let c = document.getElementById('promo-cap');
      if (!c) { c = document.createElement('div'); c.id = 'promo-cap';
        c.style.cssText = 'position:fixed;left:50%;bottom:26px;transform:translateX(-50%);z-index:99999;background:#000c;color:#fff;font:600 22px system-ui,sans-serif;padding:12px 26px;border-radius:12px;border:1px solid #ff7a2f;letter-spacing:.3px;transition:opacity .3s';
        document.body.appendChild(c); }
      c.textContent = t; c.style.opacity = t ? 1 : 0; }""", text)


def drag(page, sel, dx, dy, steps=30, button="left"):
    box = page.locator(sel).bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down(button=button)
    for i in range(1, steps + 1):
        page.mouse.move(x + dx * i / steps, y + dy * i / steps)
        page.wait_for_timeout(16)
    page.mouse.up(button=button)


def spin(page, sel, turns=1.0, steps=90):
    box = page.locator(sel).bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x - 160, y)
    page.mouse.down()
    for i in range(1, steps + 1):
        page.mouse.move(x - 160 + 320 * turns * i / steps, y - 20 * (i / steps))
        page.wait_for_timeout(16)
    page.mouse.up()


def zoom(page, sel, amount, steps=12):
    box = page.locator(sel).bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    for _ in range(steps):
        page.mouse.wheel(0, amount / steps)
        page.wait_for_timeout(40)


def tab(page, name):
    page.click(f"button[data-tab={name}]")
    page.wait_for_timeout(500)


def fill(page, sel, value):
    page.fill(sel, str(value))
    page.dispatch_event(sel, "input")


def shots(browser):
    ctx = browser.new_context(viewport={"width": 1600, "height": 900})
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_timeout(800)
    def snap(name):
        page.evaluate("document.querySelectorAll('.panel').forEach(p => p.scrollTop = 0)")
        page.wait_for_timeout(200)
        page.screenshot(path=str(MEDIA / f"{name}.png"))

    # box
    tab(page, "box")
    page.set_input_files("#bx_faces .bx-face[data-face=front] input", str(ASSETS / "logo.png"))
    page.set_input_files("#bx_faces .bx-face[data-face=right] input", str(ASSETS / "badge.png"))
    page.select_option("#bx_lid", "closed")
    page.wait_for_timeout(1200)
    snap("ui-box-3d")
    page.click("#bx_mode button[data-v=flat]")
    page.wait_for_timeout(700)
    snap("ui-box-layout")

    # sliceform
    tab(page, "slice")
    page.set_input_files("#dz_slice input", str(ASSETS / "mushroom.stl"))
    fill(page, "#sl_size", 120)
    fill(page, "#sl_pitch", 10)
    page.click("#sl_go")
    page.wait_for_function("document.querySelector('#sl_dl') && !document.querySelector('#sl_dl').disabled", timeout=120000)
    page.wait_for_timeout(1200)
    snap("ui-sliceform-3d")
    page.click("#sl_seg button[data-v=assembly]")
    page.wait_for_timeout(800)
    snap("ui-sliceform-guide")
    page.click("#sl_seg button[data-v=sheet]")
    page.wait_for_timeout(800)
    snap("ui-sliceform-sheet")

    # minis
    tab(page, "minis")
    page.set_input_files("#dz_minis input", str(ASSETS / "knight.png"))
    page.wait_for_timeout(1500)
    snap("ui-minis")

    # engrave
    tab(page, "engrave")
    page.set_input_files("#dz_img input", str(ASSETS / "logo.png"))
    page.wait_for_timeout(1500)
    snap("ui-engrave")

    # cut shapes
    tab(page, "shapes")
    fill(page, "#s_r", 8)
    page.wait_for_timeout(600)
    snap("ui-shapes")
    ctx.close()


def video(browser, name, script):
    tmp = MEDIA / "_rec"
    shutil.rmtree(tmp, ignore_errors=True)
    ctx = browser.new_context(viewport={"width": 1280, "height": 720}, record_video_dir=str(tmp), record_video_size={"width": 1280, "height": 720})
    page = ctx.new_page()
    page.goto(URL)
    page.wait_for_timeout(600)
    script(page)
    path = page.video.path()
    ctx.close()
    shutil.move(path, MEDIA / f"{name}.webm")
    shutil.rmtree(tmp, ignore_errors=True)


def demo_box(page):
    tab(page, "box")
    caption(page, "Box Maker — finger-jointed wooden box, in 3 clicks")
    page.wait_for_timeout(1800)
    spin(page, "#bx_3d", 0.8)
    caption(page, "Real wood thickness, real finger joints")
    zoom(page, "#bx_3d", -180)
    page.wait_for_timeout(900)
    zoom(page, "#bx_3d", 180)                 # back out: the bigger boxes below must stay in frame
    caption(page, "Change any size — the 3D updates live")
    for w, d, h in ((140, 90, 60), (140, 90, 90), (110, 110, 70)):
        fill(page, "#bx_w", w); fill(page, "#bx_d", d); fill(page, "#bx_h", h)
        page.wait_for_timeout(1100)
    page.select_option("#bx_lid", "closed")
    page.wait_for_timeout(900)
    caption(page, "Put any picture on any face")
    page.set_input_files("#bx_faces .bx-face[data-face=front] input", str(ASSETS / "logo.png"))
    page.set_input_files("#bx_faces .bx-face[data-face=top] input", str(ASSETS / "badge.png"))
    page.wait_for_timeout(1800)
    page.click("#bx_mode button[data-v=flat]")
    caption(page, "Panels nested on the sheet, images placed and ready to engrave")
    page.wait_for_timeout(3000)
    page.click("#bx_go")
    page.wait_for_function("!document.querySelector('#bx_dl').disabled", timeout=120000)
    caption(page, "One click: G-code for your laser — engrave first, then cut")
    page.wait_for_timeout(2500)
    page.click("#bx_mode button[data-v='3d']")
    spin(page, "#bx_3d", 0.6)
    caption(page, "")


def demo_sliceform(page):
    tab(page, "slice")
    caption(page, "3D Sliceform — any STL/OBJ becomes an interlocking wooden skeleton")
    page.set_input_files("#dz_slice input", str(ASSETS / "mushroom.stl"))
    page.wait_for_timeout(1500)
    fill(page, "#sl_size", 120)
    fill(page, "#sl_pitch", 10)
    page.click("#sl_go")
    page.wait_for_function("!document.querySelector('#sl_dl').disabled", timeout=120000)
    page.wait_for_timeout(1200)
    caption(page, "See the assembled object at real thickness — rotate, zoom, inspect")
    spin(page, "#sl_3d", 1.0, 110)
    zoom(page, "#sl_3d", -600)
    page.wait_for_timeout(600)
    drag(page, "#sl_3d", 0, -90)
    page.wait_for_timeout(600)
    caption(page, "Numbered pieces, assembly guide and slot test comb included")
    page.click("#sl_seg button[data-v=assembly]")
    page.wait_for_timeout(2800)
    page.click("#sl_seg button[data-v=sheet]")
    caption(page, "Nested on your sheet, G-code per sheet")
    page.wait_for_timeout(2800)
    caption(page, "")


def demo_minis(page):
    tab(page, "minis")
    caption(page, "Minis Maker — a figure becomes an engraved wooden mini with a base")
    page.set_input_files("#dz_minis input", str(ASSETS / "knight.png"))
    page.wait_for_timeout(2200)
    for h in (35, 60, 45):
        fill(page, "#m_h", h)
        page.wait_for_timeout(1200)
    caption(page, "Tab and slot sized to your wood — one cut outline, engraved detail")
    page.click("#m_go")
    page.wait_for_function("!document.querySelector('#m_dl').disabled", timeout=120000)
    page.wait_for_timeout(2200)
    caption(page, "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["shots", "videos"])
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright
    MEDIA.mkdir(parents=True, exist_ok=True)
    make_assets()
    serve()
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        if a.only != "videos":
            shots(browser)
        if a.only != "shots":
            video(browser, "demo-box", demo_box)
            video(browser, "demo-sliceform", demo_sliceform)
            video(browser, "demo-minis", demo_minis)
        browser.close()


if __name__ == "__main__":
    main()
