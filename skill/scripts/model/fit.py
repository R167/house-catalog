"""Moves the wall faces of a description to where laser readings have them.

usage: fit.py FOLDER READINGS [READINGS ...] [--dry]        writes FOLDER/fitted.json, which build.py then uses
       fit.py FOLDER READINGS [READINGS ...] --built GLB     measures every reading again in a built model

READINGS are files in any of these forms (references/new-house.md):
  .json, .jsonl  records of the catalog: those of type measurement, with those of type floor in any of the files
  .json          rows with id, from, to and written_m, or distance and unit; from and to are names of faces
  .csv           the same rows under a line of column names: id,from,to,distance,unit,approx
FOLDER/fit.toml, if there, holds what else is known. The fit starts from the numbers in house.toml each time, never from its own last answer."""
import argparse
import csv
import json
import pathlib
import sys
import tomllib

import numpy as np
from shapely.geometry import Point

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import glb
from describe import Description, Mistake

FT = {"m": 1 / .3048, "cm": .01 / .3048, "mm": .001 / .3048, "in": 1 / 12, "ft": 1.}
MM = 304.8
READING, ROUGH = 3 / MM, 10 / MM  # how far off a reading may be, and one marked "about": walls are not flatter than that
KEYS = {"outside_give", "wall_give", "plan_give", "hold", "give", "distance", "reading", "floors"}


# ---- the files
def rows_of(path):
    """every record or row in a file, as dicts"""
    text = path.read_text()
    if path.suffix == ".csv":
        return list(csv.DictReader(text.splitlines()))
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    doc = json.loads(text)
    lists = [doc] if isinstance(doc, list) else [v for v in doc.values() if isinstance(v, list)]
    return [r for rows in lists for r in rows if isinstance(r, dict)]


class Reading:
    """a distance between two wall faces, lower one first; a and b are face names or expressions"""

    def __init__(self, id, level, axis, a, b, feet, give, at=None):
        self.id, self.level, self.axis, self.a, self.b, self.feet, self.give, self.at = id, level, axis, a, b, feet, give, at


# ---- what the rooms say about walls
class Edge:
    """one side of a room: a wall face at `value` across `axis`, from lo to hi; the room is on its `side`, + or -"""

    def __init__(self, level, axis, spec, value, side, lo, hi):
        self.level, self.axis, self.spec, self.value, self.side, self.lo, self.hi = level, axis, spec, value, side, lo, hi


def edges_of(d, level, outline):
    region, out, n = d.region(outline), [], len(outline)
    for i in range(n):
        p, q = outline[i], outline[(i + 1) % n]
        (x0, y0), (x1, y1) = d.points([p, q])
        for k, (u, v, lo, hi) in enumerate(((x0, x1, y0, y1), (y0, y1, x0, x1))):
            if abs(u - v) < 1e-6 and abs(hi - lo) > .05:
                mid = (lo + hi) / 2
                inside = region.contains(Point(*((u + .03, mid) if k == 0 else (mid, u + .03))))
                out.append(Edge(level, "xy"[k], p[k], u, 1 if inside else -1, min(lo, hi), max(lo, hi)))
    return out


def room_edges(d):
    return [e for r in d.rooms.values() if isinstance(r["outline"], list) for e in edges_of(d, r["level"], r["outline"])]


def over(e, f):
    return min(e.hi, f.hi) - max(e.lo, f.lo)


