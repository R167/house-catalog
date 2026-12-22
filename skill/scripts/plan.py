"""Clean floor plans to write on, from a house model's data.

usage: plan.py house.json OUTDIR [--level NAME] [--ask X0,Y0,X1,Y1] [--title TEXT] [--ppf N]

Without --ask: plan-<level>.png of each level, with walls, windows (blue), doors (orange), room names, a 1 ft grid and a scale bar.
With --ask (one line, in the model's feet; needs --level): ask-<level>.png, cropped around a red line with "? m" beside it.

house.json: places [{name, level, kind, polygon_ft}], openings [{level, kind: window|door|garage-door|opening, p0_ft, p1_ft}], y up the plan.
It has no walls, so what lies between rooms up to 1.6 ft apart is drawn as wall, and the outside walls are half a foot thick.
A place of the kind "outdoor" (a deck, a driveway) gets a thin outline and no walls.
Needs shapely and rsvg-convert. The output shows the inside of a house: keep it out of git."""
import argparse
import html
import json
import math
import pathlib
import subprocess
import sys

from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "model"))
from limits import level_name

OUTSIDE, GAP = .5, .8  # feet: an outside wall's thickness, and half of the widest gap between rooms that counts as wall


def path(g):
    polys = [q for q in getattr(g, "geoms", [g]) if q.geom_type == "Polygon"]
    return "".join("M" + "L".join(f"{x:.3f} {-y:.3f}" for x, y in r.coords) + "Z" for q in polys for r in [q.exterior, *q.interiors])


def line(x0, y0, x1, y1, color, width):
    return f'<line x1="{x0:.3f}" y1="{-y0:.3f}" x2="{x1:.3f}" y2="{-y1:.3f}" stroke="{color}" stroke-width="{width}"/>'


def grid(x0, y0, x1, y1):
    s = ""
    for step, color, width in ((1, "#eef1f4", .025), (5, "#dfe4ea", .04)):
        s += "".join(line(x, y0, x, y1, color, width) for x in range(math.ceil(x0 / step) * step, math.floor(x1) + 1, step))
        s += "".join(line(x0, y, x1, y, color, width) for y in range(math.ceil(y0 / step) * step, math.floor(y1) + 1, step))
    return s


def asked(x0, y0, x1, y1):
    n = math.hypot(x1 - x0, y1 - y0)
    if n < .1:
        raise SystemExit("--ask: the two ends are the same place")
    dx, dy = (x1 - x0) / n, (y1 - y0) / n
    s = line(x0, y0, x1, y1, "#d92d20", .1)
    s += "".join(line(x - dy * .35, y + dx * .35, x + dy * .35, y - dx * .35, "#d92d20", .1) for x, y in ((x0, y0), (x1, y1)))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return s + (f'<rect x="{cx-.85:.3f}" y="{-cy-.5:.3f}" width="1.7" height="1" rx=".2" fill="#fff" stroke="#d92d20" stroke-width=".05"/>'
                f'<text x="{cx:.3f}" y="{-cy+.25:.3f}" font-size=".7" font-weight="bold" fill="#d92d20" text-anchor="middle">? m</text>')


