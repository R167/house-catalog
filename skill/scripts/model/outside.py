"""What is around a house: what carries a deck, its rails, and the ground."""
import numpy as np
from shapely.geometry import LineString, Point, Polygon, box
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

import solids as S
from limits import Mistake, within


def deck(h, d):
    """the boards as they look from below, joists, beam, posts and rails of one [[outdoor]]"""
    n, floor = h.number, h.outdoor(d["of"])
    region, top = h.region(floor["outline"]), n(floor["z"])
    low = top - n(floor.get("thick", .15))  # the underside of the boards
    name, conf, wide = d.get("name", "deck"), dict(conf=d["conf"]), n(d.get("wide", .125))
    material = d.get("material", "wood")
    x0, y0, x1, y1 = region.bounds

    def strip(axis, a, b):
        """what of the deck lies from a to b, for something that runs along the axis"""
        return region.intersection(box(x0 - 1, a, x1 + 1, b) if axis == "x" else box(a, y0 - 1, b, y1 + 1))

    def places(v, start, end):
        """where the repeated ones begin: a list, or {from, apart}"""
        if isinstance(v, list):
            return [n(a) for a in v]
        first, apart = n(v["from"]), n(v["apart"])
        if apart <= 0:
            raise Mistake(f"[[deck]] of {d['of']}: apart = {v['apart']}; it is the distance from one to the next")
        within("copies", (end - start) / apart, f"[[deck]] of {d['of']}, {v['apart']} ft apart")
        return [first + apart * k for k in range(int(np.ceil((start - first) / apart - 1)), int((end - first) / apart) + 1)]

    along = d["joists"].get("along", "y")
    under = n(d["joists"]["under"])
    if "boards" in d:  # from above the floor stays one plain slab; from below it is hollow, with the boards in it and a dark sheet over them that shows in the gaps
        b, inside = d["boards"], S.grow(region, -wide)
        gap, sheet = n(b["gap"]), low + .027  # the gaps are only grooves: deeper, their sides would catch light and shine
        across = "x" if along == "y" else "y"
        h.change(f"floor_{d['of']}", S.prism(inside, low - .1, sheet), lambda was, m: was - m)
        h.add(f"{name}_gaps", "site", S.prism(inside, sheet - .012, sheet), "dark", **conf)
        runs = places(b, *((y0, y1) if across == "x" else (x0, x1)))
        boards = unary_union([strip(across, a + gap / 2, a + n(b["apart"]) - gap / 2) for a in runs])
        h.add(f"{name}_boards", "site", S.prism(boards.intersection(inside), low, sheet - .012), b.get("material", material), **conf)
    frame = [S.ring(region, wide)]
    frame += [strip(along, a, a + wide) for a in places(d["joists"]["at"], *((x0, x1) if along == "y" else (y0, y1)))]
    h.add(f"{name}_frame", "site", S.prism(unary_union(frame), under, low), d["joists"].get("material", material), **conf)
    if "beam" in d:
        b = d["beam"]
        h.add(f"{name}_beams", "site", S.union(S.bar(*h.points(line), n(b["wide"]), n(b["under"]), under - .001) for line in b["lines"]), b.get("material", material), **conf)
    if "posts" in d:
        p, half = d["posts"], n(d["posts"]["wide"]) / 2
        posts = [S.block(x - half, x + half, y - half, y + half, *map(n, p["z"])) for x, y in h.points(p["at"])]
        h.add(f"{name}_posts", "site", S.union(posts), p.get("material", material), **conf)
    if "rail" in d:
        h.add(f"{name}_rail", "site", rail(h, d["rail"], top), d["rail"].get("material", material), **conf)


def rail(h, r, floor):
    """posts with a board on top, and thin bars that run along between them"""
    n, m = h.number, S.EMPTY
    high, post, bar, (wide, thick) = n(r["high"]), n(r.get("post", .3)), n(r.get("bar", .03)), map(n, r.get("cap", [.45, .15]))
    for line in r["lines"]:
        corners = [np.array(p) for p in h.points(line)]
        for a, b in zip(corners, corners[1:]):
            m += S.bar(a, b, wide, floor + high - thick, floor + high)
            parts = max(1, round(within("copies", np.linalg.norm(b - a) / max(n(r.get("apart", 7)), 1e-9), "the posts of a rail")))
            for k in range(parts + 1):
                x, y = a + (b - a) * k / parts
                m += S.block(x - post / 2, x + post / 2, y - post / 2, y + post / 2, floor, floor + high - thick)
            for z in r.get("bars", []):
                m += S.bar(a, b, bar, floor + n(z), floor + n(z) + bar)
    return m


