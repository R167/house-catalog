#!/usr/bin/env python3
"""Draws the app icon: the corner of a room with the app's aiming mark on one wall.

python3 icon/make.py   (needs rsvg-convert and magick)

Writes the SVGs and preview.png here, and the PNGs the app is built with into RoomCapture/Assets.xcassets.
The yellow and the near-black are the house catalog's label tape.
"""
import json, pathlib, subprocess, tempfile

HERE = pathlib.Path(__file__).resolve().parent
SET = HERE.parent / "RoomCapture/Assets.xcassets/AppIcon.appiconset"
# The floor is never near-black: on a dark home screen the icon would lose its lower edge.
VARIANTS = {  # left wall, right wall, floor, mark
    "light": ("#dfad1c", "#f5cf3b", "#3a5468", "#15202a"),
    "dark": ("#1a2630", "#283b4b", "#557086", "#f5cf3b"),
    "tinted": ("#262626", "#3c3c3c", "#707070", "#f5f5f5"),  # iOS colours it by brightness
}


# Room Capture Dev, the app that phone.sh installs: blue walls and a word, so that nobody opens the wrong one.
DEV = {
    "light": ("#1d7f9c", "#3fb4d1", "#3a5468", "#ffffff"),
    "dark": ("#123a4a", "#1c5a70", "#557086", "#7fdcf5"),
    "tinted": VARIANTS["tinted"],
}


def svg(left, right, floor, mark, word=""):
    if word:
        word = f'''
  <rect y="744" width="1024" height="280" fill="#101820"/>
  <text x="512" y="958" text-anchor="middle" font-family="Helvetica" font-weight="bold" font-size="220" letter-spacing="24" fill="#ffffff">{word}</text>'''
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
  <rect width="1024" height="1024" fill="{floor}"/>
  <path d="M0 0H320V690L0 850Z" fill="{left}"/>
  <path d="M320 0H1024V971.6L320 690Z" fill="{right}"/>
  <!-- Lies in the right wall: the slope is that of the wall's lower edge -->
  <g transform="matrix(0.92 0.368 0 1 650 455)">
    <circle r="202" fill="none" stroke="{mark}" stroke-width="84"/>
    <circle r="78" fill="{mark}"/>
  </g>{word}
</svg>
"""


def run(*a):
    subprocess.run([str(x) for x in a], check=True)


def main():
    draw(SET, VARIANTS)
    draw(SET.with_name("AppIconDev.appiconset"), DEV, "DEV", "dev-")
    preview()


def draw(SET, variants, word="", prefix=""):
    SET.mkdir(parents=True, exist_ok=True)
    images = []
    for name, colors in variants.items():
        (HERE / f"{prefix}{name}.svg").write_text(svg(*colors, word))
        with tempfile.TemporaryDirectory() as tmp:
            run("rsvg-convert", "-w", 1024, HERE / f"{prefix}{name}.svg", "-o", f"{tmp}/i.png")
            run("magick", f"{tmp}/i.png", "-alpha", "off", "-strip", f"PNG24:{SET / f'{name}.png'}")
        image = {"filename": f"{name}.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}
        if name != "light":
            image["appearances"] = [{"appearance": "luminosity", "value": name}]
        images.append(image)
    info = {"author": "xcode", "version": 1}
    (SET / "Contents.json").write_text(json.dumps({"images": images, "info": info}, indent=2) + "\n")
    (SET.parent / "Contents.json").write_text(json.dumps({"info": info}, indent=2) + "\n")


def preview():
    """Every version at 1x pixels on light and dark, with an approximate iOS corner mask. Last: two example tints."""
    sizes, x0 = (360, 180, 120, 87, 60, 40, 29), 30
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        sources = {n: SET / f"{n}.png" for n in VARIANTS}
        for tint, color in (("tint-blue", "#6db6ff"), ("tint-red", "#ff8a7a")):
            sources[tint] = tmp / f"{tint}.png"
            run("magick", SET / "tinted.png", "-colorspace", "sRGB", "+level-colors", f"black,{color}", sources[tint])
        n, e = 5, 512  # superellipse, close to the shape iOS cuts
        import math
        f = lambda v: math.copysign(abs(v) ** (2 / n), v)
        pts = " ".join(f"{e + e * f(math.cos(a)):.1f},{e + e * f(math.sin(a)):.1f}" for a in (i * math.pi / 360 for i in range(720)))
        (tmp / "m.svg").write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024"><polygon points="{pts}" fill="#fff"/></svg>')
        run("rsvg-convert", "-w", 1024, tmp / "m.svg", "-o", tmp / "m.png")
        width, rowh = sum(sizes) + 24 * len(sizes) + 2 * x0, 390
        cmd = ["magick", "-size", f"{2 * width}x{rowh * len(sources) + 30}", "xc:#f2f2f7", "-fill", "#101014", "-draw", f"rectangle {width},0 {2 * width},9999"]
        for row, (name, src) in enumerate(sources.items()):
            run("magick", src, "-colorspace", "sRGB", tmp / "m.png", "-alpha", "off", "-compose", "CopyOpacity", "-composite", f"PNG32:{tmp / f'{name}-cut.png'}")
            for side in (0, width):
                x = side + x0
                for s in sizes:
                    cmd += ["(", f"PNG32:{tmp / f'{name}-cut.png'}", "-resize", f"{s}x{s}", ")", "-geometry", f"+{x}+{30 + row * rowh}", "-compose", "Over", "-composite"]
                    x += s + 24
        run(*cmd, HERE / "preview.png")


main()