def draw(house, level, title, ask):
    rooms = [(p["name"], Polygon(p["polygon_ft"]).buffer(0), p.get("kind") == "outdoor") for p in house["places"] if p["level"] == level]
    inside = unary_union([q for _, q, outdoor in rooms if not outdoor])
    walls = inside.buffer(GAP, join_style="mitre").buffer(OUTSIDE - GAP, join_style="mitre").difference(inside)
    cut = [(o, LineString([o["p0_ft"], o["p1_ft"]])) for o in house["openings"] if o["level"] == level]
    # An opening's line may lie anywhere in its wall, so the gap is as deep as a thick wall.
    walls = walls.difference(unary_union([c.buffer(.6, cap_style="flat") for _, c in cut]))
    if ask:
        x0, x1 = min(ask[0], ask[2]) - 5, max(ask[0], ask[2]) + 5
        y0, y1 = min(ask[1], ask[3]) - 5, max(ask[1], ask[3]) + 5
    else:
        x0, y0, x1, y1 = unary_union([walls] + [q for _, q, _ in rooms]).bounds
        x0, y0, x1, y1 = x0 - 3, y0 - 4, x1 + 3, y1 + 3
    s = f'<rect x="{x0}" y="{-y1}" width="{x1-x0}" height="{y1-y0}" fill="#fff"/>' + grid(x0, y0, x1, y1)
    s += "".join(f'<path d="{path(q)}" fill="none" stroke="#9aa3ad" stroke-width=".05"/>' for _, q, outdoor in rooms if outdoor)
    s += f'<path fill="#33373c" fill-rule="evenodd" d="{path(walls)}"/>'
    for o, c in cut:
        a, b = c.coords
        if o["kind"] == "window":
            s += f'<path d="{path(c.buffer(.2, cap_style="flat"))}" fill="#fff" stroke="#3b82c4" stroke-width=".05"/>' + line(*a, *b, "#3b82c4", .05)
        elif o["kind"] != "opening":
            s += line(*a, *b, "#c0622f", .1)
    s += '<g text-anchor="middle" fill="#5a6470">'
    for name, q, _ in rooms:
        c = q.centroid if q.contains(q.centroid) else q.representative_point()
        s += f'<text x="{c.x:.2f}" y="{-c.y:.2f}" font-size="{.32 if q.area < 30 else .5}">{html.escape(name.split(" (")[0])}</text>'
    s += "</g>"
    if ask:
        s += asked(*ask)
    else:
        bx, by = x0 + 1, y0 + 1.2
        s += line(bx, by, bx + 5, by, "#33373c", .12) + line(bx, by - .2, bx, by + .2, "#33373c", .06) + line(bx + 5, by - .2, bx + 5, by + .2, "#33373c", .06)
        s += f'<g fill="#33373c"><text x="{bx+5.4}" y="{-by+.15}" font-size=".45">5 ft (grid: 1 ft)</text>'
        s += f'<text x="{bx}" y="{-y1+1.2}" font-size=".6">{html.escape(title or level + " level")}</text></g>'
    return s, (x0, -y1, x1 - x0, y1 - y0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("house", type=pathlib.Path)
    p.add_argument("outdir", type=pathlib.Path)
    p.add_argument("--level")
    p.add_argument("--ask", help="X0,Y0,X1,Y1 in feet; write --ask=-1,2,3,4 when the first is negative")
    p.add_argument("--title")
    p.add_argument("--ppf", type=int, default=56, help="pixels per foot (default 56)")
    a = p.parse_args()
    house = json.loads(a.house.read_text())
    levels = list(dict.fromkeys(level_name(q["level"]) for q in house["places"]))
    if a.level and a.level not in levels:
        p.error(f"no level {a.level}; there are {', '.join(levels)}")
    ask = None
    if a.ask:
        if not a.level:
            p.error("--ask needs --level")
        ask = [float(v) for v in a.ask.split(",")]
        if len(ask) != 4:
            p.error("--ask takes four numbers")
    a.outdir.mkdir(parents=True, exist_ok=True)
    for level in [a.level] if a.level else levels:
        body, (x, y, w, h) = draw(house, level, a.title, ask)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x:.2f} {y:.2f} {w:.2f} {h:.2f}" width="{w*a.ppf:.0f}" height="{h*a.ppf:.0f}" '
               f'font-family="Helvetica,Arial,sans-serif">{body}</svg>')
        out = a.outdir / f"{'ask' if ask else 'plan'}-{level}.png"
        try:
            subprocess.run(["rsvg-convert", "-b", "white", "-o", str(out)], input=svg.encode(), check=True, timeout=60)
        except FileNotFoundError:
            out.with_suffix(".svg").write_text(svg)
            raise SystemExit(f"wrote {out.with_suffix('.svg')}; for a PNG install rsvg-convert (package librsvg, or librsvg2-bin on Debian)")
        print(out, f"{w*a.ppf:.0f}x{h*a.ppf:.0f}")


if __name__ == "__main__":
    main()
