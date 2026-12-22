"""Reads house.toml, the description of a house. references/building.md says what may be in it."""
import ast
import json
import operator
import pathlib
import re
import tomllib
import traceback

import numpy as np
from shapely.geometry import Polygon
from shapely.ops import unary_union

import solids as S
from limits import Mistake, level_name, within

PLACE = {"slug", "name", "level", "outline", "conf", "why", "material", "json"}
KEYS = {  # what each table may hold; the second set is what it must
    "house": ({"name", "slug", "origin", "x", "y", "north", "sources", "outside_wall", "roof_thick", "more"}, {"name", "slug", "origin"}),
    "level": ({"name", "floor", "under", "top", "inside_top", "outside_top", "roofs", "outline", "also", "foundation", "conf", "why"}, {"name", "floor", "top", "outline"}),
    "wing": ({"name", "level", "outline", "under", "top"}, {"name", "level", "outline", "under", "top"}),
    "room": (PLACE | {"kind", "z", "raised", "thick", "floor", "ceiling", "ceiling_conf", "ceiling_material", "ceiling_outline", "ceiling_drawn", "slope", "floor_outline", "floor_also"}, {"slug", "name", "level", "outline", "conf"}),
    "outdoor": (PLACE | {"z", "thick", "sheet", "trim", "edge"}, {"slug", "name", "level", "outline", "z", "conf"}),
    "deck": ({"of", "name", "wide", "joists", "boards", "beam", "posts", "rail", "material", "conf", "why"}, {"of", "joists", "conf"}),
    "ground": ({"name", "at", "bottom", "follow", "beside", "less", "outline", "pieces", "material", "conf", "why"}, {"name", "at", "bottom", "conf"}),
    "fence": ({"name", "from", "bays", "side", "posts", "boards", "rail", "cap", "stringers", "material", "gate_material", "conf", "why"}, {"name", "from", "bays", "conf"}),
    "opening": ({"slug", "kind", "level", "line", "z", "thick", "rooms", "conf", "height_conf", "why", "base", "panes", "material", "frame", "leaf_out", "opens", "corner"}, {"slug", "kind", "level", "line", "z", "rooms", "conf"}),
    "hole": ({"level", "outline", "in", "why"}, {"level", "outline"}),
    "stair": ({"slug", "node", "level", "from", "to", "risers", "flight", "deep", "tread", "under", "boards", "parent", "material", "conf", "why"}, {"slug", "level", "to", "risers", "flight", "conf"}),
    "roof": ({"slug", "outline", "axis", "slope", "solid", "conf", "note"}, {"slug", "outline", "slope", "conf"}),
    "attic": ({"name", "outline", "base", "roofs", "walls", "less", "gables", "conf"}, {"name", "outline", "base", "roofs"}),
    "fireplace": ({"slug", "level", "face", "outline", "deep", "top", "firebox", "high", "lintel", "cap", "over", "cut", "side", "firebox_node", "material", "conf", "why"}, {"slug", "level", "face", "top", "firebox", "high", "conf"}),
    "part": ({"name", "parent", "material", "solid", "less", "conf", "extras", "why"}, {"name"}),
    "add": ({"to", "solid", "why"}, {"to", "solid"}),
    "cut": ({"from", "solid", "why"}, {"from", "solid"}),
}
KINDS = {"window": "win_", "door": "door_", "garage-door": "door_", "opening": "open_"}
CONF = {"datum", "laser", "scan", "printed", "derived", "photo", "plan", "assumed"}
MATH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
CALLS = {"mid": lambda a, b: (a + b) / 2, "min": min, "max": max}


NAMES = {("cut", "from"), ("add", "to"), ("level", "roofs"), ("attic", "roofs"), ("opening", "rooms"), ("hole", "in")}  # what is a list of names


def whole(v, what):
    """a count, which has no decimals"""
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise Mistake(f"{what} is a whole number from 1, not {v!r}")
    return v




