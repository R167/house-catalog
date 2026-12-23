#!/usr/bin/env python3
"""Walls, openings and heights of a capture, as faces with names and as distances for the fit. The same as roomcapture.py walls.

usage: walls.py CAPTURE OUTDIR [--house HOUSE (--level NAME | --room SLUG) [--turn 0|90|180|270]] [--place FILE] [--world ID] [--scale 1.006]

Writes to OUTDIR
  walls.json      every wall face, opening, ceiling and floor, with how well it was seen
  walls.png       the same on a plan, with the names
  distances.toml  [[distance]] rows for HOUSE/fit.toml
  walk.npz        with --house or --place: the cloud in the house, for --place of other commands and for missed.py

The frame is the capture's own: feet, turned so that the walls lie along x and y, from the lowest floor up. x and y are not those of the house. With
--house, the place of the capture in that level of the house is looked for: then everything is in the house's frame, and the faces have the names that
house.toml gives them. --room says in which room most of the photos were taken; without it one room alone can fit in several places. --turn takes one of
the four ways to lay it, where the best one is wrong. --place takes a place that is known, and looks for none, but for a walk that is not placed in the house yet: the walk.npz of missed.py align, or the
capture's record from catalog_get as JSON. Walls that run along neither axis have their own list, slanted in walls.json: each as a line on the plan, from its
left end as the walk saw it, and the openings in it count from there. A floor that is not level says so, and has "slope" in walls.json: how far it falls over
what length once the lean of the whole scan is off it, that lean, its lower and higher end, and its height about every 3 ft, as x, y, z; its own z is the one in its middle. Where it finds the place itself, it prints the numbers for the record. z is over the floor, the lowest one; sill and head of
an opening are over the floor before it where that one is not level. Without --house the rows are comments, as the fit knows only those names. Needs numpy, pillow and
ffmpeg; --house needs shapely. Takes about 4 s for each minute of the walk, without the compiled module 20."""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
if __name__ == "__main__":
    import needs
    needs.packages()

import numpy as np
from PIL import Image, ImageDraw

import alone
import checked
import drift
import fusion
import place as places
import roomcapture
import slope
import together
import upright

FT = 1 / .3048
DIRECTIONS = {"+x": (0, 1), "-x": (0, -1), "+y": (1, 1), "-y": (1, -1)}  # which way a face looks: axis, sign
CELL = .05  # m, along a wall and up it


def heading(p, n, about=None):
    """how far the walls are turned from the axes, in radians: the turn at which upright surfaces, seen from above, lie in the fewest and fullest lines. about: only near this turn"""
    side = abs(n[:, 1]) < .2
    p, n = p[side], n[side]
    some = lot(p) < 200_000 / max(1, len(p))
    p, n = p[some], n[some]
    x, y, a = p[:, 0], -p[:, 2], np.arctan2(-n[:, 2], n[:, 0])

    def full(turn):
        u, v, b = x * np.cos(turn) + y * np.sin(turn), y * np.cos(turn) - x * np.sin(turn), a - turn
        total = 0
        for w, facing in ((u, np.cos(b)), (v, np.sin(b))):
            for sign in (1, -1):
                line = np.floor(w[facing * sign > .95] / .01).astype(int)
                total += (np.bincount(line - line.min()).astype(float) ** 2).sum() if len(line) > 9 else 0
        return total
    turn = max(np.radians(np.arange(0, 90, 1.)) if about is None else about + np.radians(np.arange(-6, 7)), key=full)
    for step in (.25, .05):
        turn = max(turn + np.radians(np.arange(-5, 6) * step), key=full)
    a, b, c = (full(turn + np.radians(d)) for d in (-.05, 0, .05))
    return float(turn + np.radians(.05) * np.clip((c - a) / max(4 * b - 2 * a - 2 * c, 1e-9), -.5, .5))  # the top of the curve through the three


def lot(p):
    """a number from 0 to 1 for each point, out of its place alone: so the same ones are drawn, whatever their order and whoever else is there"""
    i = np.ascontiguousarray(p, "<f4").view("<u4").reshape(-1, 3).astype(np.uint64)
    h = i[:, 0] * np.uint64(0x9E3779B97F4A7C15) ^ i[:, 1] * np.uint64(0xC2B2AE3D27D4EB4F) ^ i[:, 2] * np.uint64(0x165667B19E3779F9)
    h = (h ^ h >> np.uint64(29)) * np.uint64(0xBF58476D1CE4E5B9)
    return (h >> np.uint64(32)).astype(float) / 2 ** 32


def best(values, step):
    """the middle of the fullest place in a list of numbers"""
    h, e = np.histogram(values, np.arange((np.floor(values.min() / step) - 1) * step, values.max() + 2 * step, step))
    return e[int(np.argmax(h))] + step / 2


def runs(full, gap):
    """first and last cell of each stretch; holes of up to `gap` cells are part of it"""
    i, out = np.flatnonzero(full), []
    for k in i:
        if out and k - out[-1][1] <= gap + 1:
            out[-1][1] = k
        else:
            out.append([k, k])
    return out


class Frame:
    """capture to plan: metres, x and y along the walls, z from the floor"""

    def __init__(self, turn, floor):
        c, s = np.cos(turn), np.sin(turn)
        self.R, self.floor, self.low = np.array([[c, 0, -s], [-s, 0, -c], [0, 1, 0]]), floor, np.zeros(3)

    def points(self, p):
        return np.asarray(p) @ self.R.T - [0, 0, self.floor] - self.low

    def ways(self, n):
        return np.asarray(n) @ self.R.T

    def back(self, q):
        return (np.asarray(q) + self.low + [0, 0, self.floor]) @ self.R


def levels(p, n, up):
    """level surfaces that look up or down, as (height, square metres seen), largest first"""
    z = p[n[:, 2] * up > .95]
    out = []
    while len(z) > 400:
        at = best(z[:, 2], .02)
        here = abs(z[:, 2] - at) < .04
        area = len(np.unique(np.floor(z[here][:, :2] / CELL).astype(int), axis=0)) * CELL ** 2
        if here.sum() < 400:
            break
        out.append((float(np.median(z[here][:, 2])), area, z[here]))
        z = z[~here]
    return sorted([r for r in out if r[1] > .5], key=lambda r: -r[1])


