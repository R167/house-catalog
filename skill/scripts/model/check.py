"""Is house.glb sound? Exit 0: yes. What is listed as "look at this" is for a person to judge, and does not fail.

usage: check.py HOUSE.glb HOUSE.json

Fails: a part that is open or inside out, a cut 4 ft over a floor that does not close, a part outside of level_*, roof and site or in the wrong one,
a door, window or opening with a wall, roof, ceiling or ground across it. A place is x,y,z of its middle in feet, as in house.toml, and its size along x, y and z. Look there for two solids that cross at a very flat angle, or all but share a face.
Lists: parts of different color in one plane (they would flicker)."""
import argparse
import collections
import json
import pathlib
import sys

import manifold3d as m3
import numpy as np
from shapely import STRtree
from shapely.geometry import Polygon

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import glb
from look import cut, floors, to_solid

STANDS = ("walls_", "wall_", "gable_", "structure_", "foundation_", "roof_", "ceil_", "terrain_")  # what may not cross an opening


def faces(tris):
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    size = np.linalg.norm(n, axis=1)
    return n, size


def places(spots, most=3):
    """where some small things are, those that touch as one: the largest first, each with its middle and its size. spots: the corners of each"""
    low, high, out = np.array([s.min(0) for s in spots]), np.array([s.max(0) for s in spots]), []
    while len(low):
        a, b = low[0], high[0]
        while True:
            here = ((low <= b + .02) & (high >= a - .02)).all(1)
            c, d = low[here].min(0), high[here].max(0)
            if (c == a).all() and (d == b).all():
                break
            a, b = c, d
        out.append((a, b))
        low, high = low[~here], high[~here]
    out.sort(key=lambda ab: -np.linalg.norm(ab[1] - ab[0]))
    said = []
    for a, b in out[:most]:
        x, y, z = (a + b) / 2 + 0.
        said.append(f"at {x:.2f},{y:.2f},{z:.2f}, " + " x ".join(f"{v:.2f}" if v >= .01 or v == 0 else f"{v:.1g}" for v in (b - a)) + " ft")
    return "; ".join(said) + (f"; and in {len(out) - most} more places" if len(out) > most else "")


def unsound(parts):
    for p in parts:
        edges = collections.Counter()
        for tri in np.round(p["tris"] / 5e-4).astype(int):
            v = [tuple(c) for c in tri]
            if len(set(v)) == 3:
                edges.update([(v[0], v[1]), (v[1], v[2]), (v[2], v[0])])
        open_ = [np.array(e) * 5e-4 for e, n in list(edges.items()) if edges[e[::-1]] != n]
        volume = np.einsum("ij,ij->", p["tris"][:, 0], np.cross(p["tris"][:, 1], p["tris"][:, 2])) / 6
        if open_:
            yield f"{p['name']}: not closed, {len(open_)} open edges {places(open_)}"
        elif volume <= 0:
            yield f"{p['name']}: inside out, or without any inside: its volume is {volume:.3f} cubic ft"
        n, size = faces(p["tris"])
        ok = size > 1e-7
        wrong = p["tris"][ok][((n[ok] / size[ok][:, None]) * p["normals"][ok].mean(1)).sum(1) < .999]
        if len(wrong):
            yield f"{p['name']}: the normals of {len(wrong)} faces do not agree with them {places(wrong)}"


def section(tris, z):
    """the area of a cut at height z, from where the triangles cross it"""
    up, total = tris[:, :, 2] > z, 0.
    for t, above in zip(tris[up.any(1) & ~up.all(1)], up[up.any(1) & ~up.all(1)]):
        ends = {}
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            if above[i] != above[(i + 1) % 3]:
                ends[bool(above[i])] = a + (b - a) * (z - a[2]) / (b[2] - a[2])
        p, q = ends[True], ends[False]  # the solid is on one side of the way from where the triangle's edge goes down to where it comes up
        total += (p[0] * q[1] - q[0] * p[1]) / 2
    return abs(total)


def uncut(parts):
    for level, z in floors(parts).items():
        for p in parts:
            low, high = p["tris"][:, :, 2].min(), p["tris"][:, :, 2].max()
            if p["alpha"] < 1 or not low < z + 4 < high:
                continue
            if to_solid(p).status() != m3.Error.NoError:
                yield f"{p['name']}: cannot be cut 4 ft over {level}"
                continue
            lids = [q for q in cut([p], z + 4) if q["name"].startswith("cut ")]
            area = sum(faces(q["tris"])[1].sum() / 2 for q in lids)
            want = section(p["tris"], z + 4)
            if abs(area - want) > .02:
                yield f"{p['name']}: cut 4 ft over {level}, its lid has {area:.2f} sq ft and not {want:.2f}"