class Fit:
    def __init__(self, folder):
        self.d = Description(folder, fitted=False)
        path = self.d.folder / "fit.toml"
        self.more = tomllib.loads(path.read_text()) if path.exists() else {}
        if odd := set(self.more) - KEYS:
            raise Mistake(f"fit.toml does not take {', '.join(sorted(odd))}; it takes {', '.join(sorted(KEYS))}")
        held = set(self.more.get("hold", []))
        self.free = [f for f in self.d.faces if isinstance(self.d.raw[f], (int, float)) and f not in held]
        for name in held | set(self.more.get("give", {})):
            if name not in self.d.faces:
                raise Mistake(f"fit.toml: no face is called {name}")
        self.parts = {}
        self.edges = room_edges(self.d)
        self.equations = []  # name, {face: how much of it}, value, give
        self.readings, self.unused = [], []
        self.slanted = []  # readings between slanted walls: not for the fit, but compared with a built model

    def linear(self, spec):
        """what an expression is made of: {free face: factor}"""
        if spec not in self.parts:
            d, base, parts = self.d, self.d.number(spec), {}
            for f in self.free:
                was, d.raw[f], d.values = d.raw[f], d.raw[f] + 1, {}
                if abs(step := d.number(spec) - base) > 1e-9:
                    parts[f] = step
                d.raw[f], d.values = was, {}
            self.parts[spec] = parts
        return self.parts[spec]

    def equation(self, name, a, b, feet, give):
        """b less a is feet"""
        parts = dict(self.linear(b))
        for f, k in self.linear(a).items():
            parts[f] = parts.get(f, 0) - k
        known = self.d.number(b) - self.d.number(a) - sum(k * self.d.number(f) for f, k in parts.items())
        self.equations.append((name, parts, feet - known, give))

    # ---- readings
    def read(self, paths):
        rows = [r for p in paths for r in rows_of(p)]
        names = self.more.get("floors", {})
        floors = {}
        for r in rows:
            if r.get("type") == "floor":
                node = (r.get("geom") or {}).get("model_node") or ""
                floors[r["id"]] = names.get(r.get("code")) or names.get(r.get("name")) or node.removeprefix("level_")
        newest = {}
        for r in rows:
            if r.get("type") == "measurement" and not r.get("deleted_at"):
                a = r["attrs"]
                pair = (r.get("place_id"), *sorted(str(a.get(k)) for k in ("from_line", "to_line")), a.get("from_at")) if a.get("from_line") else r["id"]
                if pair not in newest or r.get("created_at", "") >= newest[pair].get("created_at", ""):
                    newest[pair] = r
            elif "from" in r and "to" in r:
                self.row(r)
        for r in newest.values():
            self.record(r, floors)
        if not self.readings and (self.unused or not self.more.get("distance")):  # distances of a scan alone are enough to begin with
            raise Mistake("no reading could be used" + "".join(f"\n  {i}: {why}" for i, why in self.unused))
        for r in self.readings:
            self.equation(f"reading {r.id}", r.a, r.b, r.feet, r.give)

    def corrected(self, id):
        """what fit.toml says about one reading"""
        more = self.more.get("reading", {}).get(id, {})
        if odd := set(more) - {"from", "to", "give_mm", "skip"}:
            raise Mistake(f"fit.toml [reading.{id}] does not take {', '.join(sorted(odd))}")
        return more

    def row(self, r):
        more = self.corrected(r["id"])
        if "skip" in more:
            return self.unused.append((r["id"], more["skip"]))
        if r.get("written_m") in (None, "") and r.get("distance") in (None, ""):
            return self.unused.append((r["id"], "has no number yet"))
        if (unit := r.get("unit") or "m") not in FT:
            raise Mistake(f"reading {r['id']}: the unit is {', '.join(FT)}, not {unit}")
        a, b = more.get("from", r["from"]), more.get("to", r["to"])
        feet = float(r["written_m"]) * FT["m"] if r.get("written_m") not in (None, "") else float(r["distance"]) * FT[unit]
        rough = str(r.get("approx") or "").lower() in ("true", "yes", "1", "~")
        self.use(r["id"], a, b, feet, more.get("give_mm", 0) / MM or (ROUGH if rough else READING), None)

    def use(self, id, a, b, feet, give, at, level=None, axis=None):
        known = [self.d.faces[f] for f in (a, b) if f in self.d.faces]
        if len(set(known)) > 1:
            return self.unused.append((id, f"{a} and {b} are not two faces of one level and direction"))
        level, axis = known[0] if known else (level, axis)
        if not level:
            return self.unused.append((id, "neither end is the name of a face"))
        try:
            if self.d.number(a) > self.d.number(b):
                a, b = b, a
        except Mistake as e:
            raise Mistake(f"reading {id}: {e}") from None
        self.readings.append(Reading(id, level, axis, a, b, feet, give, at))

    def record(self, r, floors):
        """a measurement of the catalog: its walls are lines on the floor plan, and each is the nearest side of a room that faces the beam"""
        id, a = r.get("code") or r["id"], r["attrs"]
        more = self.corrected(id)
        give = more.get("give_mm", 0) / MM or max(READING, 2 * float(a.get("accuracy") or 0) / 12)
        feet = float(a["distance"]) / 12
        if "skip" in more:
            return self.unused.append((id, more["skip"]))
        level = floors.get(r.get("place_id"))
        if "from" in more and "to" in more:
            place = None  # where the laser was held, when the record says it: the middle of both faces may be no line at all
            if a.get("from_line") and a.get("from_at") is not None:
                x0, y0, x1, y1 = map(float, a["from_line"].split())
                if min(abs(x1 - x0), abs(y1 - y0)) < .02:
                    first, second = (y0, y1) if abs(x1 - x0) < .02 else (x0, x1)
                    place = first + np.sign(second - first) * float(a["from_at"]) / 12
            return self.use(id, more["from"], more["to"], feet, give, place, level)
        if a.get("from_face") != "wall" or a.get("to_face") != "wall":
            return self.unused.append((id, f"runs from {a.get('from_face')} to {a.get('to_face')}: the fit is for walls; put a height in house.toml yourself"))
        if not a.get("from_line") or not a.get("to_line"):
            return self.unused.append((id, "its walls are numbers and not lines: name its faces in fit.toml"))
        if level not in self.d.levels:
            return self.unused.append((id, f"its floor is {level or 'in none of the files'}: give the floor records too, or name the level under [floors] in fit.toml"))
        (x0, y0, x1, y1), (u0, v0, u1, v1) = (map(float, a[k].split()) for k in ("from_line", "to_line"))
        if abs(x1 - x0) < .02 and abs(u1 - u0) < .02:
            axis, p, q, first, second = "x", x0, u0, y0, y1
        elif abs(y1 - y0) < .02 and abs(v1 - v0) < .02:
            axis, p, q, first, second = "y", y0, v0, x0, x1
        else:
            if a.get("from_at") is not None and level in self.d.levels:
                self.slanted.append((id, level, (x0, y0), (x1, y1), (u0, v0), float(a["from_at"]) / 12, feet))
            return self.unused.append((id, "its walls are slanted: name its faces in fit.toml if they can be compared"))
        at = first + np.sign(second - first) * float(a["from_at"]) / 12 if a.get("from_at") is not None else (first + second) / 2
        low, high = min(p, q), max(p, q)

        def near(line, side):
            return [e for e in self.edges if (e.level, e.axis, e.side) == (level, axis, side) and abs(e.value - line) < .8 and e.lo - .3 <= at <= e.hi + .3]
        pairs = [(abs(e.value - low) + abs(f.value - high) + abs(f.value - e.value - feet) / 2, i, e, f) for i, (e, f) in enumerate((e, f) for e in near(low, 1) for f in near(high, -1))]
        if not pairs:
            return self.unused.append((id, f"no room has a wall face at {axis} {low:.2f} and {high:.2f} where {'yx'[axis == 'y']} is {at:.2f}: name its faces in fit.toml"))
        _, _, e, f = min(pairs)
        self.use(id, e.spec, f.spec, feet, give, at, level, axis)

    # ---- what is known besides
    def walls(self):
        """walls keep the thickness they are described with, but for a little; outside walls may all be thicker or thinner by one amount, which the fit finds, and their outside faces stay"""
        seen = set()
        self.equations.append(("thickness of all outside walls", {"": 1}, 0., self.more.get("outside_give", .08)))
        wall_give = self.more.get("wall_give", .04)
        for e in self.edges:
            for f in self.edges:
                gap = f.value - e.value
                if (e.level, e.axis, e.side, f.side) == (f.level, f.axis, -1, 1) and .15 < gap < .9 and over(e, f) > .5 and (e.spec, f.spec) not in seen:
                    seen.add((e.spec, f.spec))
                    self.equation(f"wall {e.spec} / {f.spec}", e.spec, f.spec, gap, wall_give)
        for name, level in self.d.levels.items():
            outer = [o for o in edges_of(self.d, name, level["outline"]) if not self.linear(o.spec)] if isinstance(level["outline"], list) else []
            for e in [e for e in self.edges if e.level == name and self.linear(e.spec)]:
                for o in outer:  # both have the house on the same side
                    if (o.axis, o.side) == (e.axis, e.side) and .2 < (e.value - o.value) * e.side < 1 and over(e, o) > .5 and (e.spec, "outside") not in seen:
                        seen.add((e.spec, "outside"))
                        parts = self.linear(e.spec)
                        known = e.value - sum(k * self.d.number(f) for f, k in parts.items())
                        self.equations.append((f"outside wall at {e.spec}", {**parts, "": -e.side}, e.value - known, .03))

    def solve(self):
        names = [*self.free, ""]
        rows = list(self.equations)
        give = self.more.get("give", {})
        rows += [(f"plan {f}", {f: 1}, self.d.number(f), give.get(f, self.more.get("plan_give", .2))) for f in self.free]
        a = np.array([[p.get(n, 0) / g for n in names] for _, p, _, g in rows])
        b = np.array([v / g for *_, v, g in rows])
        x = np.linalg.lstsq(a, b, rcond=None)[0]
        spread = np.linalg.inv(a.T @ a)
        return dict(zip(names, x)), dict(zip(names, np.sqrt(np.diag(spread)))), {r[0]: (float(a[i] @ x - b[i]) * r[3], float(a[i] @ spread @ a[i])) for i, r in enumerate(rows)}

    def run(self):
        self.walls()
        for q in self.more.get("distance", []):
            if odd := set(q) - {"from", "to", "feet", "give_in", "why"}:
                raise Mistake(f"fit.toml [[distance]] does not take {', '.join(sorted(odd))}")
            self.equation(f"distance {q['from']} to {q['to']}", q["from"], q["to"], self.d.number(q["feet"]), q.get("give_in", 1) / 12)
        x, sure, off = self.solve()
        print("readings: what they measure, and how far the fitted walls are from them")
        doubts, checked = [], []
        for r in sorted(self.readings, key=lambda r: -abs(off[f"reading {r.id}"][0])):
            miss, own = off[f"reading {r.id}"]  # own: how much of the answer for this length is the reading itself
            free = max(1 - own, 1e-9)
            doubts.append((abs(miss) / r.give / free ** .5, r, miss / free))  # against what all else says of this length, and how sure that is
            hidden = r.give * (own / free) ** .5 * 12 > 1
            if not hidden:
                checked.append((abs(miss / free), r.id))
            print(f"  {r.id:22} {r.level} {r.a} to {r.b}: {r.feet * .3048:.3f} m, {miss * MM:+.1f} mm" + ", a slip would not show" * hidden)
        if checked:
            print(f"each reading beside what all else says of it: typically {np.median([m for m, _ in checked]) * MM:.1f} mm off, at most {max(checked)[0] * MM:.1f} mm ({max(checked)[1]}); {len(checked)} of {len(self.readings)} readings, nothing else is sure of the rest")
        for i, why in self.unused:
            print(f"  {i:22} NOT USED: {why}")
        doubts = sorted((d for d in doubts if d[0] > 4), key=lambda d: -d[0])
        for _, r, miss in doubts[:3]:
            print(f"LOOK AT {r.id}: all else makes {r.a} to {r.b} about {(r.feet + miss) * .3048:.2f} m, not {r.feet * .3048:.3f}")
        if doubts:
            print("The first is the likeliest to be wrong; once it is right the others may be too.")
        print("walls and distances that give way by more than they should:")
        for name, (miss, _) in off.items():
            give = next((g for n, _, _, g in self.equations if n == name), None)
            if give and not name.startswith("reading") and abs(miss) > give:
                print(f"  {name}: {miss * 12:+.2f} in")
        used = {f for r in self.readings for s in (r.a, r.b) for f in self.linear(s)}
        print(f"outside walls are {x[''] * 12:+.2f} in thicker than described\nface: in house.toml, now, moved, how sure (in)")
        for f in self.free:
            was = self.d.number(f)
            print(f"  {f:8} {was:9.3f} {x[f]:9.3f} {(x[f] - was) * 12:+6.2f} {sure[f] * 12:5.2f}" + "   on no reading" * (f not in used))
        return {f: round(float(x[f]), 4) for f in self.free}