def ground(h, g):
    """Ground through known heights, flat in between. It also goes a little under the treads of the steps, and up to the edges of the drives and paths, that it follows."""
    n, known, taken, out = h.number, [], [], []
    for slug in g.get("follow", []):
        if slug in h.steps:
            points, area = beside_steps(h.steps[slug], n(g.get("beside", 1)))
        else:
            points, area, solid = beside_paving(h, h.outdoor(slug))
            out.append(solid)
        known += [p for p in points if not any(a.buffer(-.01).contains(Point(p[:2])) for a in taken)]
        taken.append(area)
    known += [p for p in h.points(g["at"]) if not any(a.contains(Point(p[:2])) for a in taken)]
    flat = []
    for p in known:  # two in one place would make a wall
        if all(np.hypot(p[0] - q[0], p[1] - q[1]) > .05 for q in flat):
            flat.append(p)
    solid = S.terrain(flat, n(g["bottom"])) - S.union(out) - h.solid(g.get("less", []))
    column = lambda outline: S.prism(h.region(outline), -1e3, 1e3)
    if "outline" in g:
        solid ^= column(g["outline"])
    left = solid
    for p in [*g.get("pieces", []), {"name": g["name"]}]:  # the rest has the ground's own name
        piece = left ^ column(p["outline"]) if "outline" in p else left
        piece = S.union(bit for bit in piece.decompose() if bit.volume() > .01)  # no scrap where an outline runs along a wall
        if piece.volume() < .01:
            raise Mistake(f"[[ground]] {g['name']}: nothing is left for {p['name']}")
        h.add(p["name"], "site", piece, p.get("material", g.get("material", "ground")), conf=p.get("conf", g["conf"]))
        left = left - column(p["outline"]) if "outline" in p else left
    for slug in g.get("follow", []):
        over = S.union(S.prism(S.grow(tread, -.02), top + .005, top + 4) for tread, top in h.steps[slug]["treads"]) if slug in h.steps else S.EMPTY
        if (both := (solid ^ over).volume()) > .01:
            h.odd.append(f"{g['name']} comes {both:.2f} cubic feet over the treads of {slug}: give it heights closer to them")


def edge(h, o):
    """a row of bricks along the edge of a drive, a path or a patio, taken out of its paving: one part for each stretch, with the way its bricks run"""
    n, e, slab = h.number, o["edge"], f"floor_{o['slug']}"
    at = np.array(orient(h.region(o["outline"])).exterior.coords)[:-1]
    to = np.roll(at, -1, axis=0)
    way = (to - at) / np.linalg.norm(to - at, axis=1)[:, None]
    inward = np.stack([-way[:, 1], way[:, 0]], 1)
    half = inward + np.roll(inward, 1, axis=0)  # each corner is cut in half between its two stretches
    inner = at + half * n(e["wide"]) * 2 / (half * half).sum(1)[:, None]
    bare = unary_union([LineString(h.points(line)).buffer(.01) for line in e.get("except", [])])
    h.add(e["node"], "site", conf=e.get("conf", o["conf"]))
    paving, rows = h.made(slab), []
    for i, (p, q) in enumerate(zip(at, to)):
        if not bare.contains(LineString([p, q])):
            rows.append(S.prism(Polygon([p, q, inner[(i + 1) % len(at)], inner[i]]), -1e3, 1e3))
            h.add(f"{e['node']}-{len(rows)}", e["node"], paving ^ rows[-1], e["material"], conf=e.get("conf", o["conf"]), runs=[round(float(way[i][0]), 4), 0, round(-float(way[i][1]), 4)])
    h.change(slab, S.union(rows), lambda was, m: was - m)


def beside_steps(steps, beside, under=.13):
    """known heights: under each edge the ground is a little lower than the tread below it, and goes level from there to both sides"""
    points, area = [], [tread for tread, _ in steps["treads"]]
    heights = [steps["from"], *(top - under for _, top in steps["treads"])]
    for (p, q), z in zip(steps["edges"], heights):
        p, q = np.array(p), np.array(q)
        out = (q - p) / np.linalg.norm(q - p) * beside
        for c in (p - out, *(p + (q - p) * t for t in np.linspace(0, 1, 1 + int(np.ceil(np.linalg.norm(q - p))))), q + out):
            points.append((*c, z))
    a, b = (np.array(e) for e in steps["edges"][0])
    return points, unary_union([*area, *(LineString([p[:2] for p in points[k:k + 2]]).buffer(.05) for k in range(len(points) - 1)), LineString([a, b]).buffer(.05)])


def beside_paving(h, o, under=.04):
    """known heights along the edge and over the middle of a drive or a path, and the solid to take out of the ground for it"""
    n, region = h.number, h.region(o["outline"])
    if "sheet" in o:
        x, y = (np.array([n(v) for v in o["sheet"][k]]) for k in "xy")
        within("heights in one sheet", len(x) * len(y), o["slug"])
        z = np.array([[n(v) for v in row] for row in o["sheet"]["z"]])
        thick = n(o["sheet"].get("thick", .15))
        top = lambda a, b: float(np.interp(b, y, [np.interp(a, x, row) for row in z]))
        solid = S.sheet(x, y, z + 6, thick + 6.02)
        if o.get("trim"):
            solid ^= S.prism(S.grow(region, .02), -1e3, 1e3)
        else:
            region = box(x[0], y[0], x[-1], y[-1])
    else:
        x, y, level, thick = [], [], n(o["z"]), n(o.get("thick", .15))
        top, solid = lambda a, b: level, S.prism(region, level - thick - .02, level + 6)
    points = [(*c, top(*c) - under) for c in region.exterior.segmentize(3).coords[:-1]]
    points += [(a, b, top(a, b) - under) for a in x[1:-1] for b in y[1:-1]]
    return points, region, solid
