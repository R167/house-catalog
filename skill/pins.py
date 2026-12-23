"""Writes requirements.txt and requirements-test.txt beside this file: the versions below, each with the hash of every wheel for macOS and Linux.

usage: python3 -I pins.py        (needs pypi.org)

numpy, shapely and manifold3d for Python 3.12 and newer stay as in the catalog's own builder: another version may
cut the same faces into other triangles. This file is not in the zip that the catalog gives out."""
import json
import pathlib
import re
import urllib.request

OLD, NEW = 'python_version < "3.12"', 'python_version >= "3.12"'
WANT = [("manifold3d", "3.5.5", ""), ("numpy", "2.5.5", NEW), ("numpy", "2.4.6", OLD), ("pillow", "13.0.0", ""), ("pillow_heif", "1.9.0", ""), ("scipy", "1.18.1", NEW), ("scipy", "1.17.1", OLD),
        ("shapely", "2.2.0", ""), ("trimesh", "5.2.2", "")]
TEST = [("iniconfig", "2.3.1", ""), ("packaging", "26.4", ""), ("pluggy", "1.7.0", ""), ("pygments", "2.21.0", ""), ("pytest", "9.2.0", ""), ("pytest-timeout", "2.4.0", ""), ("ruff", "0.17.8", "")]
OURS = re.compile(r"-(cp31[1-5])-\1-(macosx|manylinux)|-py3-none-(any|macosx|manylinux)")



def write(name, first, want):
    lines = [first]
    for package, version, where in want:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=30) as r:
            wheels = [u for u in json.load(r)["urls"] if u["filename"].endswith(".whl") and OURS.search(u["filename"])]
        if not wheels:
            raise SystemExit(f"no wheel of {package} {version}")
        lines.append(" \\\n".join([f"{package}=={version}" + (f" ; {where}" if where else "")] + sorted(f"    --hash=sha256:{u['digests']['sha256']}" for u in wheels)))
    out = pathlib.Path(__file__).with_name(name)
    out.write_text("\n".join(lines) + "\n")
    print(out, len(lines) - 1, "packages")


write("requirements.txt", "# Python 3.11 to 3.15 on macOS and Linux, 64 bit.", WANT)
write("requirements-test.txt", "# What the tests of the scripts need besides: pip install --only-binary :all: --require-hashes -r requirements.txt -r requirements-test.txt", TEST)