# ---- the same readings in a built model, the way the catalog takes them
def crossings(tris, k, at, z):
    """where a level beam along axis k goes through upright faces: (place, the way the face looks)"""
    other = 1 - k
    p = tris[:, :, [other, 2]] - (at, z)
    a, b, c = p[:, 0], p[:, 1], p[:, 2]
    turn = lambda u, v: u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    w = np.stack([turn(b, c), turn(c, a), turn(a, b)], 1)
    total = w.sum(1)
    hit = (abs(total) > 1e-9) & ((w >= 0).all(1) | (w <= 0).all(1))
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])[:, k]
    return [(float(v), float(np.sign(n))) for v, n in zip((w[hit] * tris[hit][:, :, k]).sum(1) / total[hit], normal[hit])]


def built(fit, d, path):
    """d is the description as it was built, with what the fit moved"""
    parts, edges, off, seen, done = glb.read(path), room_edges(d), 0, 0, set()
    tris = {v: np.concatenate([p["tris"] for p in parts if f"level_{v}" in p["chain"] and p["name"].startswith(("wall", "foundation"))]) for v in {r.level for r in fit.readings} | {s[1] for s in fit.slanted}}
    for r in fit.readings:
        a, b, at = d.number(r.a), d.number(r.b), r.at
        if at is None:  # in the middle of where both faces are
            both = [(over(e, f), max(e.lo, f.lo), min(e.hi, f.hi)) for e in edges for f in edges if (e.level, e.axis, e.side, e.spec) == (r.level, r.axis, 1, r.a) and (f.level, f.axis, f.side, f.spec) == (r.level, r.axis, -1, r.b)]
            wide, lo, hi = max(both, default=(0, 0, 0))
            at = (lo + hi) / 2 if wide > .1 else None
        found = None
        for aside, z in [(q, z) for q in (.011, -.011) for z in (4, 4.5, 5, 5.5, 6, 6.5, 7, 7.25, 7.5, 7.75, 3, 2, 1)] if at is not None else []:  # a hair aside, off the edges of the triangles. No farther: a reading whose place is now inside a wall would pass
            hits = crossings(tris[r.level], "xy".index(r.axis), at + aside, d.number(d.levels[r.level]["floor"]) + z + .007)
            low, high = ([v for v, n in hits if n == side and abs(v - want) < .25] for side, want in ((1, a), (-1, b)))
            if low and high:
                found = min(high, key=lambda v: abs(v - b)) - min(low, key=lambda v: abs(v - a))
                break
        if found is None:
            print(f"  {r.id}: cannot be measured there: a wall stands where it was taken, or a face is missing. Its place is wrong, or the wall is" if at is not None else f"  {r.id}: no line on which both faces lie")
            continue
        seen += 1
        if abs(found - r.feet) > .25 / 12:
            off += 1
            print(f"  {r.id}: {r.a} to {r.b} is {found * .3048:.3f} m in the model and was read as {r.feet * .3048:.3f}, {(found - r.feet) * 12:+.2f} in")
    for id, level, p, q, to, along, feet in fit.slanted:
        p, q = np.array(p), np.array(q)
        wall = (q - p) / np.hypot(*(q - p))
        out = np.array([-wall[1], wall[0]]) * np.sign(wall[0] * (to[1] - p[1]) - wall[1] * (to[0] - p[0]))
        turned = tris[level].copy()  # the house turned so that the beam starts at 0 and goes along x
        turned[:, :, :2] = (tris[level][:, :, :2] - (p + wall * along)) @ np.stack([out, wall], 1)
        if np.linalg.det(np.stack([out, wall], 1)) < 0:
            turned = turned[:, ::-1]  # a mirrored triangle looks the other way
        for z in (4, 4.5, 5, 5.5, 6, 6.5, 7, 3, 2, 1):
            hits = crossings(turned, 0, .011, d.number(d.levels[level]["floor"]) + z + .007)
            low, high = ([v for v, n in hits if n == side and abs(v - want) < .25] for side, want in ((1, 0), (-1, feet)))
            if low and high:
                found = min(high, key=lambda v: abs(v - feet)) - min(low, key=abs)
                seen, off = seen + 1, off + (wrong := abs(found - feet) > .25 / 12)
                done.add(id)
                if wrong:
                    print(f"  {id}: {found * .3048:.3f} m in the model and was read as {feet * .3048:.3f}, {(found - feet) * 12:+.2f} in")
                break
    left = [(i, why) for i, why in fit.unused if i not in done]
    for i, why in left:
        print(f"  {i}: not compared, {why}")
    print(f"{seen - off} of {seen} readings agree with the model within 1/4 in; {len(fit.readings) + len(done) - seen + len(left)} could not be measured in it")
    return off


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder", type=pathlib.Path)
    p.add_argument("readings", type=pathlib.Path, nargs="*", help="may be left out while fit.toml has distances of a scan and there is no laser reading yet")
    p.add_argument("--dry", action="store_true", help="print, and write nothing")
    p.add_argument("--built", metavar="GLB")
    a = p.parse_args()
    fit = Fit(a.folder)
    fit.read(a.readings)
    if a.built:
        sys.exit(bool(built(fit, Description(a.folder), a.built)))
    faces = fit.run()
    if not a.dry:
        (a.folder / "fitted.json").write_text(json.dumps(dict(faces=faces), indent=1))
        print("wrote", a.folder / "fitted.json")


if __name__ == "__main__":
    main()