def faces(p, n, high):
    """upright flat pieces at least 1 m high in all, and .3 m long"""
    out = []
    for way, (k, sign) in DIRECTIONS.items():
        mine = (n[:, k] * sign > .94) & (p[:, 2] > .1) & (p[:, 2] < high + .3)
        q, facing = p[mine], np.arctan2(n[mine][:, 1 - k], n[mine][:, k] * sign)
        while len(q) > 300:
            at = best(q[:, k], .01)
            near = abs(q[:, k] - at) < .035
            if near.sum() < 300:
                break
            at = float(np.median(q[near][:, k]))
            near = abs(q[:, k] - at) < .035
            here, along = q[near], q[near][:, 1 - k]
            low = np.floor(along.min() / CELL) * CELL
            grid = np.zeros((int((along.max() - low) / CELL) + 2, int((high + .4) / CELL) + 1), bool)
            grid[((along - low) / CELL).astype(int), (here[:, 2] / CELL).astype(int)] = True
            for a, b in runs(grid.sum(1) * CELL > .25, int(2.6 / CELL)):  # over doorways and windows: they are found in it after this
                tall = grid[a:b + 1].any(0).sum() * CELL
                area = grid[a:b + 1].sum() * CELL ** 2
                mid = (along >= low + a * CELL) & (along <= low + (b + 1) * CELL)
                if tall < 1 or (b - a + 1) * CELL < .3 or area < .4:
                    continue
                r = here[mid]
                turned = facing[near][mid]
                uneven = (abs(turned - np.median(turned)) > np.radians(8)).mean() > .3      # what lies in the line does not look one way: a tank, or parts of several things
                line = np.polyfit(r[:, 1 - k], r[:, k], 1) if (b - a) * CELL > .6 else (0, at)
                off = r[:, k] - np.polyval(line, r[:, 1 - k])
                ends = np.percentile(r[:, 1 - k], [.3, 99.7])
                out.append(dict(way=way, axis=k, sign=sign, at=float(np.median(r[:, k])), lo=float(ends[0]), hi=float(ends[1]), top=float(np.percentile(r[:, 2], 99.5)), bottom=float(np.percentile(r[:, 2], .5)),
                                area=area, lean=float(np.degrees(np.arctan(line[0]))), rough=float(np.std(off)), grid=grid[a:b + 1], low=low + a * CELL, **({"not_flat": True} if uneven else {})))
            q, facing = q[~near], facing[~near]
    return merge(out)


def askew(p, n, frame, high):
    """Walls that run neither along x nor along y: for each other direction that enough of the cloud looks, its frame, its share of the cloud and its faces. And which points are left for x and y."""
    side = np.flatnonzero(abs(n[:, 1]) < .3)
    way = np.arctan2(-n[side, 2], n[side, 0])
    turn = np.arctan2(-frame.R[0, 2], frame.R[0, 0])
    off = lambda t: abs((way - t + np.pi / 4) % (np.pi / 2) - np.pi / 4)     # a wall and those square to it are one direction
    turns, out, left = [turn], [], off(turn) > np.radians(9)
    while left.sum() > max(5000, .04 * len(side)) and len(turns) < 5:
        h = np.bincount((way[left] % (np.pi / 2) / np.radians(1)).astype(int) % 90, minlength=90)
        near = np.radians(np.argmax(h + np.roll(h, 1) + np.roll(h, -1)) + .5)
        here = side[left & (off(near) < np.radians(6))]
        t = heading(p[here], n[here], near) if len(here) > 3000 else near
        left &= (off(t) > np.radians(9)) & (off(near) > np.radians(6))
        if min(abs((t - u + np.pi / 4) % (np.pi / 2) - np.pi / 4) for u in turns) > np.radians(9):       # less apart it is the noise of the same walls
            turns.append(t)
    if len(turns) == 1:
        return [], np.ones(len(p), bool)
    whose = np.argmin([off(t) for t in turns], 0)
    main = np.ones(len(p), bool)
    for i, t in enumerate(turns[1:], 1):
        f = Frame(t, frame.floor)
        mine = side[whose == i]
        found = [g for g in faces(f.points(p[mine]), f.ways(n[mine]), high) if "not_flat" not in g and g["area"] > 1 and abs(g["lean"]) < 3]
        if found:
            main[mine] = False
            out.append((f, side, found))
    return out, main


def merge(found):
    """a second layer of the same wall, a few cm off and no taller, is molding or drift: the larger one stays"""
    out = []
    for f in sorted(found, key=lambda f: -f["area"]):
        twin = next((g for g in out if g["way"] == f["way"] and abs(g["at"] - f["at"]) < .07 and min(g["hi"], f["hi"]) - max(g["lo"], f["lo"]) > .8 * (f["hi"] - f["lo"])), None)
        if twin is None:
            out.append(f)
        else:
            twin["second"] = round((f["at"] - twin["at"]) * FT * 12, 2)
    return out


# ---- openings: where the camera looked through a wall
LONG = 60                                    # seconds: a walk over which a phone can lose its way
REACH = 4                                    # m, along the camera's axis: how far off a wall may be for its holes to be looked for


