"""Writes requirements.txt beside this file: the versions below, each with the hash of every wheel for macOS and Linux.

usage: python3 -I pins.py        (needs pypi.org)

numpy, shapely and manifold3d for Python 3.12 and newer stay as in the catalog's own builder: another version may
cut the same faces into other triangles. This file is not in the zip that the catalog gives out."""
import json
import pathlib
import re
import urllib.request

OLD, NEW = 'python_version < "3.12"', 'python_version >= "3.12"'
WANT = [("manifold3d", "3.5.5", ""), ("numpy", "2.5.5", NEW), ("numpy", "2.4.6", OLD), ("pillow", "13.0.0", ""), ("scipy", "1.18.1", NEW), ("scipy", "1.17.1", OLD),
        ("shapely", "2.2.0", ""), ("trimesh", "5.2.2", "")]
OURS = re.compile(r"-(cp31[1-5])-\1-(macosx|manylinux)|-py3-none-any")

lines = ["# Python 3.11 to 3.15 on macOS and Linux, 64 bit."]
for name, version, where in WANT:
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json") as r:
        wheels = [u for u in json.load(r)["urls"] if u["filename"].endswith(".whl") and OURS.search(u["filename"])]
    if not wheels:
        raise SystemExit(f"no wheel of {name} {version}")
    lines.append(" \\\n".join([f"{name}=={version}" + (f" ; {where}" if where else "")] + sorted(f"    --hash=sha256:{u['digests']['sha256']}" for u in wheels)))
out = pathlib.Path(__file__).with_name("requirements.txt")
out.write_text("\n".join(lines) + "\n")
print(out, len(lines) - 1, "packages")
