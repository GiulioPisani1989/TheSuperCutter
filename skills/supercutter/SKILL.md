---
name: supercutter
description: Turn a request for laser-cut / laser-engraved wooden things into ready-to-run G-code (.nc) plus previews, using TheSuperCutter. Use when the user asks for a finger-jointed box (optionally with images engraved on the faces), a 3D model (STL/OBJ) turned into interlocking wooden slices, wooden miniatures with bases, raster image engraving, shape or SVG cutting, or G-code for a diode/CO2 laser (GRBL style), or wants to open the TheSuperCutter graphical interface.
---

# TheSuperCutter skill

Generates laser G-code and previews headlessly. The same engine powers a local GUI in the browser.

## Run

```
python <skill>/scripts/supercutter.py <command> [options] --out <folder>
```
`<skill>` is this folder. The script finds the repo by walking up from itself, or via `SUPERCUTTER_HOME`. The last stdout line is JSON: written `.nc` files (size, cut length, minutes), previews, warnings.

First run only, if the imports fail: create a virtual environment and use its Python for every command (on Windows: `Scripts\python` instead of `bin/python`). `requirements.txt` is in the repo root, two folders above this one.
```
python3 -m venv ~/.supercutter/venv
~/.supercutter/venv/bin/python -m pip install -r <skill>/../../requirements.txt
```

## Graphical interface

If the user wants to see, tweak or draw things by hand, run `python <skill>/scripts/supercutter.py gui` in the background. It opens the browser and prints the address (default http://127.0.0.1:8765, this computer only). Give the user that address; stop the process when they are done.

## Commands

| Ask | Command |
|---|---|
| Box with finger joints | `box --width W --depth D --height H [--thickness 3] [--kerf 0.15] [--finger 9] [--lid open\|flat\|closed] [--image front=logo.png[:scale%[:rot]]]...` (faces: front back left right top bottom). Dimensions are OUTSIDE. Writes `box_sheet_N.nc`, `box_layout_N.svg`, `box_3d.png` |
| 3D model → wooden slices | `sliceform --model file.stl --size 120 --pitch 10 --thickness 3` (`demo:sphere`, `demo:cube` for tests). Writes sheets `.nc`/`.svg`, `sliceform_slot_test.nc`, `sliceform_assembly_guide.svg`, `sliceform_3d.png`, report |
| Wooden minis + base | `minis --image fig.png [--image ...] --height 50 --thickness 4` (dark figure on light background) |
| Engrave a photo | `engrave --image photo.jpg --width 100 [--height H]` |
| Rectangle / circle | `rect --width 80 --height 50 --corner 5` / `circle --diameter 60` |
| SVG → cut | `svg --svg drawing.svg --width 100` |

Laser flags on every command: `--cut-power --cut-feed --cut-passes --eng-power --eng-feed --eng-passes --line-gap`. Defaults match a 20 W diode on 3 mm plywood (cut S729 F110 x3, engrave S190 F2200); if the user names their machine or wood, use their numbers (no machine presets are bundled; a personal `~/.supercutter/MaterialDB.csv` appears in the GUI as a quick setup).

## How to work

1. Ask only what is missing and matters: dimensions, wood thickness (measure the real board), kerf if known, and the laser settings. Otherwise use the defaults and say so.
2. Run the command, then LOOK at the previews (`box_3d.png`, `sliceform_3d.png`, the layout SVGs) before reporting. Show or link them.
3. Report: pieces/sheets, estimated minutes, warnings (fragile teeth, parts too big for the sheet), where the `.nc` files are.
4. Remind the user to do the slot test (`sliceform_slot_test.nc`) or a test joint on scrap wood first and tune `--kerf`: joints that are too tight/loose are kerf problems. Tell them to check origin/homing and run a frame before cutting.
5. Cut order in every file: engraving first, then holes, then outlines, so pieces never move before they are engraved.

Notes: box panels are drawn seen from outside, so engraved images are never mirrored. Slice labels are engraved numbers; the assembly guide shows the order. Never claim the G-code was tested on a machine.