class Description:
    def __init__(self, folder, fitted=True):
        """fitted: with what the fit moved"""
        self.folder = pathlib.Path(folder)
        self.asked = self.deep = 0
        try:
            self.said = self.text("house.toml")
            self.doc = tomllib.loads(self.said)
        except (tomllib.TOMLDecodeError, UnicodeDecodeError, RecursionError) as e:
            raise Mistake(f"house.toml: {e}")
        if "plugin" in self.doc.get("house", {}):
            raise Mistake(f"house.toml names a plug-in, {self.doc['house']['plugin']!r}. A description is only data: build.py runs no code from it. The skill that made it, {self.built_with()}, "
                          "builds this folder as it is; read its code first if it is not yours. To build it here, say in the tables what the plug-in does, and take the line out")
        known = set(KEYS) | {"faces", "numbers", "outlines", "materials"}
        if odd := set(self.doc) - known:
            raise Mistake(f"house.toml: no such table: {', '.join(sorted(odd))}; there are {', '.join(sorted(known))}")
        for table, (may, must) in KEYS.items():
            rows = [self.doc.get(table, {})] if table == "house" else self.doc.get(table, [])
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise Mistake(f"house.toml: {table} is written [{table}]" if table == "house" else f"house.toml: each {table} begins with [[{table}]], in two brackets")
            for n, row in enumerate(rows):
                if odd := set(row) - may:
                    raise Mistake(f"{self.where(table, n)}: does not take {', '.join(sorted(odd))}")
                if lack := must - set(row):
                    raise Mistake(f"{self.where(table, n)}: lacks {', '.join(sorted(lack))}")
                for key in may:
                    if (table, key) in NAMES and key in row and not (isinstance(row[key], list) and all(isinstance(v, str) for v in row[key])):
                        raise Mistake(f"{self.where(table, n)}: {key} is a list of names, such as {[row[key]] if isinstance(row[key], str) else ['walls_main_interior']}, not {row[key]!r}")
                if "conf" in row and row["conf"] not in CONF:
                    raise Mistake(f"{self.where(table, n)}: conf is one of {', '.join(sorted(CONF))}, not {row['conf']}")
        within("rows in all tables", sum(len(v) for v in self.doc.values() if isinstance(v, list)), "house.toml")
        self.each("opening", lambda o: within("copies", whole(o.get("panes", 1), "panes"), f"the panes of {o['slug']}"))
        self.house = self.doc["house"]
        self.faces, self.raw = {}, dict(self.doc.get("numbers", {}))
        for level, axes in self.doc.get("faces", {}).items():
            for axis, faces in axes.items():
                for name, value in faces.items():
                    if name in self.raw:
                        raise Mistake(f"[faces.{level}.{axis}] {name}: the name is taken; each is used once in the whole house")
                    self.raw[name], self.faces[name] = value, (level, axis)
        moved = self.folder / "fitted.json"
        if fitted and moved.exists():
            values = json.loads(self.text("fitted.json"))["faces"]
            if odd := set(values) - set(self.faces):
                raise Mistake(f"fitted.json has faces that house.toml does not: {', '.join(sorted(odd))}")
            self.raw.update(values)
        self.values, self.open = {}, []
        self.levels = {level_name(v["name"]): v for v in self.rows("level")}
        self.rooms = {r["slug"]: r for r in self.rows("room")}
        self.roofs = {r["slug"]: r for r in self.rows("roof")}

    def text(self, name):
        within("bytes in one file", (self.folder / name).stat().st_size, name)
        return (self.folder / name).read_text()

    def built_with(self):
        """the commit that the folder's MADE.json names (source.py), if it does"""
        try:
            said = re.match(r"[0-9a-f]{40}\b", json.loads(self.text("MADE.json"))["made_with"]["commit"])
        except (OSError, ValueError, KeyError, TypeError):
            said = None
        return f"commit {said.group()}" if said else "which its MADE.json does not name"

    def beside(self, name, kind):
        """a file that the description names; it has to be in the folder itself"""
        p = self.folder / name
        if not name.endswith(kind) or pathlib.PurePath(name).name != name or p.resolve().parent != self.folder.resolve() or not p.is_file():
            raise Mistake(f"{name!r}: name a {kind} file that is in the folder itself")
        return p

    def rows(self, table):
        return self.doc.get(table, [])

    def where(self, table, n):
        """the place of a row in house.toml, to say what is wrong there"""
        row = self.rows(table)[n] if table != "house" else {}
        at = [m.start() for m in re.finditer(rf"^[ \t]*\[\[?[ \t]*{table}[ \t]*\]", self.said, re.M)]
        line = f" line {self.said.count(chr(10), 0, at[n]) + 1}" if n < len(at) else ""
        return " ".join([f"house.toml{line}, {'[house]' if table == 'house' else f'[[{table}]]'}", *[str(row[k]) for k in ("slug", "name") if k in row][:1]])

    def each(self, table, do):
        """does something with every row of a table. What goes wrong with one is told with its place in the file."""
        for n, row in enumerate(self.rows(table)):
            try:
                do(row)
            except Mistake as e:
                raise e if str(e).startswith("house.toml") else Mistake(f"{self.where(table, n)}: {str(e).removeprefix(f'[[{table}]] ' + str(row.get('slug') or row.get('name')) + ': ')}")
            except (TypeError, KeyError, ValueError, IndexError, AttributeError, ArithmeticError) as e:
                at = [f for f in traceback.extract_tb(e.__traceback__) if pathlib.Path(f.filename).parent == pathlib.Path(__file__).parent][-1]
                what = f"{e.args[0]!r} is missing" if isinstance(e, KeyError) and e.args else " ".join(str(e).split())[:300]
                raise Mistake(f"{self.where(table, n)}: {what} ({type(e).__name__}, {pathlib.Path(at.filename).name} line {at.lineno})") from e

    def outdoor(self, slug):
        for o in self.rows("outdoor"):
            if o["slug"] == slug:
                return o
        raise Mistake(f"no [[outdoor]] is called {slug}")

    # numbers: 4.2, "W", "W + .42", "mid(W, E)"
    def number(self, v):
        if not isinstance(v, (int, float)):
            v = str(v).strip()
            within("letters in one number", len(v), f"the number {v[:40]!r}")
            try:
                v, said = self._value(ast.parse(v, mode="eval").body), v
            except (SyntaxError, RecursionError):
                raise Mistake(f"cannot read the number {v!r}")
            except ZeroDivisionError:
                raise Mistake(f"{v!r} divides by nothing")
        else:
            said = v
        within("feet", abs(v), f"the number {said!r}")
        return float(v)

    def _value(self, e):
        if isinstance(e, ast.Constant) and isinstance(e.value, (int, float)):
            return e.value
        if isinstance(e, ast.Name):
            return self._named(e.id)
        if isinstance(e, ast.BinOp) and type(e.op) in MATH:
            return MATH[type(e.op)](self._value(e.left), self._value(e.right))
        if isinstance(e, ast.UnaryOp) and isinstance(e.op, ast.USub):
            return -self._value(e.operand)
        if isinstance(e, ast.Call) and getattr(e.func, "id", "") in CALLS:
            return CALLS[e.func.id](*map(self._value, e.args))
        raise Mistake(f"cannot work out {ast.unparse(e)!r}")

    def _named(self, name):
        if name not in self.values:
            if name not in self.raw:
                raise Mistake(f"no face or number is called {name!r}")
            if name in self.open:
                raise Mistake(f"{name} is made from itself")
            self.open.append(name)
            self.values[name] = self.number(self.raw[name])
            self.open.pop()
        return self.values[name]

    def points(self, rows):
        within("points in one outline", len(rows), "a list of points")
        return [tuple(map(self.number, p)) for p in rows]

    # regions: points, "room kitchen", "rooms main", "level main", a name of [outlines], or {of, grow, also, minus, only}
    def region(self, spec):
        self.deep += 1
        self.asked = self.asked + 1 if self.deep > 1 else 1
        try:
            within("outlines inside each other", self.deep, f"the outline {str(spec)[:80]}")
            within("outlines in one outline", self.asked, f"the outline {str(spec)[:80]}")
            return self._region(spec)
        finally:
            self.deep -= 1

    def _region(self, spec):
        if isinstance(spec, list):
            p = Polygon(self.points(spec))
            if not p.is_valid:
                raise Mistake(f"this outline crosses itself: {spec}")
            return p
        if isinstance(spec, dict):
            if odd := set(spec) - {"of", "grow", "also", "minus", "only"}:
                raise Mistake(f"a region does not take {', '.join(sorted(odd))}")
            if "of" not in spec:
                raise Mistake(f"this outline lacks of: {spec}")
            if odd := [k for k in ("also", "minus", "only") if not isinstance(spec.get(k, []), list)]:
                raise Mistake(f"{odd[0]} of an outline is a list of outlines, not {spec[odd[0]]!r}")
            g = self.region(spec["of"])
            g = unary_union([g, *map(self.region, spec.get("also", []))])
            g = S.grow(g, self.number(spec["grow"])) if "grow" in spec else g
            for o in spec.get("only", []):
                g = g.intersection(self.region(o))
            return g.difference(unary_union([*map(self.region, spec.get("minus", []))]))
        if not isinstance(spec, str):
            raise Mistake(f"an outline is a list of points, the name of one, or {{of = ...}}, not {spec!r}")
        kind, _, name = spec.partition(" ")
        if kind == "room" and name in self.rooms:
            return self.region(self.rooms[name]["outline"])
        if kind == "rooms" and name in self.levels:
            return unary_union([self.region(r["outline"]) for r in self.rooms.values() if r["level"] == name])
        if kind == "level" and name in self.levels:
            return self.region(self.levels[name]["outline"])
        if spec in self.doc.get("outlines", {}):
            return self.region(self.doc["outlines"][spec])
        raise Mistake(f"no region is called {spec!r}")

    # roofs: the top of each is a plane z = a + bx*x + by*y
    def plane(self, slug):
        if slug not in self.roofs:
            raise Mistake(f"no roof is called {slug}")
        r = self.roofs[slug]
        (p0, z0), (p1, z1) = self.points(r["slope"])
        b = (z1 - z0) / (p1 - p0)
        return (z0 - b * p0, b, 0.) if r.get("axis", "y") == "x" else (z0 - b * p0, 0., b)

    @property
    def roof_thick(self):
        return self.number(self.house.get("roof_thick", .2))

    def height(self, v):
        """a number, or a function of x and y: {roof = slug, up = feet}, or {line = [[x, y], [x, y]], z = [height at its start, at its end]}"""
        if not isinstance(v, dict):
            return self.number(v)
        if "line" in v:
            if set(v) != {"line", "z"}:
                raise Mistake(f"a height along a line is {{line = [[x, y], [x, y]], z = [at its start, at its end]}}, not {v}")
            return self.along(*self.points(v["line"]), *map(self.number, v["z"]))
        a, bx, by = self.plane(v["roof"])
        up = self.number(v.get("up", 0))
        return lambda x, y: a + bx * x + by * y + up

    def along(self, p, q, z0, z1):
        """a height that changes evenly from z0 at p to z1 at q, and goes on so past both"""
        p, d = np.array(p), np.subtract(q, p)
        if not d @ d > 1e-9:
            raise Mistake(f"the line from {tuple(p)} to {tuple(q)} has no length")
        return lambda x, y: z0 + (z1 - z0) * float((x - p[0]) * d[0] + (y - p[1]) * d[1]) / float(d @ d)

    # solids
    def solid(self, rows, field="solid"):
        """field: where the rows stand, to say it when one is wrong"""
        if not isinstance(rows, list):
            raise Mistake(f"{field} is a list of solids, such as [{{box = [0, 1, 0, 1, 0, 1]}}], not {str(rows)[:120]}")

        def one(n, spec):
            try:
                return self._solid(spec)
            except Mistake as e:
                raise Mistake(f"{field}{f' {n}' * (len(rows) > 1)}: {e}")
        return S.union(one(n, spec) for n, spec in enumerate(rows, 1))

    def _solid(self, spec):
        if not isinstance(spec, dict):
            raise Mistake(f"a solid is {{box = [0, 1, 0, 1, 0, 1]}} or another shape in braces, not {spec!r}")
        whole_spec, spec = str(spec), dict(spec)
        under, only, repeat = spec.pop("under", []), spec.pop("only", None), spec.pop("repeat", None)
        n = self.number
        try:
            if "box" in spec:
                m = S.block(*map(n, spec.pop("box")))
            elif "prism" in spec:
                region, (low, high) = self.region(spec.pop("prism")), map(self.height, spec["z"])
                if any(isinstance(z, dict) and "line" in z for z in spec.pop("z")):
                    at = lambda z, c: z(*c) if callable(z) else z
                    if under_it := [c for g in S.polygons(region) for c in g.exterior.coords if at(high, c) < at(low, c) + 1e-4]:
                        raise Mistake(f"its top comes down to its underside at {under_it[0][0]:.2f},{under_it[0][1]:.2f}: end it before, or take a lower underside")
                m = S.prism(region, low, high)
            elif "across" in spec:
                view = self.side_view(spec.pop("outline"))
                if holes := spec.pop("holes", []):
                    view = view.difference(unary_union([*map(self.side_view, holes)]))
                m = S.across(spec.pop("across"), view, *map(n, spec.pop("span")))
            elif "bar" in spec:
                m = S.bar(*self.points(spec.pop("bar")), n(spec.pop("wide")), *map(n, spec.pop("z")))
            elif "hull" in spec:
                m = S.hull(self.points(spec.pop("hull")))
            elif "sheet" in spec:
                within("heights in one sheet", len(spec["sheet"]["x"]) * len(spec["sheet"]["y"]), "a sheet")
                m = S.sheet(**{k: [list(map(n, r)) for r in v] if k == "z" else list(map(n, v)) if k in "xy" else n(v) for k, v in spec.pop("sheet").items()})
            elif "edging" in spec:
                m = S.edging(self.region(spec.pop("edging")), n(spec.pop("z")), n(spec.pop("high")), n(spec.pop("out")))
            elif "openings" in spec:
                m = S.union(self.cutter(o) for o in self.rows("opening") if o["level"] == spec["openings"])
                spec.pop("openings")
            elif "part" in spec:
                m = self.made(spec.pop("part"))
            else:
                raise Mistake(f"not a solid: {spec}; it is one of box, prism, across, bar, hull, sheet, edging, openings, part")
            if repeat:
                within("copies", whole(repeat["count"], "count of repeat"), f"repeat {repeat}")
                within("triangles", repeat["count"] * m.num_tri(), f"repeat {repeat}")
                m = S.union(m.translate([n(a) * k for a in repeat["step"]]) for k in range(repeat["count"]))
        except (KeyError, TypeError, ValueError) as e:
            raise Mistake(f"cannot make the solid {whole_spec[:200]}: {f'{e} is missing' if isinstance(e, KeyError) else f'{type(e).__name__} {e}'}")
        if spec:
            raise Mistake(f"a solid does not take {', '.join(spec)}")
        m = S.below(m, map(self.plane, under), self.roof_thick) if under else m
        return m if only is None else m ^ self.solid(only, "only")

    def side_view(self, outline):
        """what points of (feet along, height) go round, or an outline as region takes it, with its holes"""
        return Polygon(self.points(outline)).buffer(0) if isinstance(outline, list) else self.region(outline)

    def made(self, name):
        """the solid of a part that is there already; only a build has any"""
        raise Mistake(f"there is no solid called {name} here")

    # openings
    def opening(self, o):
        """p, q, its bottom, its top (of a slanted head the lower end) and how thick the wall is that it goes through"""
        p, q = map(np.array, self.points(o["line"]))
        base = self.number(o.get("base", self.levels[o["level"]]["floor"]))
        z0 = self.number(o["z"][0])
        return p, q, base + z0, base + min(self.heads(o)), self.number(o.get("thick", .6))

    def heads(self, o):
        """how high its top is over the floor at both ends of its line; they differ under a slope"""
        head = o["z"][1]
        if not isinstance(head, list):
            return [self.number(head)] * 2
        if len(head) != 2 or o["kind"] not in ("window", "opening"):
            raise Mistake("a slanted head is z = [bottom, [top at the start of its line, top at its end]], of a window or an opening")
        return [self.number(v) for v in head]

    def top(self, o, up=0.):
        """the height of its top, or a function of x and y where its head is slanted"""
        p, q, _, z1, _ = self.opening(o)
        a, b = self.heads(o)
        return z1 + up if a == b else self.along(p, q, z1 - min(a, b) + a + up, z1 - min(a, b) + b + up)

    def cutter(self, o):
        """what an opening takes out of the walls"""
        p, q, z0, _, thick = self.opening(o)
        return S.bar(p, q, thick + .12, z0 - (SLAB if self.number(o["z"][0]) <= 0 else 0), self.top(o))


SLAB = .02  # floors and ceilings are closed slabs this thick; what carries them stops this far short
