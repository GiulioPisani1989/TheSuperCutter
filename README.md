<p align="center"><a href="https://www.youtube.com/@CybermageForge"><img src="docs/media/cybermage.png" width="200" alt="Cybermage"></a></p>

# TheSuperCutter

**[Use it online](https://giuliopisani1989.github.io/TheSuperCutter/)**, also from a phone: nothing to install, your files stay on your device.

Laser cutting and engraving G-code, three ways with the same engine:

- **Web version**: the link above. Everything runs in your browser.
- **Graphical interface** that runs on your computer, in the browser. Nothing is uploaded.
- **Claude skill**: ask Claude Code for "a 100x80x60 box with my logo on the front" and get G-code plus previews.

| | |
|---|---|
| ![Box Maker 3D](docs/media/ui-box-3d.png) | ![3D Sliceform](docs/media/ui-sliceform-3d.png) |
| ![Minis Maker](docs/media/ui-minis.png) | ![Cutting layout](docs/media/ui-box-layout.png) |

Videos (WebM): [Box Maker](docs/media/demo-box.webm) · [3D Sliceform](docs/media/demo-sliceform.webm) · [Minis Maker](docs/media/demo-minis.webm)

## Graphical interface

Needs Python 3.10 or later.

```
git clone https://github.com/GiulioPisani1989/TheSuperCutter.git
cd TheSuperCutter
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python TheSuperCutter.py
```

On Windows use `py -m venv .venv` and `.venv\Scripts\python` instead. The GUI opens at http://127.0.0.1:8765 and is reachable only from your computer.

## Claude skill

In Claude Code:

```
/plugin marketplace add GiulioPisani1989/TheSuperCutter
/plugin install supercutter@thesupercutter
```

Then ask for what you want to cut, or ask Claude to open the TheSuperCutter GUI. On first use Claude installs the Python packages in `~/.supercutter/venv`.

## What it does

- **Box Maker** – finger-jointed wooden box, images engraved on any face, 3D preview at real thickness.
- **3D Sliceform** – STL/OBJ to interlocking wooden slices, numbered and nested, with assembly guide and slot test.
- **Minis Maker** – figure image to an engraved wooden mini with a base.
- **Cut shapes** – rectangle, circle, polygon with rounded corners.
- **Engrave image** – grayscale power map.
- **Vectorize** – image to SVG, and SVG to G-code.
- **Layout** (GUI) – auto-nest or concatenate G-code files on a board.
- **G-code tools** (GUI) – batch feed/power changes and a toolpath viewer.

Command line without Claude: `.venv/bin/python -m supercutter.cli --help`.

## Your machine presets (optional)

Put a `MaterialDB.csv` next to `TheSuperCutter.py` or in `~/.supercutter/` and the GUI shows a quick setup. Power is a percentage, speed is in mm/min:

```
Model,Material,Thickness,Action,Power,Speed,Cycles,Remarks
My laser,Plywood,3,Cut,100,200,2,
```

## Before you cut

The default power and speed values are only a starting point. Cut the slot test on scrap wood, check the origin and run a frame first. Never leave a running laser unattended, and wear eye protection made for its wavelength.

## Development

Tests: `.venv/bin/python -m unittest tests.test_core`, and `tests.test_gui` for the interface (needs Playwright). Screenshots and videos: `python tools/make_media.py`.

Web version: `python tools/build_site.py` puts in `site/` a static page that runs the same Python code in the browser with [Pyodide](https://pyodide.org). `tests.test_online` checks that its G-code matches the local one.

## License

[PolyForm Noncommercial 1.0.0](LICENSE): use, study, modify and share it for any **non-commercial** purpose. Commercial use needs written permission from the author. This is "source-available", not OSI "open source".

The Cybermage name and logo are not covered by this license: all rights reserved.
