"""A fireplace: its brick, and the firebox cut into it and into the wall behind."""
import numpy as np
from shapely.geometry import Polygon, box

import solids as S

SOOT = .04   # feet: how thick the dark lining is
LIP = .03    # it begins this far behind the face, so that the edge of the opening is brick; behind a facing that is thinner, just behind that
HEARTH = .03  # the floor of the firebox, over the floor of the room
UP = dict(runs=[0, 1, 0])  # the way bricks on end run, in the file's own directions: the catalog lays its pattern by it


def build(h, f):
    n, level, node = h.number, f["level"], f"feature_{f['slug']}"
    z0, top = n(h.levels[level]["floor"]), n(f["top"])
    (p, q), material, conf = map(np.array, h.points(f["face"])), f.get("material", "brick"), dict(conf=f["conf"])
    d = (q - p) / np.linalg.norm(q - p)
    into = np.array([d[1], -d[0]]) * (1 if f.get("side", "right") == "right" else -1)  # where the brick is for somebody who walks from p to q

    def plan(region):
        """a region of (feet along the face, feet behind it), in the house"""
        return Polygon([tuple(p + d * s + into * b) for s, b in region.exterior.coords[:-1]])

    def band(a, b):
        return S.block(-1e3, 1e3, -1e3, 1e3, z0 + a, z0 + b)

    long, high, fire = float(np.linalg.norm(q - p)), n(f["high"]), h.points(f["firebox"])
    body = h.region(f["outline"]) if "outline" in f else plan(box(0, 0, long, n(f["deep"])))
    brick = S.prism(body, z0, z0 + top)
    (a, _), (b, _) = fire[0], fire[-1]
    lip = LIP if "deep" not in f or n(f["deep"]) > 2 * LIP else n(f["deep"]) + .01
    hollow = S.prism(plan(Polygon(fire).union(box(a, -.5, b, .001))), z0 + HEARTH, z0 + high)
    sill = S.prism(plan(box(a, -.02, b, .001)), z0 - .01, z0 + HEARTH)  # from just before the brick, or a skin of it stays at the sill
    shell = S.prism(plan(S.grow(Polygon(fire), SOOT).intersection(box(-99, lip, 99, 99))), z0 - .01, z0 + high + SOOT)
    shell += S.prism(plan(box(a, 0, b, lip + .01)), z0 - .01, z0 + HEARTH)
    within = S.prism(plan(S.grow(Polygon(fire), SOOT)), z0 + HEARTH, z0 + high) ^ S.prism(h.region(f"rooms {level}"), z0, z0 + high)
    if (within - S.union([S.prism(S.grow(body, .05), z0, z0 + high), *map(h.made, f.get("cut", []))])).volume() > .25:
        h.odd.append(f"{f['slug']}: its firebox comes out into a room; the brick is to the {f.get('side', 'right')} of face, from its first point to its second")
    for name in f.get("cut", []):
        h.change(name, hollow + shell + sill, lambda was, m: was - m)
    brick -= hollow + shell + sill
    past = 0 if "outline" in f else .02  # an outline may go on past the face: those bricks do not stand
    upper = high + n(f.get("lintel", 0))
    over = band(high, upper if upper < top - .01 else top + 1) ^ S.prism(plan(box(-past, -.1, long + past, .3)), z0, z0 + top + 1) if "lintel" in f else S.EMPTY
    cap = band(top - n(f["cap"]), top) if "cap" in f else S.EMPTY
    h.add(node, f"level_{level}", brick - over - cap, material, **conf)
    if "lintel" in f:
        h.add(f"{node}-lintel", node, (brick ^ over) - cap, material, **conf, **UP)
    if "cap" in f:
        cap_brick = brick ^ cap
        if "over" in f:
            cap_brick += S.prism(plan(box(0, -n(f["over"]), long, .02)), z0 + top - n(f["cap"]), z0 + top)
        h.add(f"{node}-top", node, cap_brick, material, **conf, **UP)
    inside = f.get("firebox_node", {})
    h.add(inside.get("name", f"{node}-firebox"), inside.get("parent", node), shell - hollow, "dark", **conf)
