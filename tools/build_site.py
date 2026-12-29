"""Builds the web version in site/: the same GUI, with the Python package run in the browser by Pyodide.

Run: python tools/build_site.py, then: python -m http.server -d site
"""
import hashlib
import re
import shutil
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
WHEELS = {     # pure Python packages that Pyodide does not ship
    "svgpathtools.whl": ("https://files.pythonhosted.org/packages/98/4b/9128c82796479426fba219a5b0da70bbf8f1f0b571a54cc7a420cea0e9c4/"
                         "svgpathtools-1.7.2-py2.py3-none-any.whl", "ecb1885f7c6363be2903f39d8584ed772bd055a2e92044f43d412780b1d4c283"),
    "trimesh.whl": ("https://files.pythonhosted.org/packages/4f/08/d04a8366644150f260ff231ee56d944cfdb14fd142590f122e857d5e915d/"
                    "trimesh-5.2.6-py3-none-any.whl", "157a7a72b69928e3664e308635e9ab70cd494fa49d6dbaab8882b6d1e65a7ae4"),
}


def build(site: Path = SITE) -> Path:
    shutil.rmtree(site, ignore_errors=True)
    shutil.copytree(ROOT / "supercutter" / "web", site)
    for name in ("worker.js", "online.js", "online.css"):
        shutil.copy(ROOT / "online" / name, site)
    shutil.copy(ROOT / "docs" / "media" / "cybermage.png", site)
    for name, (url, sha) in WHEELS.items():
        data = urllib.request.urlopen(url, timeout=60).read()
        if hashlib.sha256(data).hexdigest() != sha:
            raise SystemExit(f"{name}: wrong checksum")
        (site / name).write_bytes(data)
    with zipfile.ZipFile(site / "app.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted((ROOT / "supercutter").glob("*.py")):
            z.write(p, f"supercutter/{p.name}")
        z.write(ROOT / "LICENSE", "supercutter/LICENSE")

    page = (site / "index.html").read_text(encoding="utf-8")
    header = (ROOT / "online" / "header.html").read_text(encoding="utf-8")
    for mark, new in (("<body>\n", "<body>\n" + header),
                      ('<script src="app.js">', '<script src="online.js"></script>\n<script src="app.js">')):
        if page.count(mark) != 1:
            raise SystemExit(f"index.html: expected one {mark!r}")
        page = page.replace(mark, new)
    (site / "index.html").write_text(page, encoding="utf-8")

    # new content, new addresses: a browser never mixes two versions
    stamp = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(site.iterdir()))).hexdigest()[:10]
    for p in site.iterdir():
        if p.suffix == ".html":
            p.write_text(re.sub(r'((?:src|href)="[\w.-]+\.(?:js|css))"', rf'\1?v={stamp}"', p.read_text(encoding="utf-8")), encoding="utf-8")
        elif p.name in ("worker.js", "online.js"):
            p.write_text(p.read_text(encoding="utf-8").replace("__V__", stamp), encoding="utf-8")
    return site


if __name__ == "__main__":
    out = build()
    print(f"{out.name}/ ready, {sum(p.stat().st_size for p in out.iterdir()) / 1e6:.1f} MB")
