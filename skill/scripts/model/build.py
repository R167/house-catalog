"""Builds a house model from its description.

usage: build.py FOLDER [--out DIR]
       build.py FOLDER --edits EDITS.json --out DIR      tries a change: builds, checks, and compares with what FOLDER gives now

FOLDER holds house.toml (references/building.md), after a fit also fitted.json, and the .json file that house.toml may name. It is read as data: nothing in it is run.
Writes house.glb and house.json to DIR, by default FOLDER. Both show the inside of a house: keep them out of git.

EDITS.json is a list of {"file": "house.toml", "old": "text that is there", "new": "text to put there"}, made in this order, as the edits of house_build.
Each old has to be in exactly one place of its file; if one is not, nothing is written. FOLDER stays as it is: DIR, a new or empty folder, gets the changed files and their model.
Exit 1: an edit does not fit, the model cannot be built, or check.py finds a fault. A difference is no fault."""
import argparse
import contextlib
import io
import json
import pathlib
import shutil
import sys
import tempfile

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import split, unary_union

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fence
import fireplace
import glb
import outside
import solids as S
import stairs
from describe import KINDS, SLAB, Description, whole
from limits import Mistake, within

MATERIALS = dict(
    wall=(.93, .92, .89), outside=(.90, .89, .86), ceiling=(.95, .95, .94), roof=(.36, .31, .28), structure=(.90, .89, .86), concrete=(.80, .79, .76), brick=(.55, .28, .20),
    door=(.78, .74, .66), glass=(.55, .72, .85), white=(.97, .97, .96), stair=(.66, .42, .24), wood=(.72, .52, .33), tile=(.80, .82, .82), carpet=(.66, .62, .60),
    deck=(.58, .38, .25), paving=(.56, .48, .42), ground=(.42, .36, .28), dark=(.12, .11, .10), metal=(.45, .42, .40))
LEAF = .14  # feet: how thick a door is
HIGH = 200  # feet: over every roof
OUTSIDE_DEEP = .62  # feet: what of a wall is this near the outline counts as its outside part