def misplaced(parts):
    for p in parts:
        tops = [c for c in p["chain"] if c.startswith("level_") or c in ("roof", "site")]
        top, name = tops[0] if tops else "", p["name"]
        if len(tops) != 1:
            yield f"{name}: it is in {tops or 'no level, roof or site'}"
        elif name.startswith(("roof_", "gable_", "chimney_")) and top != "roof" or name.startswith(("terrain_", "deck_")) and top != "site" or name.startswith("ceil_") and not top.startswith("level_"):
            yield f"{name}: it does not belong in {top}"


def blocked(parts, openings, places):
    """openings with something in them; where the floor of a room there is higher than the sill, only what is over that floor counts"""
    floor = {p["slug"]: p["floor_z_ft"] for p in places}
    tris = np.concatenate([p["tris"] for p in parts if p["name"].startswith(STANDS)])
    a, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    for o in openings:
        p, q = np.array([*o["p0_ft"], 0.]), np.array([*o["p1_ft"], 0.])
        across = np.array([p[1] - q[1], q[0] - p[0], 0]) / np.linalg.norm(q - p)
        low, high, hits = o["z_base_ft"] + max(o["sill_ft"], .02), o["z_base_ft"] + o["head_ft"], 0
        tall = high - low
        low = max(low, *(floor[r] + .02 for r in o["connects"] if r in floor), -1e9)
        if high - low < 1 and high - low <= .9 * tall:                      # a window under a foot tall is sound where the floor hides nothing of it
            yield f"{o['slug']}: only {max(0, high - low):.1f} ft of its {tall:.1f} are over the floor behind it"
            continue
        h = np.cross(across, e2)
        det = (e1 * h).sum(1)
        ok = abs(det) > 1e-9
        det = np.where(ok, det, 1)
        for u in np.linspace(.04, .96, 9):
            for w in np.linspace(.04, .96, 7):
                s = p + (q - p) * u + [0, 0, low + (high - low) * w] - a
                b, k = (s * h).sum(1) / det, np.cross(s, e1)
                c, t = k @ across / det, (e2 * k).sum(1) / det
                hits += (ok & (b > 1e-6) & (c > 1e-6) & (b + c < 1 - 1e-6) & (abs(t) < .25)).any()
        if hits:
            yield f"{o['slug']}: {hits} of 63 rays through it are blocked"


def flicker(parts):
    planes = collections.defaultdict(list)
    for i, p in enumerate(parts):
        n, size = faces(p["tris"])
        for t, d in zip(p["tris"][size > 1e-5], n[size > 1e-5] / size[size > 1e-5][:, None]):
            planes[tuple(np.round(d, 3) + 0.)].append((float(d @ t[0]), i, t, d))
    shared = collections.Counter()
    for rows in planes.values():
        d = rows[0][3]
        u = np.cross(d, [0, 0, 1] if abs(d[2]) < .9 else [1, 0, 0])
        u /= np.linalg.norm(u)
        v = np.cross(d, u)
        flat = [Polygon(np.c_[t @ u, t @ v]) for _, _, t, _ in rows]
        tree = STRtree(flat)
        for a, p in enumerate(flat):
            for b in tree.query(p):
                i, j = rows[a][1], rows[b][1]
                if b > a and i != j and abs(rows[a][0] - rows[b][0]) < .008 and tuple(parts[i]["rgb"]) != tuple(parts[j]["rgb"]) and p.is_valid and flat[b].is_valid:
                    shared[tuple(sorted((i, j)))] += p.intersection(flat[b]).area
    for (i, j), area in shared.most_common():
        if area > .02:
            yield f"{parts[i]['name']} and {parts[j]['name']} share {area:.2f} sq ft of one plane"


def report(model, document):
    """prints what is wrong with a house.glb and its house.json, and gives how many things are"""
    parts, house = glb.read(model), json.loads(document.read_text())
    print(len(parts), "parts", sum(len(p["tris"]) for p in parts), "triangles")
    bad = 0
    for what, found in (("closed, the right way out", unsound(parts)), ("every cut closes", uncut(parts)), ("in its place", misplaced(parts)), ("openings are open", blocked(parts, house["openings"], house["places"]))):
        found = list(found)
        bad += len(found)
        print(f"{'ok  ' if not found else 'FAIL'} {what}", *found, sep="\n       ")
    for line in flicker(parts):
        print("look at this:", line)
    return bad


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("glb", type=pathlib.Path)
    a.add_argument("json", type=pathlib.Path)
    a = a.parse_args()
    sys.exit(report(a.glb, a.json) > 0)


if __name__ == "__main__":
    main()
