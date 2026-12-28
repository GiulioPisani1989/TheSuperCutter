"""Wrapper: runs the TheSuperCutter command line from wherever this skill is installed.

Finds the repo via $SUPERCUTTER_HOME, or by walking up from this file (project skill).
"""
import os
import sys
from pathlib import Path


def find_home():
    candidates = [os.environ.get("SUPERCUTTER_HOME", "")] + [str(p) for p in Path(__file__).resolve().parents]
    for c in candidates:
        if c and (Path(c) / "supercutter" / "cli.py").is_file():
            return Path(c)
    sys.exit("TheSuperCutter repo not found. Set SUPERCUTTER_HOME to the folder that contains the 'supercutter' package.")


if __name__ == "__main__":
    home = find_home()
    sys.path.insert(0, str(home))
    from supercutter.cli import main
    sys.exit(main())