class House(Description):
    """the description, and the nodes made from it so far."""

    def __init__(self, folder):
        super().__init__(folder)
        self.nodes = {n: dict(parent="", solid=None, material=None, extras=None) for n in [*(f"level_{v}" for v in self.levels), "roof", "site"]}
        self.colors = {**MATERIALS, **self.doc.get("materials", {})}
        self.wall = self.number(self.house.get("outside_wall", .5))
        self.steps = {}  # of each stair, where its treads are
        self.fences = []  # of each, its name and places along the underside of its boards
        self.odd = []    # what came up while building, to say at the end

    def add(self, name, parent, solid=None, material="wall", **extras):
        """a node with a closed solid, or an empty one that only holds others"""
        if name in self.nodes:
            raise Mistake(f"there are two parts called {name}")
        if solid is not None and material not in self.colors:
            raise Mistake(f"{name}: no material is called {material}; there are {', '.join(self.colors)}")
        if solid is None or not solid.is_empty():
            self.nodes[name] = dict(parent=parent, solid=solid, material=material, extras=extras or None)
            within("parts", len(self.nodes), name)

    def made(self, name):
        if name not in self.nodes or self.nodes[name]["solid"] is None:
            raise Mistake(f"there is no solid called {name} yet")
        return self.nodes[name]["solid"]

    def change(self, name, solid, how):
        self.nodes[name]["solid"] = how(self.made(name), solid)

    # ---- walls: the outline of a level less its rooms. Outside they run from under their own floor to under the next one.
    def make_level(self, v):
        name = v["name"]
        n, outline = self.number, self.region(v["outline"])
        floor, top = n(v["floor"]), n(v["top"])
        under = n(v.get("under", floor - SLAB))
        left = outline.difference(self.region(f"rooms {name}"))
        edge = S.ring(outline, OUTSIDE_DEEP)
        outside = S.prism(left.intersection(edge), floor - SLAB, n(v.get("outside_top", top)))
        if under < floor - SLAB - 1e-6:
            outside += S.prism(S.ring(outline, self.wall), under, floor - SLAB)
            inner = S.grow(outline, -self.wall).difference(self.holes(name, "structure"))
            self.add(f"structure_{name}-floor", f"level_{name}", S.prism(inner, under, floor - SLAB), "structure")
        inside = S.prism(left.difference(edge), floor - SLAB, n(v.get("inside_top", top)))
        for part, solid, material in (("exterior", outside, "outside"), ("interior", inside, "wall")):
            self.add(f"walls_{name}_{part}", f"level_{name}", self.roofed(solid, v.get("roofs")), material)
        if "foundation" in v:
            deep = S.prism(outline, n(v["foundation"]), floor - SLAB)
            for r in self.rooms.values():  # a room whose floor is higher stands on concrete
                if r["level"] == name and r.get("kind") != "crawl" and r.get("floor", True) and self.floor_of(r) > floor + 1e-6:
                    deep += S.prism(self.floor_region(r), floor - SLAB - .01, self.floor_of(r) - SLAB)
            self.add(f"foundation_{name}", f"level_{name}", deep, "concrete")

    def make_wing(self, w):
        rooms = self.region(f"rooms {w['level']}")
        self.add(f"walls_{w['level']}_{w['name']}", f"level_{w['level']}", S.prism(self.region(w["outline"]).difference(rooms), self.number(w["under"]), self.number(w["top"])), "outside")

    def roofed(self, solid, roofs):
        return S.below(solid, map(self.plane, roofs), self.roof_thick) if roofs else solid

    def holes(self, level, what):
        return unary_union([self.region(h["outline"]) for h in self.rows("hole") if h["level"] == level and what in h.get("in", ["structure", "floor", "ceiling"])])

    # ---- rooms
    def floor_of(self, r):
        return self.number(r.get("z", self.levels[r["level"]]["floor"]))

    def floor_region(self, r):
        return self.region(r.get("floor_outline", r["outline"]))

    def doorways(self):
        """the floor runs through each doorway: the first indoor room that the opening lists takes the strip"""
        strips = {}
        for level in self.levels:
            whole = unary_union([self.region(level_part) for level_part in [f"level {level}", *self.levels[level].get("also", []), *(w["outline"] for w in self.rows("wing") if w["level"] == level)]])
            rooms = self.region(f"rooms {level}")
            for o in self.rows("opening"):
                owner = next((r for r in o["rooms"] if r in self.rooms and self.rooms[r]["level"] == level), None)
                if o["level"] == level and o["kind"] in ("door", "opening") and self.number(o["z"][0]) == 0 and owner:
                    p, q, *_, thick = self.opening(o)
                    strips.setdefault(owner, []).append(LineString([p, q]).buffer(thick / 2 + .06, cap_style="flat").intersection(whole).difference(rooms))
        return strips

    def ceiling(self, r, region):
        z = self.floor_of(r)
        if "slope" not in r:
            return S.prism(region, z + self.number(r["ceiling"]), z + self.number(r["ceiling"]) + SLAB)
        axis, knots = r["slope"]["axis"], sorted(self.points(r["slope"]["at"]))
        pieces, (at, high) = [region], zip(*knots)
        for k in at:
            cut = LineString([(-1e3, k), (1e3, k)] if axis == "y" else [(k, -1e3), (k, 1e3)])
            pieces = [q for p in pieces for q in (split(p, cut).geoms if p.intersects(cut) else [p])]
        height = lambda x, y: z + float(np.interp(y if axis == "y" else x, at, high))
        return S.union(S.prism(p, height, lambda x, y: height(x, y) + SLAB) for p in pieces)

    def make_room(self, r, strips):
        slug, order = r["slug"], list(self.levels)
        level, node, outline = r["level"], f"room_{slug}", self.region(r["outline"])
        self.add(node, f"level_{level}", slug=slug, kind=r.get("kind", "room"), level=level, conf=r["conf"])
        z = self.floor_of(r)
        if r.get("floor", True):
            floor = self.floor_region(r).difference(self.holes(level, "floor"))
            if slug in strips:
                others = self.region(f"rooms {level}").difference(outline.buffer(.001))
                floor = unary_union([floor, *(S.grow(q, .002) for q in strips[slug])]).difference(others).difference(self.holes(level, "floor"))
            floor = unary_union([floor, *(S.grow(self.region(q), .0001) for q in r.get("floor_also", []))])
            self.add(f"floor_{slug}", node, S.prism(floor, z - self.number(r.get("thick", SLAB)), z + self.number(r.get("raised", 0))), r.get("material", "wood"))
        if r.get("ceiling", 0) and r.get("ceiling_drawn", True):
            region = self.region(r.get("ceiling_outline", r["outline"]))
            if order.index(level) + 1 < len(order):
                region = region.difference(self.holes(order[order.index(level) + 1], "ceiling"))
            self.add(f"ceil_{slug}", node, self.ceiling(r, region), r.get("ceiling_material", "ceiling"))

    def make_outdoor(self, o):
        self.add(f"room_{o['slug']}", "site", slug=o["slug"], kind="outdoor", level=o["level"], conf=o["conf"])
        z = self.number(o["z"])
        solid = self._solid(dict(sheet=o["sheet"])) if "sheet" in o else S.prism(self.region(o["outline"]), z - self.number(o.get("thick", .15)), z)
        if o.get("trim"):
            solid ^= S.prism(self.region(o["outline"]), -1e3, 1e3)
        self.add(f"floor_{o['slug']}", f"room_{o['slug']}", solid, o.get("material", "paving"))
        if "edge" in o:
            outside.edge(self, o)

    # ---- doors and windows
    def leaf_out(self, o, p, q):
        """how far to the left of its line a closed leaf is: as told, or flush with the wall of the room it opens to, or 0"""
        if "leaf_out" in o or "opens" not in o:
            return self.number(o.get("leaf_out", 0))
        where = f"[[opening]] {o['slug']}: opens"
        if o["kind"] != "door" or o["opens"] not in o["rooms"]:
            raise Mistake(f"{where} is for a door, and one of its rooms")
        room = self.rooms.get(o["opens"]) or next((r for r in self.rows("outdoor") if r["slug"] == o["opens"]), None)
        if not room:
            raise Mistake(f"{where}: no place is called {o['opens']}")
        middle, left = (p + q) / 2, np.array([-(q - p)[1], (q - p)[0]]) / np.linalg.norm(q - p)
        region, reach = self.region(room["outline"]), self.number(o.get("thick", .6))
        walls = [(LineString([middle, middle + left * side * reach]).intersection(region).distance(Point(middle)), side)
                 for side in (1, -1) if LineString([middle, middle + left * side * reach]).intersection(region).length > .01]
        if not walls:
            raise Mistake(f"{where}: {o['opens']} does not begin within {reach:g} of its line")
        far, side = min(walls)
        return side * (far - LEAF / 2 - .02)  # a hair behind the wall's face, so that the two do not flicker

    def make_opening(self, o):
        if o["kind"] not in KINDS:
            raise Mistake(f"[[opening]] {o['slug']}: kind is one of {', '.join(KINDS)}")
        p, q, z0, z1, _ = self.opening(o)
        slug, node, lap = o["slug"], KINDS[o["kind"]] + o["slug"], .02  # it goes into the wall around it by this much
        self.add(node, f"level_{o['level']}", slug=slug, kind=o["kind"], level=o["level"], rooms=o["rooms"], conf=o["conf"])
        long = float(np.linalg.norm(q - p))
        u = (q - p) / long
        if o["kind"] == "window":
            edge = .14
            frame = S.bar(p - u * lap, q + u * lap, .2, z0 - lap, self.top(o, lap)) - S.bar(p + u * edge, q - u * edge, 1.2, z0 + edge, self.top(o, -edge))
            panes = o.get("panes", 1 if long < 4 else 2 if long < 7 else 4)
            for k in range(1, panes):
                c = p + (q - p) * k / panes
                frame += S.bar(c - u * .1, c + u * .1, .2, z0, self.top(o))
            self.add(f"frame_{slug}", node, frame, o.get("frame", "white"))
            self.add(f"glass_{slug}", node, S.bar(p + u * edge, q - u * edge, .05, z0 + edge, self.top(o, -edge)), "glass")
        elif o["kind"] != "opening":
            owner = self.rooms.get(o["rooms"][0], {})
            p, q = (c + np.array([-u[1], u[0]]) * self.leaf_out(o, p, q) for c in (p, q))
            up = self.number(owner.get("raised", 0))  # over the floor whose strip it stands in
            self.add(f"leaf_{slug}", node, S.bar(p - u * lap, q + u * lap, LEAF if o["kind"] == "door" else .2, z0 + up, z1 + lap), o.get("material", "door" if o["kind"] == "door" else "white"))

    # ---- stairs: each tread is what of its flight lies between its own front edge and the next one's; without an outline, it is the four corners of the two
    def make_stair(self, s):
        z0, z1 = self.number(s.get("from", self.levels[s["level"]]["floor"])), self.number(s["to"])
        rise, k, steps = (z1 - z0) / whole(s["risers"], "risers"), 0, []
        known = self.steps[s["slug"]] = {"from": z0, "edges": [], "treads": []}
        outlines, free = [], []
        for f in s["flight"]:
            edges = self.edges(f["edges"])
            known["edges"] += edges
            if "outline" in f:
                outline = self.region(f["outline"])
                treads = [outline.intersection(S.beyond(*e)) for e in edges]
                treads = [a.difference(S.beyond(*e)) for a, e in zip(treads, edges[1:])] + treads[-1:]
                outlines += [outline] * len(edges)
                free += [(self.points(f["free"]), self.number(f["over"]) if "over" in f else None) if "free" in f else None] * len(edges)
            else:
                treads = [S.grow(Polygon([*a, *b[::-1]]), .004) for a, b in zip(edges, edges[1:])]
            for tread in treads:
                k += 1
                low = z0 + rise * k - self.number(s["deep"]) if "deep" in s else max(z0, z0 + rise * (k - 2))  # two risers deep, so that the steps are one solid
                steps.append(S.prism(tread, low, z0 + rise * k))
                known["treads"].append((tread, z0 + rise * k))
        if k != s["risers"] - 1:
            raise Mistake(f"[[stair]] {s['slug']}: {s['risers']} risers have {s['risers'] - 1} treads, but its flights have {k}")
        node = s.get("node", s["slug"].replace("stairs-", "stairs_", 1))
        built = "tread" in s  # with all its parts; if not, it is one solid
        self.add(node, s.get("parent", f"level_{s['level']}"), None if built else S.union(steps), s.get("material", "stair"), risers=s["risers"], rise_in=round(rise * 12, 2), conf=s["conf"], slug=s["slug"])
        if built:
            if len(outlines) != k:
                raise Mistake(f"[[stair]] {s['slug']}: with tread, each flight needs an outline")
            try:
                stairs.build(self, s, stairs.Climb(known["edges"], outlines, z0, rise, free), node)
            except ValueError as e:
                raise Mistake(f"[[stair]] {s['slug']}: {e}")
        if "boards" in s:
            if len(outlines) != k and not all(isinstance(line, dict) for line in s["boards"]["lines"]):
                raise Mistake(f"[[stair]] {s['slug']}: with boards, each flight needs an outline, or each line its points")
            try:
                stairs.build_boards(self, s, stairs.Climb(known["edges"], outlines, z0, rise, free), node)
            except (KeyError, ValueError) as e:
                raise Mistake(f"[[stair]] {s['slug']}: boards: {type(e).__name__} {e}")

    def edges(self, rows):
        out = []
        for e in rows:
            first, step, count = (e["first"], e["step"], e["count"]) if isinstance(e, dict) else (e, [0, 0], 1)
            within("copies", whole(count, "count of its edges"), f"edges {e}")
            p, q = self.points(first)
            dx, dy = map(self.number, step)
            out += [((p[0] + dx * k, p[1] + dy * k), (q[0] + dx * k, q[1] + dy * k)) for k in range(count)]
        return out

    # ---- roofs, and the walls between a flat ceiling and the roof over it
    def make_roof(self, r):
        slug = r["slug"]
        a, bx, by = self.plane(slug)
        top = lambda x, y: a + bx * x + by * y
        solid = self.solid(r["solid"]) if "solid" in r else S.prism(self.region(r["outline"]), lambda x, y: top(x, y) - self.roof_thick, top)
        self.add(slug, "roof", solid, "roof", conf=r["conf"], slope=round(abs(bx + by) * 12, 1))

    def under_roofs(self):
        """what is under the roofs of each level and attic, by name"""
        space = {f"level {n}": self.roofed(S.prism(self.region(v["outline"]), self.number(v.get("under", v["floor"])), HIGH), v["roofs"]) for n, v in self.levels.items() if v.get("roofs")}
        return space | {a["name"]: self.roofed(S.prism(self.region(a["outline"]), self.number(a["base"]), HIGH), a["roofs"]) for a in self.rows("attic")}

    def make_attic(self, a, space):
        """gives its walls, but for the gables, which are parts of their own"""
        outline = self.region(a["outline"])
        strips = unary_union([self.region(w) for w in a["walls"]]).intersection(outline) if "walls" in a else S.ring(outline, self.wall)
        solid = self.roofed(S.prism(strips, self.number(a["base"]), HIGH), a["roofs"])
        solid -= S.union(v for k, v in space.items() if k != a["name"])
        solid -= self.solid([dict(openings=n) for n in self.levels]) + self.solid(a.get("less", []), "less")
        for g in a.get("gables", []):
            piece = self._solid(dict(box=[*g["x"], *g.get("y", [-1e3, 1e3]), -1e3, 1e3]))
            self.add(g["name"], "roof", solid ^ piece, "outside", conf=a.get("conf", "assumed"))
            solid -= piece
        return solid

    # ---- whatever else the description says, then the openings through every wall
    def make_add(self, a):
        for n in a["to"]:
            self.change(n, self.solid(a["solid"]), lambda was, m: was + m)

    def cut_openings(self):
        for level in self.levels:
            cut = self.solid([dict(openings=level)])
            for n in [n for n in self.nodes if n.startswith(f"walls_{level}_")]:
                self.change(n, cut, lambda was, m: was - m)

    def make_part(self, p):
        solid = self.solid(p["solid"]) - self.solid(p.get("less", []), "less") if "solid" in p else None
        more = (dict(conf=p["conf"]) if "conf" in p else {}) | p.get("extras", {})
        self.add(p["name"], p.get("parent", "site"), solid, p.get("material", "wall"), **more)

    def corner_post(self, o):
        """two windows that meet at a corner: what they leave of the walls between them, from sill to head, is wood"""
        if "corner" not in o:
            return
        other = next((w for w in self.rows("opening") if w["slug"] == o["corner"] and w["level"] == o["level"]), None)
        if other is None:
            raise Mistake(f"[[opening]] {o['slug']}: corner is the slug of the window round the corner, on the same level")
        (a, b, low, high, thick), (c, d, low2, high2, thick2) = self.opening(o), self.opening(other)
        a, b = sorted((a, b), key=lambda p: min(np.linalg.norm(p - c), np.linalg.norm(p - d)))  # a and c are the ends at the corner
        c, d = sorted((c, d), key=lambda p: np.linalg.norm(p - a))
        if np.linalg.norm(a - c) > 2 or abs(np.cross(*np.c_[[b - a, d - c], [0, 0]])[2]) < .1:
            raise Mistake(f"[[opening]] {o['slug']} and {o['corner']} do not meet at a corner")
        s, _ = np.linalg.solve(np.c_[b - a, c - d], c - a)
        near = S.prism(LineString([a, a + s * (b - a), c]).buffer(max(thick, thick2), cap_style="square", join_style="mitre"), max(low, low2) + .01, min(high, high2) - .01)  # a hair less than the cuts, so that no film is left in their planes
        post = S.EMPTY
        for n in [n for n in self.nodes if n.startswith(f"walls_{o['level']}_")]:
            post += self.nodes[n]["solid"] ^ near
            self.change(n, near, lambda was, m: was - m)
        self.add(f"feature_{o['slug']}-post", f"level_{o['level']}", post, "white", conf=o["conf"])

    def make_cut(self, c):
        for n in c["from"]:
            self.change(n, self.solid(c["solid"]), lambda was, m: was - m)

    def build(self):
        # What everything else refers to first, so that a slip in it is told where it is.
        for table in ("level", "wing", "room", "outdoor", "roof", "attic", "hole"):
            self.each(table, lambda v: self.region(v["outline"]))
        self.each("roof", lambda r: self.plane(r["slug"]))
        self.each("opening", self.opening)
        self.each("level", self.make_level)
        self.each("wing", self.make_wing)
        self.each("stair", self.make_stair)
        strips = self.doorways()
        self.each("room", lambda r: self.make_room(r, strips))
        self.each("outdoor", self.make_outdoor)
        self.each("deck", lambda d: outside.deck(self, d))
        self.each("ground", lambda g: outside.ground(self, g))
        self.each("fence", lambda f: fence.build(self, f))
        self.each("opening", self.make_opening)
        self.each("roof", self.make_roof)
        space, fill = self.under_roofs(), []
        self.each("attic", lambda a: fill.append(self.make_attic(a, space)))
        if fill:
            self.add("walls_eave-fill", "roof", S.union(fill), "outside", conf=self.rows("attic")[0].get("conf", "assumed"))
        self.each("add", self.make_add)
        self.cut_openings()
        self.each("opening", self.corner_post)
        self.each("part", self.make_part)
        self.each("fireplace", lambda f: fireplace.build(self, f))  # after the parts: a firebox may go into one, and a mantel belongs to its fireplace
        self.each("cut", self.make_cut)
        for name, v in self.nodes.items():
            if v["parent"] and v["parent"] not in self.nodes:
                raise Mistake(f"{name}: there is no {v['parent']} to put it in")

    # ---- files
    def write_glb(self, path):
        w = glb.Writer()
        root = w.node(f"house_{self.house['slug']}", extras=dict(units="metres, y-up; house frame feet z-up: X=x, Y=z, Z=-y, times 0.3048"))
        ids, faces = {"": root}, 0
        todo = dict(self.nodes)
        while todo:  # a parent first, whatever the order they were made in
            for name in [n for n, v in todo.items() if v["parent"] in ids]:
                v, mesh = todo.pop(name), None
                if v["solid"] is not None:
                    points, tris = S.to_mesh(v["solid"])
                    mesh = w.mesh(name, points, tris, w.material(v["material"], self.colors[v["material"]], .35 if v["material"] == "glass" else 1.))
                    faces = within("triangles", faces + len(tris), f"up to {name}")
                ids[name] = w.node(name, ids[v["parent"]], mesh, v["extras"])
        w.save(path, root, dict(origin=self.house["origin"]))
        return len(w.nodes), faces

    def document(self):
        """house.json: what a program needs to know of the house without reading the meshes"""
        n, r3 = self.number, lambda v: round(float(v), 3)
        corners = lambda region: [[r3(x), r3(y)] for x, y in region.exterior.coords[:-1]]

        def size(region):
            x0, y0, x1, y1 = region.bounds
            return dict(size_bbox_ft=[round(x1 - x0, 2), round(y1 - y0, 2)], area_sqft=round(region.area, 1))

        places, nodes = [], {}
        for r in self.rooms.values():
            g = self.region(r["outline"])
            ceiling = dict(height_ft=r3(n(r["ceiling"])), confidence=r.get("ceiling_conf", "assumed")) if r.get("ceiling") else None
            if "slope" in r:
                ceiling |= {"sloped": True, f"profile_{r['slope']['axis']}_height": [list(p) for p in self.points(r["slope"]["at"])],
                            "note": "ceiling height above this floor, linear between the listed points (valid inside the room)"}
            places.append(dict(slug=r["slug"], name=r["name"], level=r["level"], kind=r.get("kind", "room"), polygon_ft=corners(g), floor_z_ft=r3(self.floor_of(r) + n(r.get("raised", 0))), ceiling=ceiling, **size(g),
                               confidence=r["conf"], basis=r.get("why", ""), glb_node=f"room_{r['slug']}", **r.get("json", {})))
        for o in self.rows("outdoor"):
            g = self.region(o["outline"])
            places.append(dict(slug=o["slug"], name=o["name"], level=o["level"], kind="outdoor", polygon_ft=corners(g), floor_z_ft=n(o["z"]), ceiling=None, **size(g), confidence=o["conf"], basis=o.get("why", ""), glb_node=f"room_{o['slug']}", **o.get("json", {})))
        openings = []
        for o in self.rows("opening"):
            p, q, z0, z1, _ = self.opening(o)
            base = n(o.get("base", self.levels[o["level"]]["floor"]))
            openings.append(dict(slug=o["slug"], kind=o["kind"], level=o["level"], p0_ft=list(map(r3, p)), p1_ft=list(map(r3, q)), width_ft=round(float(np.linalg.norm(q - p)), 2), sill_ft=r3(z0 - base), head_ft=r3(z1 - base), z_base_ft=base,
                                 **({} if len(set(heads := self.heads(o))) == 1 else dict(heads_ft=list(map(r3, heads)))), connects=o["rooms"], confidence=o["conf"], height_confidence=o.get("height_conf", "assumed"), basis=o.get("why", ""), glb_node=KINDS[o["kind"]] + o["slug"]))
        nodes = {p["glb_node"]: p["slug"] for p in [*places, *openings]}
        stairs = [dict(slug=s["slug"], glb_node=s.get("node", s["slug"].replace("stairs-", "stairs_", 1)), risers=s["risers"], rise_in=round((n(s["to"]) - n(s.get("from", self.levels[s["level"]]["floor"]))) / s["risers"] * 12, 2), confidence=s["conf"], basis=s.get("why", "")) for s in self.rows("stair")]
        roofs = []
        for slug, r in self.roofs.items():
            a, bx, by = self.plane(slug)
            roofs.append(dict(slug=slug, glb_node=slug, polygon_ft=corners(self.region(r["outline"])), top_surface=f"z = {a:.3f} {bx + by:+.4f}*{r.get('axis', 'y')}", pitch_in_12=round(abs(bx + by) * 12, 1), confidence=r["conf"]) | (dict(note=r["note"]) if "note" in r else {}))
        h = self.house
        doc = dict(schema=1, property=h["name"], units="feet",
                   frame=dict(handedness="right-handed", origin=h["origin"], x=h.get("x", ""), y=h.get("y", ""), z="up", true_north=h.get("north", "not known"), gltf="y-up metres: X = x*0.3048, Y = z*0.3048, Z = -y*0.3048"),
                   levels=[dict(level=k, floor_z_ft=n(v["floor"]), confidence=v.get("conf", "assumed"), basis=v.get("why", "")) for k, v in self.levels.items()],
                   sources=h.get("sources", ""), places=places, openings=openings, stairs=stairs, roofs=roofs, glb_nodes=nodes)
        if "more" in h:
            for k, v in json.loads(self.text(self.beside(h["more"], ".json").name)).items():
                if k not in doc:
                    doc[k] = v
                elif isinstance(doc[k], list) and isinstance(v, list):
                    doc[k] = doc[k] + v
                else:
                    raise Mistake(f"{h['more']}: {k} is what the build says itself; only a list can get more")
        if lost := [k for k in doc["glb_nodes"] if k not in self.nodes]:
            raise Mistake(f"house.json names nodes that are not in the model: {', '.join(lost)}")
        return doc

    def doubts(self):
        """what is odd, as lines to read"""
        yield from self.odd
        yield from fence.on_the_ground(self)
        for level, v in self.levels.items():
            whole = unary_union([self.region(v["outline"]), *map(self.region, v.get("also", [])), *(self.region(w["outline"]) for w in self.rows("wing") if w["level"] == level)])
            own = [(s, self.region(r["outline"])) for s, r in self.rooms.items() if r["level"] == level and r.get("kind") != "crawl"]
            for i, (a, p) in enumerate(own):
                if (out := p.difference(whole).area) > .01:
                    yield f"{a} reaches {out:.2f} sq ft out of the outline of its level"
                for b, q in own[:i]:
                    if (both := p.intersection(q).area) > .01:
                        yield f"{a} and {b} overlap by {both:.2f} sq ft"