def look_through(s, world, framed, most=700):
    """framed: frames, each with its faces. For each face a map of its cells, how often a depth map saw something behind it, and how often it gave no depth though it looked there"""
    if "depth.bin" in s.names:
        stream, rows = fusion.stream_rows(s, world, rate=5)
        maps = list(stream.maps(rows[::max(1, len(rows) // most)]))         # chosen before any is read: that is most of the work
    else:
        maps = list(fusion.still_maps(s, world))
        maps = maps[::max(1, len(maps) // most)]
    for frame, found in framed:
        for f, counts in zip(found, (looked if fusion.house_capture else looked_slowly)(maps, frame, found)):
            f["through"], f["blind"], f["seen"] = counts


def looked(maps, frame, found):
    """look_through in one frame, by the compiled module: for each face its three counts"""
    def pose(m):
        T = np.eye(4)
        T[:3, :3], T[:3, 3] = frame.R @ m.T[:3, :3], frame.points(m.T[:3, 3])
        return T
    try:
        return fusion.house_capture.look_through([(m.mm, m.cam.K, pose(m)) for m in maps], [(f["axis"], f["sign"], f["at"], f["low"], f["grid"].shape) for f in found], CELL)
    except ValueError as e:
        raise checked.Broken(f"nobody can say what was seen through the walls: {e}")


def looked_slowly(maps, frame, found):
    """The same by numpy"""
    counts = [np.zeros((3, *f["grid"].shape), int) for f in found]
    for m in maps:
        K, (h, w) = m.cam.K, m.mm.shape
        xs, ys = np.meshgrid(np.arange(2, w - 2, 2), np.arange(2, h - 2, 2))
        ray = np.stack([(xs - K[0, 2]) / K[0, 0], -(ys - K[1, 2]) / K[1, 1], -np.ones_like(xs, float)], -1).reshape(-1, 3)
        depth, long = m.mm[ys, xs].ravel() / 1000, np.linalg.norm(ray, axis=1)
        far, eye, way = REACH * long.max(), frame.points(m.T[:3, 3][None])[0], frame.ways(ray @ m.T[:3, :3].T)
        for f, (through, blind, seen) in zip(found, counts):
            k, front = f["axis"], (eye[f["axis"]] - f["at"]) * f["sign"]
            along = eye[1 - k] - f["low"]
            if not .25 <= front < far or not -far < along < len(f["grid"]) * CELL + far:
                continue
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (f["at"] - eye[k]) / way[:, k]
                hit = np.flatnonzero((t > .2) & (t < REACH) & (abs(way[:, k]) > .45 * long))
            t, z = t[hit], depth[hit]
            i, j = np.floor((along + t * way[hit, 1 - k]) / CELL).astype(int), np.floor((eye[2] + t * way[hit, 2]) / CELL).astype(int)
            on = (i >= 0) & (j >= 0) & (i < seen.shape[0]) & (j < seen.shape[1])
            i, j, z, t = i[on], j[on], z[on], t[on]
            behind = z > t + .12 + .03 * t
            np.add.at(through, (i[behind], j[behind]), 1)
            np.add.at(blind, (i[z == 0], j[z == 0]), 1)
            np.add.at(seen, (i, j), 1)
    return counts


def to_wall(full, a, b, most):
    """a hole from cell a to b, widened on both sides to where there is wall, if that is near"""
    for k in range(a, max(-1, a - most - 1), -1):
        if full[k]:
            a = k + 1
            break
    for k in range(b, min(len(full), b + most + 1)):
        if full[k]:
            b = k - 1
            break
    return a, b


def openings(f):
    """rectangular holes in a face that the camera saw through, or got no depth from"""
    looked = f["seen"] >= 3
    open_ = looked & (f["through"] > .5 * f["seen"]) & ~f["grid"]
    glass = looked & (f["through"] + f["blind"] > .6 * f["seen"]) & ~f["grid"]
    out, (nx, nz) = [], f["grid"].shape
    z = lambda v: min(nz, max(0, int(v / CELL)))
    belly = slice(z(1.0), z(1.7))  # every door and most windows are open there
    for kind, holes in (("opening", open_), ("window or mirror", glass)):
        for a, b in runs(holes[:, belly].mean(1) > .55, 1):
            a, b = to_wall(f["grid"][:, belly].mean(1) > .5, a, b, int(.4 / CELL))
            if not .4 < (b - a + 1) * CELL < 3.5 or any(min(b, o["b"]) - max(a, o["a"]) > .3 * (b - a) for o in out):
                continue
            column = holes[a + 1:b].mean(0) > .5 if b - a > 2 else holes[a:b + 1].mean(0) > .5
            up = [r for r in runs(column, 2) if r[0] <= belly.stop and r[1] >= belly.start]
            if not up:
                continue
            wall = f["grid"][a:b + 1]
            c, d = to_wall(wall.mean(0) > .5, *up[0], int(.3 / CELL))
            sides = [f["grid"][max(0, a - 4):a, belly].any() and a > 0, f["grid"][b + 1:b + 5, belly].any() and b < nx - 1]
            over, under = wall[:, d + 1:].any(1).mean() > .4, wall[:, :c].any(1).mean() > .4
            low = c * CELL if under and c * CELL > .25 else 0.
            if not (any(sides) and (over or under)):
                continue  # the end of the wall, not a hole in it
            out.append(dict(kind=("door or doorway" if not low else "window") if kind == "opening" else kind, a=a, b=b, sill=low, head=(d + 1) * CELL if over else None, sure=all(sides) and over))
    return out


def jamb(f, p, n, rough, side):
    """the side of an opening, side 1 for the one it begins with: the surface in the depth of the wall that looks across the opening. The end of the wall's own face
    is no measure, as depth right at an edge is left out of the cloud: it makes an opening up to 2 in too wide."""
    k = f["axis"]
    behind = (f["at"] - p[:, k]) * f["sign"]
    here = p[(behind > .005) & (behind < .25) & (n[:, 1 - k] * side > .9) & (abs(p[:, 1 - k] - rough) < .12) & (p[:, 2] > .5) & (p[:, 2] < 1.8)]
    if len(here) < 40 or np.ptp(here[:, 2]) < .3:
        return None
    at = best(here[:, 1 - k], .01)
    return float(np.median(here[abs(here[:, 1 - k] - at) < .015][:, 1 - k]))


# ---- where in the house this is
def sides(folder, level, room):
    """the level, all sides of its rooms, and the plan of the one room that was named"""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "model"))
    import fit
    from describe import Description
    d = Description(folder)
    if room and room not in d.rooms:
        sys.exit(f"no room {room} in {folder}; it has {', '.join(d.rooms)}")
    level = d.rooms[room]["level"] if room else level
    found = [e for e in fit.room_edges(d) if e.level == level]
    if not found:
        sys.exit(f"no room of level {level} in {folder}; it has {', '.join(dict.fromkeys(r['level'] for r in d.rooms.values()))}")
    return level, found, d.region(d.rooms[room]["outline"]) if room else None


def sides_floor(folder, level):
    """how high a level's floor is in the house, in feet"""
    from describe import Description
    d = Description(folder)
    return float(d.number(d.levels[level]["floor"]))


def nearest(face, edges, limit):
    """the side of a room that looks the same way and lies nearest to a face (axis, sign, at, lo, hi in feet): how far off, the side, and how many feet they share"""
    axis, sign, at, lo, hi = face
    near = [(abs(e.value - at), e, min(e.hi, hi) - max(e.lo, lo)) for e in edges if e.axis == "xy"[axis] and e.side == sign]
    return min((f for f in near if f[0] < limit and f[2] > min(1., .4 * (hi - lo))), key=lambda f: f[0], default=None)


def trust(f, high):
    """How much a face says about where a wall is. What ends below the ceiling or stands askew may be an open door, a cupboard or a curtain."""
    return f["area"] * (1 if f["top"] > high - .3 else .4) * (1 if abs(f["lean"]) < 1 else .4)


def middle(values):
    """of (value, weight) the one with half of the weight on each side"""
    v, w = np.array(sorted(values)).T
    return float(v[np.searchsorted(np.cumsum(w), w.sum() / 2)])


def place(found, edges, level, plan, eye, turn, high):
    """the quarter turns to the left, and the move in feet, that lay the most wall on walls of the description, with the camera in the room that was named"""
    from shapely.geometry import Point
    flat = [(f["axis"], f["sign"], f["at"] * FT, f["lo"] * FT, f["hi"] * FT) for f in found]
    tries = []
    for q in range(4):
        if q:
            eye = (-eye[1], eye[0])
            flat = [(1, sign, at, -hi, -lo) if axis == 0 else (0, -sign, -at, lo, hi) for axis, sign, at, lo, hi in flat]
        moves = [sorted({round(e.value - at, 1) for axis, sign, at, _, _ in flat for e in edges if (e.axis, e.side) == ("xy"[k], sign) and axis == k}) for k in (0, 1)]

        def there(x, y, limit=.6):
            return [nearest((axis, sign, at + (x, y)[axis], lo + (y, x)[axis], hi + (y, x)[axis]), edges, limit) for axis, sign, at, lo, hi in flat]
        places = [(x, y) for x in moves[0] for y in moves[1] if plan is None or plan.contains(Point(eye[0] + x, eye[1] + y))]
        tries.append(max(((sum(f[2] * (1 - f[0]) for f in hit if f), q, x, y, hit, flat) for x, y in places for hit in [there(x, y)]), key=lambda t: t[0]) if places else (0, q, 0, 0, [], flat))
    ways = ", ".join(f"{90 * t[1]}: {t[0]:.0f}" for t in tries)
    tries.sort(key=lambda t: (t[1] * 90 != turn, -t[0]))
    score, q, x, y, hit, flat = tries[0]
    if not score:
        sys.exit("no wall of the capture fits that level of the house: is it the right one, or is the description more than half a foot off?")
    move, rests = [x, y], [[], []]
    for limit in (.6, .4):                                                  # again from where that leaves it
        on = {}
        for f, face in zip(found, flat):
            axis, sign, at, lo, hi = face
            if e := nearest((axis, sign, at + move[axis], lo + move[1 - axis], hi + move[1 - axis]), edges, limit):
                on.setdefault((axis, sign, e[1].value), []).append((trust(f, high) * (1 if isinstance(e[1].spec, str) else .4), e[1].value - at, e[1].spec))
        # Two faces that lie on one wall of the house are that wall and something before it: only the better one counts. And a side
        # that has a name was measured more often than one that is a mere number in a room's outline.
        rests = [[max(v, key=lambda v: v[0]) for k, v in on.items() if k[0] == axis] for axis in (0, 1)]
        move = [middle([(v, min(w, 1)) for w, v, _ in r]) if r else m for r, m in zip(rests, move)]
    certain = turn is not None or tries[1][0] <= .75 * score
    print(f"on level {level}: turned {90 * q} degrees. Feet of wall that lie on walls of the house, by turn: {ways}" + "   NOT CERTAIN: compare walls.png with the house" * (not certain))
    for letter, r, m in zip("xy", rests, move):
        off = max((abs(v - m) for _, v, _ in r), default=0)
        if len(r) < 2 or off > .25:
            certain = False
            print(f"UNSURE ALONG {letter}: " + (f"the walls it rests on disagree by up to {off * 12:.0f} in ({', '.join(str(n) for *_, n in r)})" if len(r) > 1 else f"it rests on one wall, {r[0][2]}" if r else "no wall holds it") +
                  f": all {letter} may be off by as much. Check one more {letter} with a photo: point S ID X Y --on ... --place walk.npz")
    return q, move, certain


def before(found, high):
    """What stands close before a wall and ends lower than that: an open door, a cupboard. It is no wall, and measures nothing."""
    for f in found:
        for g in found:
            gap = (f["at"] - g["at"]) * f["sign"]
            shared = min(f["hi"], g["hi"]) - max(f["lo"], g["lo"])
            if f["way"] == g["way"] and .05 < gap < .35 and shared > .5 * (f["hi"] - f["lo"]) and f["top"] < min(g["top"] - .15, high - .25):
                f["before"] = g


# ---- what comes out
def ft(v):
    return None if v is None else round(v * FT, 3)


def report(found, p, n, ceilings):
    """numbers the faces from left to right and from near to far, and puts everything in feet"""
    rows, holes = [], []
    named = {}
    for axis, letter in enumerate("xy"):
        for i, f in enumerate(sorted((f for f in found if f["axis"] == axis), key=lambda f: (round(f["at"], 2), f["lo"])), 1):
            f["name"] = named[id(f)] = f"{letter}{i}"
            over = [z for z, _, q in ceilings if ((q[:, axis] - f["at"]) * f["sign"] > .05).any() and (abs(q[:, axis] - f["at"] - f["sign"] * .4) < .3).any() and (abs(q[:, 1 - axis] - (f["lo"] + f["hi"]) / 2) < .5).any()]
            rows.append(dict(name=f["name"], looks=f["way"], at=ft(f["at"]), along=[ft(f["lo"]), ft(f["hi"])], z=[ft(f["bottom"]), ft(f["top"])], ceiling=ft(min(over)) if over else None, square_feet=round(f["area"] * FT ** 2, 1),
                             lean_deg=round(f["lean"], 2), rough_in=round(f["rough"] * FT * 12, 2), **({"second_layer_in": f["second"]} if "second" in f else {}), **({"not_flat": True} if "not_flat" in f else {})))
            for o in openings(f):
                lo, hi = f["low"] + o["a"] * CELL, f["low"] + (o["b"] + 1) * CELL
                fine = jamb(f, p, n, lo, 1), jamb(f, p, n, hi, -1)
                a, b = (v if v is not None else w for v, w in zip(fine, (lo, hi)))
                holes.append(dict(face=f["name"], kind=o["kind"], along=[ft(a), ft(b)], width=ft(b - a), sill=ft(o["sill"]), head=ft(o["head"]), jambs_seen=[v is not None for v in fine], bounded=bool(o["sure"])))
    for f in found:
        if "before" in f:
            next(r for r in rows if r["name"] == f["name"])["before"] = named[id(f["before"])]
    return rows, holes


def slants(own, frame, rows, holes, count):
    """What report found in a frame of walls that run askew, as lines in the frame of the others. A line begins at the left, seen from the side that was seen, and openings count from there."""
    out = []
    for r in sorted(rows, key=lambda r: -r["square_feet"]):
        x, sign = r["name"][0] == "x", 1 if r["looks"][0] == "+" else -1
        ends = np.array([(r["at"], v, 0) if x else (v, r["at"], 0) for v in r["along"]]) / FT
        way = frame.ways(own.back(ends[:1] + np.eye(3)[0 if x else 1] * sign) - own.back(ends[:1]))[0]
        ends = frame.points(own.back(ends))[:, :2] * FT
        turned = (sign == 1) != x                                           # is its left end the one with the larger number?
        a, b = r["along"]
        name = f"s{count + len(out) + 1}"
        mine = [{**o, "face": name, "along": [round(b - v, 3) for v in o["along"][::-1]] if turned else [round(v - a, 3) for v in o["along"]], "jambs_seen": o["jambs_seen"][::-1] if turned else o["jambs_seen"]} for o in holes if o["face"] == r["name"]]
        out.append(dict(name=name, line=ends[::-1 if turned else 1].round(3).tolist(), looks_deg=round(float(np.degrees(np.arctan2(way[1], way[0]))) % 360, 1), length=round(b - a, 3), openings=mine, was=r["name"],
                        **{k: r[k] for k in ("z", "ceiling", "square_feet", "lean_deg", "rough_in", "second_layer_in", "before") if k in r}))
    for r in out:
        if "before" in r:
            r["before"] = next(o["name"] for o in out if o["was"] == r["before"])
    for r in out:
        del r["was"]
    return out


def pairs(rows, names):
    """two faces that look at each other with nothing nearer between them, and the two sides of a wall. Between two walls of the house only a third one counts, as all else is furniture."""
    out, rows = [], [r for r in rows if "before" not in r and "not_flat" not in r]
    for a in rows:
        for b in rows:
            gap = b["at"] - a["at"]
            shared = min(a["along"][1], b["along"][1]) - max(a["along"][0], b["along"][0])
            if a["name"][0] != b["name"][0] or gap < .15 or shared < .7:
                continue
            lo, hi = max(a["along"][0], b["along"][0]), min(a["along"][1], b["along"][1])
            walls = {a["name"], b["name"]} <= set(names)
            between = any((not walls or c["name"] in names) and c["name"][0] == a["name"][0] and a["at"] + .15 < c["at"] < b["at"] - .15 and min(c["along"][1], hi) - max(c["along"][0], lo) > .5 * (hi - lo) for c in rows)
            if a["looks"][0] == "+" and b["looks"][0] == "-" and not between:
                out.append((a, b, "across", gap))
            elif a["looks"][0] == "-" and b["looks"][0] == "+" and gap < 1.2:
                out.append((a, b, "thickness of the wall", gap))
    return out


def rows_of(rows, names, scale, capture):
    """[[distance]] rows; without names they are comments, as the fit knows only the faces of house.toml"""
    quoted = lambda v: json.dumps(v, ensure_ascii=False)        # what it escapes, TOML reads the same way
    out = [f"# Across a room a phone's depth reads short, so those are times {scale}. The rows that are not comments can go into HOUSE/fit.toml, once walls.png is right."]
    for a, b, what, gap in pairs(rows, names):
        known = a["name"] in names and b["name"] in names and min(a["square_feet"], b["square_feet"]) > 12      # less can be a door or a cupboard
        feet = gap * (scale if what == "across" else 1)
        long = min(2.0, .5 + .05 * gap)  # the longer, the more the phone has drifted between the two
        text = [f"[[distance]]    # {a['name']} to {b['name']}", f'from = {quoted(names.get(a["name"], a["name"]))}', f'to = {quoted(names.get(b["name"], b["name"]))}', f"feet = {feet:.3f}", f"give_in = {long:.1f}", f'why = {quoted(f"{what}, scan {capture}")}']
        out.append("\n".join(t if known else "# " + t for t in text))
    return "\n\n".join(out) + "\n"


def picture(rows, slanted, holes, p, path, scale=36):
    q = p[(p[:, 2] > 1.2) & (p[:, 2] < 1.9)][:, :2] * FT
    low, high = (q.min(0) - 2, q.max(0) + 2) if len(q) else (np.zeros(2), np.ones(2))
    scale = checked.pixels(*(high - low), scale)
    size = ((high - low) * scale).astype(int)
    at = lambda x, y: (float((x - low[0]) * scale), float(size[1] - (y - low[1]) * scale))
    count = np.histogram2d(q[:, 0], q[:, 1], bins=size, range=[[low[0], high[0]], [low[1], high[1]]])[0]
    im = Image.fromarray((255 - 90 * np.clip(count.T[::-1] / 4, 0, 1)).astype("u1")).convert("RGB")
    d = ImageDraw.Draw(im)
    for r in rows:
        x = r["name"][0] == "x"
        ends = [(r["at"], v) if x else (v, r["at"]) for v in r["along"]]
        d.line([at(*e) for e in ends], fill=(30, 80, 200), width=3)
        m, s = sum(r["along"]) / 2, (.35 if r["looks"][0] == "+" else -.75)
        d.text(at(*((r["at"] + s, m) if x else (m, r["at"] + s + .35))), f"{r.get('face', r['name'])} {r['at']:.2f}", fill=(0, 0, 120))
        for o in holes:
            if o["face"] == r["name"]:
                d.line([at(*((r["at"], v) if x else (v, r["at"]))) for v in o["along"]], fill=(230, 120, 0) if "window" in o["kind"] else (200, 0, 0), width=7)
                m = sum(o["along"]) / 2
                d.text(at(*((r["at"] + s, m) if x else (m, r["at"] + s))), f"{o['width']:.2f} wide", fill=(170, 0, 0))
    for r in slanted:
        (x0, y0), (x1, y1) = r["line"]
        on = lambda v: at(x0 + (x1 - x0) * v / r["length"], y0 + (y1 - y0) * v / r["length"])
        d.line([on(0), on(r["length"])], fill=(30, 80, 200), width=3)
        d.text(on(r["length"] / 2), f"{r['name']} {r['length']:.2f} long", fill=(0, 0, 120))
        for o in (o for o in holes if o["face"] == r["name"]):
            d.line([on(v) for v in o["along"]], fill=(230, 120, 0) if "window" in o["kind"] else (200, 0, 0), width=7)
    im.save(path)


def options(p):
    """the arguments after the capture"""
    p.add_argument("out", type=pathlib.Path, metavar="OUTDIR", help="folder to write to")
    p.add_argument("--house", type=pathlib.Path, help="folder with house.toml")
    p.add_argument("--level", help="name of the level in house.toml that the walk was on")
    p.add_argument("--room", help="slug of the room in house.toml where most of the photos were taken")
    p.add_argument("--turn", type=int, choices=(0, 90, 180, 270), help="degrees, where the best way to lay it is wrong")
    p.add_argument("--place", metavar="FILE", help="where the walk lies, if that is known: a walk.npz, or the capture's record from catalog_get as JSON with frame_x, frame_y, frame_z and frame_rotation")
    p.add_argument("--world", help="id of a world, from roomcapture.py info; else the one with the most photos")
    p.add_argument("--scale", type=float, default=1.006, help="what lengths across a room are multiplied by (1.006)")
    return p


def main(argv):
    p = roomcapture.Parser(prog="walls.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("capture", metavar="CAPTURE", help="the capture: its .zip, or the folder")
    a = options(p).parse_args(argv)
    s = roomcapture.Session(a.capture)
    run(s, a)
    roomcapture.say_problems(s)


class NoFloor(SystemExit):
    """The walk shows no floor, so nothing in it has a height"""


def told(s, world):
    """The heights of what the phone itself calls a floor, the largest first: metres, in the capture's axes"""
    return [float(np.median(f.points[:, 1])) for f in sorted((f for f in s.planes(world) if f.surface == "floor"), key=lambda f: -f.area())]


def own(s, world, say=print):
    """The frame of a walk that nobody has placed: x and y along its walls, 0 at its lower ends, z from its lowest floor. walls and depth both draw in it. With the cloud in it, and its level floors"""
    cloud = fusion.kept(s, world, say=say)
    p, n = cloud["p"], cloud["n"]
    frame = Frame(heading(p, n), 0)
    frame.low, floors = ground(frame, p, n, told(s, world))
    return frame, cloud, floors


def ground(frame, p, n, told=()):
    """Sets the frame's floor, and gives where its x and y begin, and the floors: (z over the lowest, square metres). Where the cloud holds less than a square metre
    of floor, as when somebody looked at one thing, it goes by the piece there is at a height that the phone calls a floor: told"""
    q = frame.points(p)
    floors = [f for f in levels(q, frame.ways(n), 1) if f[1] > 1]
    up = q[frame.ways(n)[:, 2] > .95]
    for y in told if not floors else ():
        here = up[abs(up[:, 2] - y) < .1]
        if len(here) >= 400:
            floors = [(float(np.median(here[:, 2])), len(np.unique(np.floor(here[:, :2] / CELL).astype(int), axis=0)) * CELL ** 2)]
            break
    if not floors:
        raise NoFloor("no floor was seen: a walk has to show it")
    frame.floor = min(f[0] for f in floors if f[1] > .3 * floors[0][1])
    return np.array([*np.percentile(q[:, :2], .5, axis=0), 0]), [(f[0] - frame.floor, f[1]) for f in floors]


def laid(turn, floor, quarters, move, height, world):
    """What `place` found, for a walk whose walls run at `turn`: the frame of the house, and the walk's place in it. floor: metres, of the walk's own floor. height: feet, of that floor in the house"""
    frame = Frame(turn - quarters * np.pi / 2, floor)
    frame.low = np.array([-move[0] / FT, -move[1] / FT, 0])
    return frame, places.Place(quarters * np.pi / 2 - turn, [*move, height - floor * FT], world=world)


def not_level(s, world, frame, p, n):
    """The floors that truly fall, each with what it does once the lean of the scan is off it, as `true`. The others only seem to, or in one part: that is said. What was found is kept for `point` and `box`"""
    out, lean = [], []
    looks = lambda: slope.looks(s, world, frame.points, frame.ways)
    if slope.thin(p, n):
        print("the floor was seen too thinly to say whether it is level")
    for f in slope.slopes(p, n):
        at = lambda xy: f"x {xy[0] * FT:.1f}, y {xy[1] * FT:.1f}"
        what = f"the floor at {f.middle * FT:.2f} comes out {f.fall * FT * 12:.1f} in lower at {at(f.ends[0])}, over {f.long * FT:.0f} ft"
        if f.fall <= f.limit and not f.partly:
            print(f"{what}: no more than a scan's own error, so it is taken as level")
            continue
        if not lean:                                                        # once for the walk, and only where a floor asks for it: it takes seconds
            got = upright.scan(s, world)
            turn = frame.ways([[1, 0, 0], [0, 0, 1]])[:, :2].T
            lean.append(None if got is None else (turn @ got[0], turn @ got[1] @ turn.T))
        g = f.true = f.judged(lean[0])
        if g.beyond:
            maps = slope.shown(looks(), f)
            if maps is not None and maps >= slope.MAPS:
                out.append(f)
            else:
                print(f"{what}: " + ("too few depth maps show it, so it is NOT KNOWN whether that is the floor or the phone's height that slid" if maps is None else
                                     "but each depth map by itself shows it level or nearly so: the phone's height slid, not the floor") + ". It is taken as level")
        elif g.partly:
            maps = slope.alone(looks(), f)
            print(f"the floor at {f.middle * FT:.2f} {'sags' if g.down else 'rises'} by {g.part * FT * 12:.1f} in at {at(g.there)}" + (
                ". The rest of it is taken as level: count a height there by hand" if maps is not None and maps >= slope.MAPS else
                ", or the phone's height slid: that is OPEN, as no depth map shows it by itself. It is taken as level"))
        elif g.fall <= g.limit and g.lean is not None:
            print(f"{what}, but the whole scan leans by {abs(g.lean) * 100:.1f}%: without that it is {g.fall * FT * 12:.1f} in, no more than a scan's own error, so it is taken as level")
    slope.keep(s, world, [frame.back(np.c_[f.at, f.z]) for f in out])
    return out


def floors_and(falls, p, n):
    """The floors as levels gives them, each with None; and those that fall as one floor each, with its height in the middle and its Slope"""
    out = []
    for f in falls:
        on = (n[:, 2] > .8) & f.on(p)
        out.append((f.middle, len(np.unique(np.floor(p[on][:, :2] / CELL).astype(int), axis=0)) * CELL ** 2, p[on], f))
        p, n = p[~on], n[~on]
    return sorted([*out, *((*f, None) for f in levels(p, n, 1))], key=lambda f: -f[1])


def slope_row(f):
    """What walls.json says of a slope, in feet"""
    g = f.true
    return dict(down_in=round(g.fall * FT * 12, 1), over_ft=round(g.long * FT, 1), scan_leans_percent=None if g.lean is None else round(g.lean * 100, 2), lower_end=[ft(v) for v in g.ends[0]], higher_end=[ft(v) for v in g.ends[1]], heights=(f.heights() * FT).round(2).tolist())


def spot(o, rows, slanted):
    """The place on the plan a foot before the middle of an opening, in feet"""
    v = sum(o["along"]) / 2
    for r in slanted:
        if r["name"] == o["face"]:
            (a, b), way = np.array(r["line"]), np.radians(r["looks_deg"])
            return a + (b - a) * v / r["length"] + [np.cos(way), np.sin(way)]
    r = next(r for r in rows if r["name"] == o["face"])
    at = r["at"] + (1 if r["looks"][0] == "+" else -1)
    return np.array([at, v] if r["name"][0] == "x" else [v, at])


def over_the_floor(o, at, falls):
    """Counts the sill and head of an opening from the floor before it, if that is one that falls. at: the place on the plan before it, in feet. A sill of 0 is the floor itself"""
    under = [z for z, far in ((v[0] * FT for v in f.under(at / FT)) for f in falls) if far < 3 and z < (o["head"] or o["sill"] + 1)]
    if under:
        z = max(under)
        o.update(floor=round(z, 3), sill=o["sill"] and round(o["sill"] - z, 3), head=o["head"] and round(o["head"] - z, 3))


def besides(r):
    """What else there is to say of a wall, straight or askew"""
    return (f"  second layer {r['second_layer_in']:+.1f} in" if "second_layer_in" in r else "") + (f"  STANDS CLOSE BEFORE {r['before']} AND ENDS LOWER: an open door or a cupboard, not the wall" if "before" in r else "")


def fallen(r):
    """What is said of a floor that is not level"""
    if r is None:
        return ""
    lean = "which MAY BE THE SCAN'S TILT, as nothing upright says how the scan leans" if r["scan_leans_percent"] is None else f"after {abs(r['scan_leans_percent']):.1f}% that the whole scan leans"
    return (f". THIS FLOOR IS NOT LEVEL: {r['down_in']:.1f} in over {r['over_ft']:.0f} ft, {lean}, lower at x {r['lower_end'][0]:.1f}, y {r['lower_end'][1]:.1f}. "
                                 "Its height is the one in the middle; count a height from the floor under the thing: slope.heights in walls.json")


def run(s, a):
    if bool(a.house) != bool(a.level or a.room):
        sys.exit("--house needs --level or --room, and they need --house")
    if a.house and not (a.house / "house.toml").exists():
        sys.exit(f"no house.toml in {a.house}")
    if a.place and a.turn is not None and not a.house:
        sys.exit("--place says how it is turned: leave --turn out")
    world = s.world(a.world)
    known, slid = places.load(a.place, s, world) if a.place else None, None
    if known and a.house and not {"x", "y"} <= set(known.held):             # put right by itself, or along its own walls: where it lies in the house is still to be found
        known, slid = None, known
    if known and a.turn is not None:
        sys.exit("--place says how it is turned: leave --turn out")
    a.out.mkdir(parents=True, exist_ok=True)
    cloud = fusion.kept(s, world)
    p, n = cloud["p"], cloud["n"]
    try:
        doc, q, names, known, certain = survey(s, world, p, n, known, a)
    except NoFloor:
        slope.keep(s, world, [])
        return print("No depth map of this capture shows a floor, so there is no picture or list of its walls. Its photos can be measured all the same: point, box and quad go by what is in them.")
    if slid and slid.drift is not None:
        known.drift = together.on(places.Place(known.turn - slid.turn, [0, 0, 0]), slid).drift
    rows, slanted, holes = doc["faces"], doc["slanted"], doc["openings"]
    (a.out / "walls.json").write_text(json.dumps(doc, indent=1))
    (a.out / "distances.toml").write_text(rows_of(rows, names, a.scale, s.info["id"]))
    picture(rows, slanted, holes, q, a.out / "walls.png")
    for r in rows:
        print(f"{r['name']:4} {r.get('face', '') + format(r['off_in'], '+.1f') + ' in' if 'face' in r else '':18} looks {r['looks']}  at {r['at']:7.2f}  from {r['along'][0]:6.2f} to {r['along'][1]:6.2f}  up to {r['z'][1]:5.2f}  {r['square_feet']:6.1f} sq ft  flat to {r['rough_in']:.2f} in" + f"  leans {r['lean_deg']:+.1f} deg" * (abs(r["lean_deg"]) > .5) + besides(r) + "  NOT ONE FLAT SURFACE: a tank, a pipe, or things side by side. The line only touches them" * ("not_flat" in r))
    for r in slanted:
        (x0, y0), (x1, y1) = r["line"]
        print(f"{r['name']:4} askew: from {x0:.2f},{y0:.2f} to {x1:.2f},{y1:.2f}  looks {r['looks_deg']:.0f} degrees from +x, {r['length']:.2f} long  z {r['z'][0]:.2f} to {r['z'][1]:.2f}  {r['square_feet']:6.1f} sq ft  flat to {r['rough_in']:.2f} in" + besides(r))
    for o in holes:
        print(f"{o['kind']} in {o['face']}: from {o['along'][0]:.2f} to {o['along'][1]:.2f}, {o['width']:.2f} wide, sill {o['sill']:.2f}, head {'not seen' if o['head'] is None else format(o['head'], '.2f')}" + "  (a jamb was not seen: up to 2 in too wide)" * (not all(o["jambs_seen"])) + "  (not wall on all sides: look)" * (not o["bounded"]))
    if not doc["floors"]:
        print("Hardly any floor was seen: heights are over the small piece that the phone calls the floor")
    for name, many in (("floor", doc["floors"]), ("ceiling", doc["ceilings"])):
        for c in many:
            print(f"{name} at {c['z']:.2f}, {c['square_feet']:.0f} sq ft, x {c['x'][0]:.1f} to {c['x'][1]:.1f}, y {c['y'][0]:.1f} to {c['y'][1]:.1f}" + fallen(c.get("slope")))
    if known:
        places.save(a.out / "walk.npz", known, s, p, n, cloud.get("c"))
    if known and (slid or not a.place):
        off = sorted(abs(r["off_in"]) for r in rows if "face" in r)
        print("\n" + "\n".join(places.record(known, f"{len(off)} walls, typically {np.median(off):.1f} in off, the worst {off[-1]:.1f} in" + ", NOT CERTAIN, so do not record it yet: settle the lines in capitals above" * (not certain) if off else "no wall", places.elsewhere(s, world))))
    say_doubled(s, world)


def say_doubled(s, world):
    """Whether the walk saw its walls twice, in two places. Not where its drift is taken out already"""
    if s.drift is not None:
        return
    maps = drift.looks(s, world, places.Place(0, [0, 0, 0]), rate=.5)
    share = alone.doubled(maps)
    if share is None and maps and maps[-1][0] - maps[0][0] > LONG:
        print(f"\nNOT KNOWN whether the phone lost its way: this is a long walk, and too few walls were seen again {alone.APART:.0f} seconds later or more to tell. A long distance in it may be off by feet: check one with a laser")
    if share is not None and share < alone.DOUBLE:
        print(f"\nWALLS LIE DOUBLE: of the walls seen again {alone.APART:.0f} seconds later or more, only {100 * share:.0f}% lie where they lay, as the phone lost its way. A face above can be one wall drawn twice: take no size from this. Put the walk right first, "
              "in the background, half a minute or more (onto a model of the house if there is one: missed.py align --help):\n"
              f"  roomcapture.py fuse {s.path} cloud.ply\n  missed.py align {s.path} cloud.ply walk.npz --drift\n  roomcapture.py walls {s.path} OUTDIR --place walk.npz")


def survey(s, world, p, n, known, a):
    """All that walls.json holds, in the frame of the house where the walk has a place in it, known or found by a.house. Also the cloud in that frame, the names that the faces have in the house, the place, and whether what was found is certain"""
    turn = -known.turn if known else heading(p, n)
    frame = Frame(turn, 0)
    low, _ = ground(frame, p, n, told(s, world))
    w = frame.ways(n)
    if known:
        frame.low = np.array([*-known.move[:2] / FT, 0])
    elif not a.house:
        frame.low = low
    q = frame.points(p)
    ceilings = [c for c in levels(q, w, -1) if c[0] > 1.8]
    high = max((c[0] for c in ceilings), default=2.6)
    others, main = askew(p, n, frame, high)
    certain = True
    found = faces(q[main], w[main], high)
    if a.house:
        level, edges, plan = sides(a.house, a.level, a.room)
    if a.house and not known:
        eye = frame.points([np.median([t.cam.origin for t in s.stills.values() if t.world == world], axis=0)])[0] * FT if a.room else (0, 0)
        quarters, move, certain = place([f for f in found if "not_flat" not in f], edges, level, plan, eye, a.turn, high)
        frame, known = laid(turn, frame.floor, quarters, move, sides_floor(a.house, level), world)
        q, w = frame.points(p), frame.ways(n)
        ceilings, found = [c for c in levels(q, w, -1) if c[0] > 1.8], faces(q[main], w[main], high)
    look_through(s, world, [(frame, found), *((f, g) for f, _, g in others)])
    before(found, high)
    rows, holes = report(found, q, w, ceilings)
    slanted, there = [], []
    for f, side, g in others:
        before(g, high)
        q2 = f.points(p[side])
        for r in slants(f, frame, *report(g, q2, f.ways(n[side]), [(z, area, f.points(frame.back(c))) for z, area, c in ceilings]), len(slanted)):
            slanted.append(r)
            there += r.pop("openings")
    what = lambda many: [dict(z=ft(z), square_feet=round(area * FT ** 2, 1), x=[ft(v) for v in np.percentile(c[:, 0], [1, 99])], y=[ft(v) for v in np.percentile(c[:, 1], [1, 99])]) for z, area, c in many]
    falls = not_level(s, world, frame, q, w)
    floors = floors_and(falls, q, w)
    floors = [row if f is None else {**row, "slope": slope_row(f)} for row, (*_, f) in zip(what([f[:3] for f in floors]), floors)]
    if falls:
        for o in holes + there:
            over_the_floor(o, spot(o, rows, slanted), falls)
    names = {}
    sure = {f["name"]: trust(f, high) for f in found}
    for r in sorted((r for r in rows if "before" not in r and "not_flat" not in r), key=lambda r: -sure[r["name"]]) if a.house else []:  # of two that lie on one wall the better has its name
        f = nearest(("xy".index(r["name"][0]), 1 if r["looks"][0] == "+" else -1, r["at"], *r["along"]), edges, .5)
        if f and isinstance(f[1].spec, str) and f[1].spec not in names.values():
            names[r["name"]] = r["face"] = f[1].spec
            r["off_in"] = round((r["at"] - f[1].value) * 12, 1)
    doc = dict(capture=s.info["id"], world=world, units="feet", faces=rows, slanted=slanted, openings=holes + there, floors=[f for f in floors if f["z"] < 1.5 or f["square_feet"] > 15], ceilings=what(ceilings), problems=s.problems)
    return doc, q, names, known, certain


if __name__ == "__main__":
    roomcapture.shell(main)
