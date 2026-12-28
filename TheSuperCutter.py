"""TheSuperCutter launcher: starts the local server and opens the HTML GUI in your browser."""
import argparse

from supercutter.server import run

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    run(a.port, not a.no_browser)