def make(folder, out):
    """builds a folder into another, says what is odd, and gives the house"""
    h = House(folder)
    h.build()
    doc = h.document()
    out.mkdir(parents=True, exist_ok=True)
    nodes, faces = h.write_glb(out / "house.glb")
    (out / "house.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False))
    for line in h.doubts():
        print("look at this:", line)
    print(out / "house.glb", nodes, "nodes", faces, "triangles", (out / "house.glb").stat().st_size, "bytes;", len(doc["places"]), "places", len(doc["openings"]), "openings")
    return h


def edits_of(path):
    try:
        edits = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        sys.exit(f"{path} cannot be read as JSON: {e}")
    if not isinstance(edits, list) or not edits:
        sys.exit(f'{path}: write a list of edits, [{{"file": "house.toml", "old": "...", "new": "..."}}]')
    for n, e in enumerate(edits, 1):
        if not isinstance(e, dict) or set(e) != {"file", "old", "new"} or not all(isinstance(v, str) for v in e.values()) or not e["old"]:
            sys.exit(f"{path}, edit {n}: give file, old and new, each a text, and old not empty. Nothing was changed")
    return edits


def outranked(was, now):
    """faces that got a new number in house.toml, and stay where fitted.json has them"""
    old, new = ({n: h.doc["faces"][level][axis][n] for n, (level, axis) in h.faces.items()} for h in (was, now))
    return [n for n, v in new.items() if v != old.get(n, v) and now.raw[n] != v and now.raw[n] == was.raw[n]]


def attempt(folder, edits, out):
    """builds a copy of folder with the edits, checks it and compares it; gives whether it is sound"""
    import check  # here, as they need more than a build does
    import compare
    import source
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        sys.exit(f"{out} is not empty; name a new folder")
    with tempfile.TemporaryDirectory() as tmp:
        copy, before = pathlib.Path(tmp).resolve() / "house", pathlib.Path(tmp).resolve() / "before"
        copy.mkdir()
        for p in folder.iterdir():  # all that a build or a fit reads stands in the folder itself
            if p.is_file() and p.suffix in source.KINDS and p.name != "house.json":
                shutil.copyfile(p, copy / p.name)
        for n, e in enumerate(edits, 1):
            source.edit(copy, n, e["file"], e["old"], e["new"])
        print(f"---- build, with {len(edits)} edits")
        try:
            now = make(copy, out)
        except Exception as e:  # what no Mistake has words for
            sys.exit(f"the house cannot be built with these edits: {type(e).__name__}: {' '.join(str(e).split())}. Look at what they put in")
        for p in copy.iterdir():
            shutil.copyfile(p, out / p.name)
        print("---- check")
        bad = check.report(out / "house.glb", out / "house.json")
        print(f"---- compare, with what {folder} gives now")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                was = make(folder, before)
        except (Exception, SystemExit) as e:
            print(f"not compared: {folder} itself cannot be built: {type(e).__name__}: {' '.join(str(e).split())}")
            return not bad
        compare.report(before / "house.glb", out / "house.glb")
        if stay := outranked(was, now):
            print(f"look at this: {', '.join(stay)} got a new number in house.toml, but did not move: fitted.json, from the last fit, has the last word. Edit it there too, or fit again")
    return not bad


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("folder", type=pathlib.Path)
    a.add_argument("--out", type=pathlib.Path)
    a.add_argument("--edits", type=pathlib.Path)
    a = a.parse_args()
    if not (a.folder / "house.toml").is_file():
        sys.exit(f"there is no {a.folder / 'house.toml'}: name the folder that holds it")
    if not a.edits:
        make(a.folder, a.out or a.folder)
    elif not a.out:
        sys.exit("--edits needs --out: a new folder for the changed house")
    else:
        sys.exit(not attempt(a.folder, edits_of(a.edits), a.out))


if __name__ == "__main__":
    main()
