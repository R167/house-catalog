"""What the depth of a capture holds, as pictures and in words, before anybody measures or draws anything. Used by roomcapture.py depth.

Depth that the phone is sure of (confidence 2) is blue to green in every picture, depth that it marks as unsure (0 and 1) is orange to brown. Where a capture
has no depth.bin, the phone's mesh fills in what no photo's depth shows, in violet: it was made from depth that was not kept, and is round at its corners.

How unsure depth is cleaned. Most of it is right. Four real walks were judged by their own sure depth, where that shows the same place at another moment: 94 to
97 % of all unsure pixels lie on a surface, the rest hang in the air. Those are at the edges of things, where one pixel sees near and far at once, and have
confidence 0 far more often than 1. So:
  1. A pixel goes if the depth jumps beside it, if it sees its surface at less than 10 degrees, or if it is beyond 5 m.
  2. What is left has to show a place once with confidence 1, or at two moments with confidence 0 (`TIMES`). Then 97 to 99 % is right. Asking for three moments gives
     99 %, and loses half of what only unsure depth shows: ceilings over stairs are seen once, in passing.
  3. A point goes that stands alone, that sure depth looks straight through, or that lies behind a sure surface from everywhere that it was seen: a shiny floor and
     a mirror show such places.
"""
import json
import os
import tempfile
import types

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import checked
import fusion
import walls
from walls import FT
from checked import Broken

SURE, UNSURE, MESH = 0, 1, 2
CELL, JUDGE = .02, .04                      # metres: the points that are drawn, and the places at which unsure depth has to come back
MESH_POINTS = 20_000_000                    # most points laid on the phone's mesh: 5,000 square metres of surface
RATE, MOST = 3.4, 2400                      # maps a second that are read, and maps in all
TIMES = 1                                   # moments at which unsure depth has to show a place: a map with confidence 1 counts as one, with 0 as a half
SLANT = {SURE: .2, UNSURE: .17}             # cosine of the steepest view of a surface that counts
PLAN = .08                                  # metres: cells in which free space and parts are worked out
INTO = .06                                  # metres: the plan's zero, where its first walls stand, lies so far into a cell and not on its edge
PATCH = .1                                  # metres: cells in which covered and not covered is counted
KNEE, HEAD = .5, 1.8
INK = {SURE: (28, 62, 120), UNSURE: (235, 120, 20), MESH: (140, 90, 170)}
NAMES = {SURE: "sure", UNSURE: "unsure", MESH: "mesh only"}


BUCKETS = 16


class Seen:
    """Which places each map with unsure depth showed, written out as it comes: held all at once they are a gigabyte for some minutes of walk."""
    ROW = np.dtype([("k", "<i8"), ("n", "<f4"), ("i", "<i4")])

    def __init__(self):
        self.rows = fusion.Aside(self.ROW)

    def add(self, k, n, i):
        rows = np.empty(len(k), self.ROW)
        rows["k"], rows["n"], rows["i"] = k, n, i
        for b in range(BUCKETS):
            self.rows.put(b, rows[k % BUCKETS == b])

    def sums(self):
        """For each place: its key, how often it was seen, and the first, middle and last map that saw it. In the order of the keys."""
        out = []
        for b in range(BUCKETS):
            rows = self.rows.get(b)
            rows = rows[np.argsort(rows["k"], kind="stable")]                     # of one place, by time
            if not len(rows):
                continue
            u, first, back = np.unique(rows["k"], return_index=True, return_inverse=True)
            last = np.r_[first[1:], len(rows)] - 1
            out.append((u, np.bincount(back, rows["n"]), np.stack([rows["i"][j] for j in (first, (first + last) // 2, last)], 1)))
        if not out:
            return np.zeros(0, np.int64), np.zeros(0), np.zeros((0, 3), np.int32)
        u, times, maps = (np.concatenate([a[i] for a in out]) for i in range(3))
        o = np.argsort(u)
        return u[o], times[o], maps[o]


def means(stretches):
    """Position and direction of each cell that was written out, square by square"""
    out, cells = [(np.zeros((0, 3)), np.zeros((0, 3)))], 0
    for x, z in sorted(stretches.squares):
        k, v, _ = stretches.read(stretches.whole(x, z))
        if k is None:
            continue
        a, b = stretches.cells(k)
        v = v[(a // stretches.across == x) & (b // stretches.across == z)]
        cells += len(v)
        if cells > fusion.SURFACE:
            raise Broken("the capture has more surface than a house")
        out.append((v[:, 1:4] / v[:, :1], v[:, 4:7] / np.maximum(np.linalg.norm(v[:, 4:7], axis=1, keepdims=True), 1e-9)))
    return [np.concatenate(a) for a in zip(*out)]


# ---- the points

def look(z, conf, K):
    """One map in camera axes: position, direction towards the camera, confidence and weight of the pixels that show a surface."""
    h, w = z.shape
    z = np.where((z > fusion.NEAR) & (z < fusion.FAR), z, np.nan)
    xs, ys = np.meshgrid(np.arange(w), np.arange(h))
    p = np.stack([(xs - K[0, 2]) / K[0, 0] * z, -(ys - K[1, 2]) / K[1, 1] * z, -z], -1)
    q, step = fusion.smooth(p), 2
    dx, dy = np.full_like(p, np.nan), np.full_like(p, np.nan)
    dx[:, step:-step] = q[:, 2 * step:] - q[:, :-2 * step]
    dy[step:-step] = q[2 * step:] - q[:-2 * step]
    n = np.cross(dy, dx)
    with np.errstate(all="ignore"):
        jump = np.maximum(abs(np.diff(z, axis=1, prepend=np.nan)), abs(np.diff(z, axis=0, prepend=np.nan)))
        edge = fusion.spread(jump > .03 + .03 * z)
        n /= np.linalg.norm(n, axis=-1, keepdims=True)
        cos = -np.einsum("ijk,ijk->ij", n, p) / np.linalg.norm(p, axis=-1)
        ok = ~edge & (cos > np.where(conf >= 2, SLANT[SURE], SLANT[UNSURE]))
    few = np.ones(z.shape, bool)
    few[1::2], few[:, 1::2] = False, False
    ok &= few | (z > 1.5)                                               # near by, every second pixel each way says the same
    return p[ok], n[ok], conf[ok], cos[ok] / (.004 + .002 * z[ok] ** 2) ** 2 * 1e-4


def maps_of(s, world):
    """(time, camera, depth, confidence, photo or row) of the maps to read, spread evenly over the walk; and whether they come from depth.bin."""
    if "depth.bin" in s.names:
        st = fusion.Stream(s)
        rows = [r for r in st.rows if r.get("depth") and r["world"] == world and r["tracking"] == "normal"]
        kept, due = [], -1e9
        for r in rows:
            if r["t"] >= due - .02:
                kept.append(r)
                due = r["t"] + 1 / RATE
        kept = kept[:: -(-len(kept) // MOST) or 1]
        if kept:
            def read():
                for r in kept:
                    d = st.depth(r)
                    if d:
                        yield r["t"], st.camera(r, d[0].shape[1], d[0].shape[0]), *d, r
            return read(), st

    def read():
        for x in s.usable(world):
            if x.row.get("depth"):
                z, conf = x.depth()
                yield x.t, fusion.Camera(x.row["depth"]["K"], x.fix @ np.array(x.row["depth"]["T"], float), z.shape[1], z.shape[0]), z, conf, x
    return read(), None


class Place:
    """What is asked for of a walk: all within r metres of a spot of the plan, on every floor"""
    MARGIN = 1.5                                                        # metres round it that the work has to see

    def __init__(self, x, y, r):
        self.at, self.r = np.array([x, y], float), r

    def near(self, q, more=0.):
        return np.hypot(*(np.asarray(q)[:, :2] - self.at).T) < self.r + more

    def crossed(self, eye, ends):
        """Whether one of the ways from an eye to these ends leads over it, or over its margin"""
        way = ends[:, :2] - eye[:2]
        far = np.clip(((self.at - eye[:2]) * way).sum(1) / np.maximum((way ** 2).sum(1), 1e-9), 0, 1)
        return bool(self.near(eye[:2] + far[:, None] * way, self.MARGIN).any())

    def __str__(self):
        return f"within {self.r * FT:.1f} ft of x {self.at[0] * FT:.1f}, y {self.at[1] * FT:.1f}"


def rays(cam, z, step=8):
    """The ways to some of a map's pixels that have depth, in the capture's axes with 1 along the camera's own axis; and how deep they are"""
    ys, xs = np.mgrid[step // 2:z.shape[0]:step, step // 2:z.shape[1]:step]
    z = z[step // 2::step, step // 2::step]
    ok = z > .3
    K = cam.K
    return np.stack([(xs[ok] - K[0, 2]) / K[0, 0], -(ys[ok] - K[1, 2]) / K[1, 1], -np.ones(ok.sum())], 1) @ cam.T[:3, :3].T, np.minimum(z[ok], fusion.FAR)


class Cloud:
    """Everything the depth shows of one world, or of one Place in it. Axes of the capture: metres, y up. After `turn`: of the plan, z up.
    For a place, maps that do not reach it are None: all others keep their numbers, and each sum is over the same maps as for the whole walk."""

    def read(self, s, world, say):
        """The points of all maps, one per cell, those of the unsure depth only where it came back"""
        self.s, self.world = s, world
        cells = {kind: fusion.Cells(CELL) for kind in (SURE, UNSURE)}
        written = {kind: fusion.Stretches(None, CELL, margin=0) for kind in cells}
        seen, self.maps, self.eyes, self.t, self.rows, share = Seen(), [], [], [], [], np.zeros(3)
        read, self.stream = maps_of(s, world)
        for t, cam, z, conf, row in read:
            self.eyes.append(cam.T[:3, 3]); self.t.append(t); self.rows.append(row)
            if self.place:
                way, far = rays(cam, z)
                eye, ends = (self.own[0].points(a) for a in (cam.T[None, :3, 3], cam.T[:3, 3] + way * far[:, None]))
                if not self.place.crossed(eye[0], ends):
                    self.maps.append(None)
                    continue
            part = self.window(cam, z, conf) if self.place else (z, conf, cam.K)
            share += np.bincount(np.minimum(part[1].ravel(), 2), minlength=3)
            p, n, c, w = look(*part)
            p, n = p @ cam.T[:3, :3].T + cam.T[:3, 3], n @ cam.T[:3, :3].T
            if self.place:
                near = self.place.near(self.own[0].points(p), Place.MARGIN)
                p, n, c, w = p[near], n[near], c[near], w[near]
            for kind, mine in ((SURE, c >= 2), (UNSURE, c < 2)):
                cells[kind].add(p[mine], n[mine], w[mine])
                if cells[kind].used > 1.5 * fusion.HELD:
                    cells[kind].fold()
                    if cells[kind].done > fusion.HELD:
                        written[kind].write(cells[kind])
            u, back = np.unique(fusion.keys(p[c < 2], JUDGE), return_inverse=True)      # once per map, by the best that it has there
            best = np.zeros(len(u))
            np.maximum.at(best, back, np.where(c[c < 2] == 1, 1, .5))
            seen.add(u, best, len(self.maps))
            if len(self.maps) % 200 == 199:
                say(f".. depth maps read: {len(self.maps) + 1}")
            self.maps.append(fusion.Map(t, cam, fusion.sure(z, conf), None))
        self.eyes, self.t = np.array(self.eyes).reshape(-1, 3), np.array(self.t)
        self.share = share / max(share.sum(), 1)
        for kind in list(cells):
            written[kind].write(cells.pop(kind))
        P, N, kinds = [], [], []
        for kind, cell in written.items():
            p, n = means(cell)
            if kind == UNSURE and len(p):
                u, times, from_ = seen.sums()
                i = np.minimum(np.searchsorted(u, k := fusion.keys(p, JUDGE)), len(u) - 1)
                often = np.where(u[i] == k, times[i], 0) >= (TIMES if self.stream else .5)
                self.from_ = from_, u
                p, n = p[often], n[often]
                crowd = fusion.crowd(p, np.ones(len(p))) if len(p) else np.zeros(0)
                p, n = p[crowd >= 10], n[crowd >= 10]
            P.append(p); N.append(n); kinds.append(np.full(len(p), kind, "u1"))
        return P, N, kinds

    def __init__(self, s, world, say=print, place=None, own=None):
        self.place, self.own, self.whole = place, own, place is None      # `own` is what walls.own gives, which a place is told in
        P, N, kinds = self.read(s, world, say)
        self.p, self.n, self.kind = np.concatenate(P), np.concatenate(N), np.concatenate(kinds)
        say(f".. {len(self.p)} points; leaving out what was seen through or moved")
        if len(self.p):
            k, back = np.unique(fusion.keys(self.p, JUDGE, self.n), return_inverse=True)
            mean = np.stack([np.bincount(back, self.p[:, i]) for i in range(3)], 1) / np.bincount(back)[:, None]
            yes, no = fusion.seen_through(mean, self.maps)
            alone = fusion.crowd(mean, np.bincount(back)) < 8
            keep = ~((no > np.maximum(1, .5 * yes)) | alone)[back]
            say(f"{self.many()} depth maps, {len(self.p)} points, {(~keep).sum()} of them in the air or moving")
            self.p, self.n, self.kind = self.p[keep], self.n[keep], self.kind[keep]
        if not self.stream:
            self.mesh()
        # Unsure depth, or mesh, where sure depth shows the same surface says nothing new.
        for over in (UNSURE, MESH):
            mine = self.kind == over
            if mine.any() and (better := self.kind < over).any():
                known = np.unique(around(self.p[better], .05))
                self.p, self.n, self.kind = (a[~mine | ~np.isin(fusion.keys(self.p, .05), known)] for a in (self.p, self.n, self.kind))
        ghost = self.ghosts()
        self.p, self.n, self.kind = self.p[~ghost], self.n[~ghost], self.kind[~ghost]
        if not len(self.p):
            raise SystemExit(f"the walk shows nothing {self.place}" if self.place else "no depth and no mesh in that world")
        checked.place(self.p)

    def window(self, cam, z, conf):
        """The part of a map, with its lens, that shows something of the place, and the few pixels around it by which a slant is judged"""
        ys, xs = np.mgrid[:z.shape[0], :z.shape[1]]
        ray = np.stack([(xs - cam.K[0, 2]) / cam.K[0, 0], -(ys - cam.K[1, 2]) / cam.K[1, 1], -np.ones(z.shape)], -1)
        mine = self.place.near(self.own[0].points((ray * z[..., None]).reshape(-1, 3) @ cam.T[:3, :3].T + cam.T[:3, 3]), Place.MARGIN).reshape(z.shape)
        (y0, y1), (x0, x1) = ((max(0, i.min() - 4), i.max() + 5) if len(i) else (0, 8) for i in np.nonzero(mine))      # a map that only looks over it has nothing in any window
        K = cam.K.copy()
        K[:2, 2] -= x0, y0
        return z[y0:y1, x0:x1], conf[y0:y1, x0:x1], K

    def many(self):
        return sum(m is not None for m in self.maps)

    def ghosts(self):
        """Unsure points that lie behind a sure surface from everywhere that they were seen: what a shiny floor or a mirror shows."""
        out = np.zeros(len(self.p), bool)
        mine = np.flatnonzero(self.kind == UNSURE)
        if self.place:                                                  # half a metre outside is as far as the report looks for a wall
            mine = mine[self.place.near(self.own[0].points(self.p[mine]), .6)]
        if not len(mine):
            return out
        sure = np.unique(fusion.keys(self.p[self.kind == SURE], JUDGE))
        maps, u = self.from_
        p = self.p[mine]
        i = np.minimum(np.searchsorted(u, fusion.keys(p, JUDGE)), len(u) - 1)
        hidden = np.arange(len(p) if len(sure) else 0)
        for j in range(3):
            eye = self.eyes[maps[i[hidden], j]]
            far = np.linalg.norm(p[hidden] - eye, axis=1)
            way, left, hit = (p[hidden] - eye) / far[:, None], np.arange(len(hidden)), []
            for at in np.arange(.3, fusion.FAR, .03):                       # along each line of sight, as far as the first sure surface
                left = left[at < far[left] - .15]
                if not len(left):
                    break
                q = fusion.keys(eye[left] + way[left] * at, JUDGE)
                met = sure[np.minimum(np.searchsorted(sure, q), len(sure) - 1)] == q
                hit.append(left[met])
                left = left[~met]
            hidden = hidden[np.sort(np.concatenate(hit))] if hit else hidden[:0]
        out[mine[hidden]] = True
        return out

    def mesh(self):
        v, f, _ = self.s.mesh().get(self.world, (np.zeros((0, 3)), np.zeros((0, 3), int), None))
        if not len(f):
            return
        p, n = strewn(v, f, CELL ** 2 / 1.5)
        if self.place:
            near = self.place.near(self.own[0].points(p), Place.MARGIN)
            p, n = p[near], n[near]
        self.p, self.n = np.concatenate([self.p, p]), np.concatenate([self.n, n])
        self.kind = np.concatenate([self.kind, np.full(len(p), MESH, "u1")])


def strewn(v, f, each):
    """Points on the triangles of a mesh, about one on `each` square metres, and the way each looks. A triangle of a square metre or more is none of a phone's."""
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1)
    ok = (area > 1e-9) & (area < 2)
    a, b, c, n, area = a[ok], b[ok], c[ok], n[ok] / area[ok][:, None], area[ok] / 2
    many = np.ceil(area / each).astype(int).clip(1, 5000)
    if many.sum() > MESH_POINTS:
        raise Broken(f"the phone's mesh has more surface than a house: {area.sum():.0f} m2 in {len(area)} triangles")
    i = np.repeat(np.arange(len(a)), many)
    u, w = np.random.default_rng(0).random((2, len(i)))
    u, w = np.where(u + w > 1, 1 - u, u), np.where(u + w > 1, 1 - w, w)
    return a[i] + u[:, None] * (b - a)[i] + w[:, None] * (c - a)[i], n[i]


def around(p, size):
    """The cells of points and those that touch them."""
    return np.concatenate([np.unique(fusion.keys(p + np.array([a, b, c]) * size, size)) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1)])


# ---- where the walk went: floors, flights and parts

def near_best(z, step, least):
    """The lowest place in a list of heights that many of them share, or None."""
    if len(z) < least:
        return None
    h, e = np.histogram(z, np.arange(z.min() - step, z.max() + 2 * step, step))
    h = h[:-1] + h[1:]
    i = np.flatnonzero(h >= max(least, .25 * h.max()))
    return float(np.median(z[abs(z - e[i[0] + 1]) <= step])) if len(i) else None


def floor_along(c):
    """Height of the floor under each map's camera, as far as depth shows it. The phone goes up and down in the hand, so its own height says little."""
    if c.own:                                                           # by the cloud of the walls: it is there for all of the walk, also where a place is asked for
        frame, cloud, _ = c.own
        up = frame.points(cloud["p"][frame.ways(cloud["n"])[:, 2] > .9])
    else:
        up = c.q[(c.m[:, 2] > .9) & (c.kind == SURE)]                   # a shiny floor has unsure depth under it
        if len(up) < 500:
            up = c.q[c.m[:, 2] > .9]
    up = up[np.unique(np.floor(up / .05).astype(int), axis=0, return_index=True)[1]]
    order = np.argsort(up[:, 0])
    up = up[order]
    out = np.full(len(c.at), np.nan)
    for i, e in enumerate(c.at):
        a, b = np.searchsorted(up[:, 0], [e[0] - .5, e[0] + .5])
        q = up[a:b]
        q = q[(np.hypot(q[:, 0] - e[0], q[:, 1] - e[1]) < .5) & (q[:, 2] < e[2] - .35) & (q[:, 2] > e[2] - 2.2)]
        v = near_best(q[:, 2], .04, 12)
        if v is not None:
            out[i] = v
    ok = np.isfinite(out)
    if not ok.any():                                                    # nobody looked down: a phone is held about so high
        return np.full(len(out), c.q[:, 2].min() if len(c.q) else 0.)
    out = np.interp(c.t, c.t[ok], out[ok])
    wide = 4
    return np.array([np.median(out[max(0, i - wide): i + wide + 1]) for i in range(len(out))])


def grow(seed, free, most=10_000):
    """Labels spread into free cells, each to what is nearest by steps."""
    out = seed.copy()
    for _ in range(most):
        new = out.copy()
        for axis, by in ((0, 1), (0, -1), (1, 1), (1, -1)):
            moved = np.roll(out, by, axis)
            (moved[0 if by > 0 else -1] if axis == 0 else moved[:, 0 if by > 0 else -1])[...] = 0
            new = np.where((new == 0) & free, moved, new)
        if (new == out).all():
            break
        out = new
    return out


def wide(m, r):
    """The cells within r cells of one that is set."""
    out = m.copy()
    n = int(np.ceil(r))
    for a in range(-n, n + 1):
        for b in range(-n, n + 1):
            if 0 < a * a + b * b <= r * r:
                out[max(0, a):m.shape[0] + min(0, a), max(0, b):m.shape[1] + min(0, b)] |= m[max(0, -a):m.shape[0] + min(0, -a), max(0, -b):m.shape[1] + min(0, -b)]
    return out


def islands(m):
    """Connected cells get one number each, from 1."""
    ids = np.where(m, np.arange(1, m.size + 1).reshape(m.shape), 0)
    while True:
        new = ids
        for axis, by in ((0, 1), (0, -1), (1, 1), (1, -1)):
            moved = np.roll(new, by, axis)
            (moved[0 if by > 0 else -1] if axis == 0 else moved[:, 0 if by > 0 else -1])[...] = 0
            new = np.where(m, np.maximum(new, moved), 0)
        if (new == ids).all():
            u, back = np.unique(new, return_inverse=True)
            return back.reshape(m.shape) + (0 if u[0] == 0 else 1)
        ids = new


def flights(c):
    """Stretches of the walk over stairs: the floor rises or falls by more than half a metre without staying anywhere. As (first map, last map)."""
    f, t = c.floor, c.t
    moving = np.zeros(len(f), bool)
    for i in range(len(f)):
        j = np.flatnonzero(abs(t - t[i]) < 1.5)
        moving[i] = np.ptp(f[j]) > .25
    out = []
    for a, b in walls.runs(moving, 3):
        if abs(f[b] - f[a]) > .5:
            out.append((a, b))
    return out


def grid_max(a):
    """The largest of each cell and those around it."""
    for axis in (0, 1):
        b = np.moveaxis(a, axis, 0)
        a = np.moveaxis(np.maximum(b, np.maximum(np.r_[b[1:], b[-1:]], np.r_[b[:1], b[:-1]])), 0, axis)
    return a


class Group:
    """One storey of the walk, or one stair: parts whose ground and ceilings can share a picture. Grids are [x, y] in cells of PLAN."""

    def __init__(self, c, at, stairs):
        self.c, self.at, self.stairs, self.parts, self._over = c, np.array(at), stairs, [], None
        e = c.at[self.at]
        all_ = c.q if c.whole else c.own[0].points(c.own[1]["p"])
        self.low = np.maximum(e[:, :2].min(0) - 5.5, all_[:, :2].min(0) - .5)
        self.low = np.floor((self.low + INTO) / PLAN) * PLAN - INTO        # the same cells for a place as for the whole walk
        high = np.minimum(e[:, :2].max(0) + 5.5, all_[:, :2].max(0) + .5)
        self.n = np.ceil((high - self.low) / PLAN).astype(int) + 1
        self.floor = self.nearest(e, c.floor[self.at])

    def nearest(self, e, value):
        """For each cell the value of the nearest place of the walk."""
        x, y = (self.low[i] + (np.arange(self.n[i]) + .5) * PLAN for i in (0, 1))
        best, out = np.full(self.n, np.inf), np.zeros(self.n)
        near = np.unique(np.c_[np.round(e[:, :2] / .1), np.round(value / .05)], axis=0, return_index=True)[1]
        for i in near:
            d = (x[:, None] - e[i, 0]) ** 2 + (y[None] - e[i, 1]) ** 2
            less = d < best
            best[less], out[less] = d[less], value[i]
        return out

    def over(self):
        """How high each point is over the floor below it; without end where it is outside, or belongs to a storey above."""
        if self._over is None:
            c, cap = self.c, np.full(self.n, np.inf)
            for g in c.groups:
                if g is self:
                    continue
                x, y = np.nonzero(np.any([p.near for p in g.parts], axis=0))
                at = g.low + (np.c_[x, y] + .5) * PLAN
                a, b, ok = self.cell(at)
                a, b, high = a[ok], b[ok], g.floor[x, y][ok]
                above = high > self.floor[a, b] + 1.9
                np.minimum.at(cap, (a[above], b[above]), high[above] + .5)                  # the floor up there is known to about two steps
            cap = -grid_max(-cap)
            over = c.q[:, 2] - self.of(self.floor, c.q, np.inf)
            self._over = np.where(c.q[:, 2] < self.of(cap, c.q, np.inf), over, np.inf)
            self._over[~np.isfinite(over)] = np.inf
        return self._over

    def cell(self, xy):
        i = np.floor((xy[:, :2] - self.low) / PLAN).astype(int)
        return i[:, 0], i[:, 1], (i >= 0).all(1) & (i < self.n).all(1)

    def of(self, grid, xy, out):
        a, b, ok = self.cell(xy)
        v = np.full(len(xy), out, grid.dtype)
        v[ok] = grid[a[ok], b[ok]]
        return v

    def find_parts(self):
        return self.part_up(self.find_free())

    def find_free(self):
        """The cells that are free at head height: maps looked through them, and next to nothing stands there."""
        c = self.c
        count = np.zeros(self.n, np.int32)
        for i in self.at[:: -(-len(self.at) // 700)]:
            m = c.maps[i]
            if m is None:
                continue
            ray, z = rays(m.cam, m.mm / 1000.)
            ray = ray @ c.frame.R.T
            k = np.arange(.05, fusion.FAR, PLAN)
            j, u = np.nonzero(k[None] < z[:, None] - .1)
            p = c.at[i] + ray[j] * k[u][:, None]
            a, b, ok = self.cell(p)
            a, b, p = a[ok], b[ok], p[ok]
            h = p[:, 2] - self.floor[a, b]
            ok = (h > .9) & (h < 1.9)
            count[tuple(np.unique(np.stack([a[ok], b[ok]]), axis=1))] += 1
        a, b, ok = self.cell(c.q)
        h = np.where(ok, c.q[:, 2] - self.floor[a * ok, b * ok], -1)
        ok &= (h > .9) & (h < 1.9) & (abs(c.m[:, 2]) < .3)
        rows = np.unique(np.stack([a[ok], b[ok], (h[ok] / .1).astype(int)]), axis=1)
        full = np.zeros(self.n, int)
        np.add.at(full, (rows[0], rows[1]), 1)
        return (count >= (2 if c.stream else 1)) & (full < 5)

    def part_up(self, free):
        """Free space, parted where it gets as narrow as a door. A part that nobody stood in is no part."""
        c = self.c
        e = c.at[self.at]
        reach = self.mark(e, 1.1 if self.stairs else 3.2)                # what is seen through doors and windows from farther is another place
        free = (free | self.mark(e, .15)) & reach
        if self.stairs:
            seed = np.where(free & self.mark(e, .2), 1, 0)
        else:
            core = ~wide(~free, .42 / PLAN)
            seed = islands(core)
            stood = np.bincount(self.of(seed, e, 0), minlength=seed.max() + 1)
            size = np.bincount(seed.ravel())
            good = [i for i in range(1, len(size)) if stood[i] and size[i] * PLAN ** 2 > .15]
            seed = np.where(np.isin(seed, good), seed, 0)
            if not good:
                seed = np.where(free & self.mark(e, .3), 1, 0)
        areas = grow(seed, free & (wide(seed > 0, (1.2 if self.stairs else .7) / PLAN) | self.mark(e, .9)))     # what is seen through a doorway is a narrow fan: cut off, unless somebody went there
        self.free = free
        near = grow(areas, wide(areas > 0, .55 / PLAN), int(.6 / PLAN) * 2)
        mine = np.ones(self.n, bool)
        if c.place:
            x, y = (self.low[i] + (np.arange(self.n[i]) + .5) * PLAN for i in (0, 1))
            mine = np.hypot(x[:, None] - c.place.at[0], y[None] - c.place.at[1]) < c.place.r
        for i in np.unique(areas[(areas > 0) & mine]):
            self.parts.append(Part(self, areas == i, near == i, mine))
        self.parts.sort(key=lambda p: p.when[0][0] if p.when else 1e9)
        return self

    def mark(self, e, r):
        x, y = (self.low[i] + (np.arange(self.n[i]) + .5) * PLAN for i in (0, 1))
        out = np.zeros(self.n, bool)
        for q in np.unique(np.round(e[:, :2] / .1), axis=0) * .1:
            out |= (x[:, None] - q[0]) ** 2 + (y[None] - q[1]) ** 2 < r * r
        return out


class Part:
    """A room, as far as the walk shows it, or a stair. Of a place, what lies in it: `whole` goes on where that ends."""

    def __init__(self, g, area, near, mine):
        self.g, self.whole, self.area, self.near = g, area, area & mine, near & mine
        c = g.c
        inside = g.of(self.area, c.at[g.at], False)
        self.maps = g.at[inside]
        self.when = [(float(c.t[self.maps[a]]), float(c.t[self.maps[b]])) for a, b in pairs(c.t[self.maps])]
        self.level = float(np.median(c.floor[self.maps])) if len(self.maps) else float(np.median(g.floor[self.area]))
        self.square = float(self.area.sum() * PLAN ** 2)


def pairs(t, gap=6.):
    """First and last of each stretch of times without a longer gap."""
    if not len(t):
        return []
    cut = np.flatnonzero(np.diff(t) > gap)
    return list(zip(np.r_[0, cut + 1], np.r_[cut, len(t) - 1]))


def frame_of(c):
    """Turns the cloud into the plan's axes, and gives the level floors that the walls have there."""
    flat = c.kind == SURE if (c.kind == SURE).sum() > 5000 else np.ones(len(c.p), bool)
    try:                                                                # the same axes and the same zero as the plan of the walls
        c.own = c.own or walls.own(c.s, c.world, say=lambda *_: None)
        c.frame, _, floors = c.own
        c.same = True
    except SystemExit:                                                  # hardly any sure depth, or no floor in it
        c.frame, floors, c.same = walls.Frame(walls.heading(c.p[flat], c.n[flat]), 0.), [], False
    c.q, c.m, c.at = c.frame.points(c.p), c.frame.ways(c.n), c.frame.points(c.eyes)
    c.floor = floor_along(c)
    if not c.same:
        c.frame.low = np.array([*c.q[:, :2].min(0), np.percentile(c.floor, 2)])
        c.q, c.at, c.floor = c.q - c.frame.low, c.at - c.frame.low, c.floor - c.frame.low[2]
    return floors


def storeys(c, floors):
    """What each group of parts is made of: the numbers of its maps, and the flights of a stair or None. A floor that was not in view under the phone is put right in c.floor."""
    chains = []
    for a, b in flights(c):
        last = chains[-1] if chains else None
        if last and c.t[a] - c.t[last[-1][1]] < 12 and np.ptp(c.at[last[-1][1]:a + 1, :2], axis=0).max() < 2:
            last.append((a, b))                                             # a landing between two flights
        else:
            chains.append([(a, b)])
    groups, used = [], np.zeros(len(c.t), bool)
    for chain in chains:
        used[chain[0][0]: chain[-1][1] + 1] = True
    rest = np.flatnonzero(~used)
    levels = []
    for i in rest[np.argsort(c.floor[rest], kind="stable")]:                # heights with less than .3 m between them are one storey
        if levels and c.floor[i] - c.floor[levels[-1][-1]] < .3:
            levels[-1].append(i)
        else:
            levels.append([i])
    long = [l for l in levels if len(l) > .03 * len(rest) and (not c.stream or len(l) > 3 * RATE)]
    for l in levels:                                                        # for a moment the only level thing in view was a bed or a table
        if long and not any(l is k for k in long):
            min(long, key=lambda k: abs(c.floor[k[len(k) // 2]] - c.floor[l[len(l) // 2]])).extend(l)
    levels, small = long or levels, []
    for l in levels:                                                        # who sat among chairs and tables had no floor in view under the phone
        z = np.median(c.floor[l])
        under = [f for f, _ in floors if -.7 < f - z < .1]
        if under and z - max(under) > .1:
            c.floor[l] = np.where(abs(c.floor[l] - z) < .3, max(under), c.floor[l])
    for l in levels:
        e = c.at[l]
        if chains and len(np.unique(np.round(e[:, :2] / .5), axis=0)) < 5 and len(levels) > 1:
            small.append(l)                                                 # somebody stood at the end of the stairs
        else:
            groups.append((sorted(l), None))
    for chain in chains:
        at = set(range(chain[0][0], chain[-1][1] + 1))
        for l in small:
            if min(np.hypot(*(c.at[i, :2] - c.at[j, :2])) for i in l for j in (chain[0][0], chain[-1][1])) < 1.5:
                at |= set(l)
        groups.append((sorted(at), chain))
    return groups


def place_of(c):
    """Turns the cloud into the plan's axes and parts the walk: sets c.groups."""
    floors = frame_of(c)
    c.groups = [g.find_parts() for g in [Group(c, at, chain) for at, chain in storeys(c, floors)]]
    c.groups = sorted((g for g in c.groups if g.parts), key=lambda g: g.at[0])
    for i, p in enumerate((p for g in c.groups for p in g.parts), 1):
        p.number = i
    return c


# ---- how much of each part is covered

def best_of(g, mine, extra=()):
    """The best kind of depth in each cell (and bin, if `extra` gives one for each point): 0 sure, 1 unsure, 2 mesh, 9 nothing."""
    shape = (*g.n, *(n for _, n in extra))
    a, b, ok = g.cell(g.c.q[mine])
    k = [a, b]
    for v, n in extra:
        v = v[mine]
        ok &= (v >= 0) & (v < n)
        k.append(v)
    out = np.full(shape, 9, "u1")
    np.minimum.at(out, tuple(x[ok] for x in k), g.c.kind[mine][ok])
    return out


def least(a, by, axes=(0, 1)):
    """The best kind within `by` cells."""
    for axis in axes:
        rows = [a]
        for k in range(1, by + 1):
            for sign in (1, -1):
                m = np.roll(a, sign * k, axis)
                i = [slice(None)] * a.ndim
                i[axis] = slice(0, k) if sign > 0 else slice(-k, None)
                m[tuple(i)] = 9
                rows.append(m)
        a = np.minimum.reduce(rows)
    return a


def lumps(cells):
    """Cells that touch, as lists of their numbers. `cells` is an array of whole numbers, one row each."""
    at, left, out = {tuple(q): i for i, q in enumerate(cells.tolist())}, set(range(len(cells))), []
    steps = np.array(np.meshgrid(*[(-1, 0, 1)] * cells.shape[1])).reshape(cells.shape[1], -1).T.tolist() if len(cells) else []
    while left:
        todo, mine = [left.pop()], []
        while todo:
            i = todo.pop()
            mine.append(i)
            q = cells[i].tolist()
            for s in steps:
                j = at.get(tuple(a + b for a, b in zip(q, s)))
                if j in left:
                    left.remove(j)
                    todo.append(j)
        out.append(mine)
    return out


def facing(area):
    """[2, x, y]: the way out of an area at its edge, as one sees it from some steps away. Along a wall the edge has steps of a cell, here or there as the cells
    happen to lie: they look along the wall, and by this they count for nothing."""
    a = area.astype(float)
    for _ in range(6):
        for axis in (0, 1):
            a = (a + np.roll(a, 1, axis) + np.roll(a, -1, axis)) / 3
    out = -np.stack(np.gradient(a))
    return out / np.maximum(np.hypot(*out), 1e-9)


def cover(g):
    """Sets on each part of a group what sure depth, unsure depth, mesh and nothing covers, and the holes."""
    c = g.c
    over = g.over()
    ok = np.isfinite(over)
    step = .4 if g.stairs else .15
    ground = least(best_of(g, ok & (c.m[:, 2] > .7) & (abs(over) < step)), 1)
    things = least(best_of(g, ok & (c.m[:, 2] > .7) & (over >= step) & (over < 1.7)), 1) < 9
    up = ok & (c.m[:, 2] < -.5) & (over > 1.5)
    ceiling = least(best_of(g, up), 1)
    g.high = np.full(g.n, np.nan)                                       # how high the lowest thing overhead hangs, over the group's zero
    a, b, _ = g.cell(c.q[up])
    o = np.argsort(-c.q[up, 2])
    g.high[a[o], b[o]] = c.q[up, 2][o]
    bins = 60
    z = np.floor(over / PATCH).clip(-1, bins).astype(int)
    upright = least(best_of(g, ok & (abs(c.m[:, 2]) < .6), [(z, bins)]), 1, (0, 1, 2))
    for p in g.parts:
        room = np.nanpercentile((g.high - g.floor)[p.area], 60) if np.isfinite(g.high[p.area]).any() else 2.4
        p.height = float(np.nanmedian((g.high - g.floor)[p.area])) if np.isfinite(g.high[p.area]).mean() > .15 else None
        kinds, p.holes, p.cover = {}, [], {}
        x, y = np.nonzero(p.area)
        kinds["floor"] = np.c_[x, y, np.zeros(len(x), int)], np.where((ground[x, y] == 9) & things[x, y], 8, ground[x, y]), None
        kinds["ceiling"] = np.c_[x, y, np.zeros(len(x), int)], ceiling[x, y], None
        rows, kind, side, parts, out = [], [], [], [], facing(p.whole)
        for k, (dx, dy) in enumerate(((1, 0), (-1, 0), (0, 1), (0, -1))):
            ok = (x + dx >= 0) & (y + dy >= 0) & (x + dx < g.n[0]) & (y + dy < g.n[1])
            ok[ok] = ~p.whole[x[ok] + dx, y[ok] + dy]
            ex, ey = x[ok], y[ok]
            best = np.full((len(ex), bins), 9, "u1")
            through = np.zeros(len(ex), int)
            for far in range(0, int(.5 / PLAN) + 1):
                u, v = np.clip(ex + dx * far, 0, g.n[0] - 1), np.clip(ey + dy * far, 0, g.n[1] - 1)
                best = np.minimum(best, upright[u, v])
                through += g.free[u, v] & ~p.whole[u, v]
            top = g.high[ex, ey] - g.floor[ex, ey]
            top = np.where(np.isfinite(top), top, room).clip(1.8, bins * PATCH)
            h = np.arange(bins) + .5
            inside = h[None] * PATCH < top[:, None] - .1
            best = np.where((best == 9) & (through >= 3)[:, None] & (h[None] * PATCH < 2.2), 7, best)
            i, j = np.nonzero(inside)
            rows.append(np.c_[ex[i], ey[i], j]); kind.append(best[i, j]); side.append(np.full(len(i), k))
            parts.append((dx * out[0] + dy * out[1])[ex[i], ey[i]].clip(0))
        kinds["walls"] = np.concatenate(rows), np.concatenate(kind), np.concatenate(side)
        for what, (at, k, side) in kinds.items():
            size = PLAN * PLAN * np.ones(len(k)) if side is None else PLAN * PATCH * np.concatenate(parts)      # square metres of each
            n = max(size.sum(), 1e-9)
            p.cover[what] = {"square_m": float(size.sum()), **{name: float(size[k == v].sum() / n) for name, v in (("sure", 0), ("unsure", 1), ("mesh", 2), ("open", 7), ("covered", 8), ("nothing", 9))}}
            for v, name in ((9, "nothing"), (1, "only unsure depth"), (2, "only the mesh")):
                mine, each = at[k == v], size[k == v]
                for l in lumps(mine):
                    if each[l].sum() < .2:                              # nothing but steps of the edge, or small
                        continue
                    q = mine[l]
                    lo, hi = g.low + q[:, :2].min(0) * PLAN, g.low + (q[:, :2].max(0) + 1) * PLAN
                    hole = {"in": what, "covered_by": name, "square_m": len(l) * PLAN * (PLAN if side is None else PATCH), "middle": [*(g.low + (q[len(l) // 2 if side is not None else np.argmin(((q[:, :2] - q[:, :2].mean(0)) ** 2).sum(1)), :2] + .5) * PLAN)], "x": [lo[0], hi[0]], "y": [lo[1], hi[1]]}
                    if side is not None:
                        hole["above_floor"] = [q[:, 2].min() * PATCH, (q[:, 2].max() + 1) * PATCH]
                        hole["side"] = ("right", "left", "top", "bottom")[np.bincount(side[k == v][l]).argmax()]
                    if c.place and not c.place.near(g.low + (q[:, :2] + .5) * PLAN, -1.5 * PLAN).all():
                        hole["goes_on"] = True                          # outside of the place
                    p.holes.append(hole)
        p.holes.sort(key=lambda h: (h["covered_by"] != "nothing", -h["square_m"]))


# ---- where to cut

def cuts_of(p):
    """Lines that show the part from floor to ceiling: each (axis that it runs along, place on the other axis, from, to). One along and one across, and more while a wing is not shown."""
    g = p.g
    if g.stairs:
        out = []
        for a, b in g.stairs:
            e = g.c.at[a:b + 1, :2]
            k = int(np.argmax(np.ptp(np.percentile(e, [10, 90], axis=0), axis=0)))
            mid = float(np.median(e[:, 1 - k]))
            i = int((mid - g.low[1 - k]) / PLAN)
            line = p.near[:, i] if k == 0 else p.near[i]
            at = int((np.median(e[:, k]) - g.low[k]) / PLAN)
            lo, hi = next(((u, v) for u, v in walls.runs(line, 3) if u <= at <= v), (at, at))
            out.append((k, mid, g.low[k] + lo * PLAN, g.low[k] + (hi + 1) * PLAN))
            mid = float(np.median(e[:, k]))
            i, at = int((mid - g.low[k]) / PLAN), int((np.median(e[:, 1 - k]) - g.low[1 - k]) / PLAN)
            line = p.near[i] if k == 0 else p.near[:, i]
            lo, hi = next(((u, v) for u, v in walls.runs(line, 3) if u <= at <= v), (at, at))
            out.append((1 - k, mid, g.low[1 - k] + lo * PLAN, g.low[1 - k] + (hi + 1) * PLAN))
        return out
    left, out = p.area.copy(), []
    while len(out) < 5:
        best = None
        for k in (0, 1):
            if len(out) == 1 and k == out[0][0]:
                continue                                                # the second one goes across the first
            m, l = (p.area, left) if k == 0 else (p.area.T, left.T)
            for j in np.flatnonzero(m.any(0)):
                lo, hi = max(walls.runs(m[:, j], 3), key=lambda r: r[1] - r[0])
                band = l[lo:hi + 1, max(0, j - int(1.2 / PLAN)): j + int(1.2 / PLAN) + 1]
                middle = min(m[lo:hi + 1, :j].sum(), m[lo:hi + 1, j:].sum())
                score = band.sum() + .5 * middle + .3 * (hi - lo) / PLAN
                if best is None or score > best[0]:
                    best = score, band.sum(), k, j, lo, hi
        if best is None or len(out) >= 2 and best[1] < max(.12 * p.area.sum(), 1. / PLAN ** 2):
            break
        _, _, k, j, lo, hi = best
        (left if k == 0 else left.T)[lo:hi + 1, max(0, j - int(1.2 / PLAN)): j + int(1.2 / PLAN) + 1] = False
        out.append((k, float(g.low[1 - k] + (j + .5) * PLAN), float(g.low[k] + lo * PLAN - .5), float(g.low[k] + (hi + 1) * PLAN + .5)))
    return out


# ---- pictures

def font(size):
    try:
        return ImageFont.load_default(size)
    except (TypeError, OSError):                                        # a pillow without FreeType
        return ImageFont.load_default()


def feet(m):
    i = round(m / .0254)
    return f"{'-' * (i < 0)}{abs(i) // 12}'{abs(i) % 12}\""


def in_feet(v, name=""):
    """What depth.json holds, with all lengths and areas in feet: the drawing itself goes by metres."""
    if isinstance(v, dict):
        return {k.replace("square_m", "square_ft"): in_feet(w, k) for k, w in v.items()}
    if isinstance(v, (list, tuple)):
        return [in_feet(w, name) for w in v]
    if name.endswith("square_m"):
        return v * FT ** 2
    return v * FT if name in ("x", "y", "middle", "above_floor", "floor", "ceiling_over_floor", "from", "to") and isinstance(v, (int, float, np.number)) else v


def say_at(d, xy, words, size=15, ink=(20, 20, 20), anchor="la", halo=2):
    f = font(size)
    try:
        d.text(xy, words, fill=ink, font=f, anchor=anchor, stroke_width=halo, stroke_fill="white")
    except ValueError:
        d.text(xy, words, fill=ink)


def ramp(v, stops):
    v = np.clip(v, 0, 1) * (len(stops) - 1)
    i = np.minimum(v.astype(int), len(stops) - 2)
    s = np.array(stops, float)
    return s[i] + (s[i + 1] - s[i]) * (v - i)[..., None]


HIGH = {SURE: [(45, 15, 95), (40, 75, 160), (20, 135, 165), (60, 185, 120), (190, 225, 90)], UNSURE: [(120, 45, 5), (215, 95, 15), (250, 165, 60), (255, 220, 160)],
        MESH: [(80, 35, 110), (140, 90, 175), (200, 165, 220), (235, 215, 245)]}


def splat(im, x, y, colour, r):
    """Points as squares of 2r+1 pixels; the last one lies on top."""
    if fusion.house_capture:
        return fusion.house_capture.splat(im, x, y, colour, r)
    h, w = im.shape[:2]
    for a in range(-r, r + 1):
        for b in range(-r, r + 1):
            u, v = x + a, y + b
            ok = (u >= 0) & (v >= 0) & (u < w) & (v < h)
            im[v[ok], u[ok]] = colour[ok]


class Plan:
    """One group from above: what stands between knee and head height, or the ceiling by its height."""

    def __init__(self, g, what):
        self.g, self.what = g, what
        near = np.any([p.near for p in g.parts], axis=0)
        x, y = np.nonzero(near)
        self.lo, self.hi = g.low + [x.min() * PLAN, y.min() * PLAN], g.low + [(x.max() + 1) * PLAN, (y.max() + 1) * PLAN]
        self.near = near
        self.size = self.hi - self.lo
        self.name = f"{'stairs' if g.stairs else 'floor'} {g.number}: " + ("from above, knee to head height" if what == "above" else "ceiling, by its height over the lowest floor" if g.stairs else "ceiling, by its height over the floor")

    def draw(self, ppm, text=15):
        g, c = self.g, self.g.c
        w, h = pixels(self, ppm)
        im = np.full((h, w, 3), 255, "u1")
        px = lambda q: (((q[:, 0] - self.lo[0]) * ppm).astype(int), h - 1 - ((q[:, 1] - self.lo[1]) * ppm).astype(int))
        mine = g.of(self.near, c.q, False)
        over = g.over()
        r = max(0, int(np.ceil(ppm * CELL / 2)))
        zero = min(p.level for p in g.parts) if not g.stairs else float(c.floor[g.at].min())
        if self.what == "above":
            x, y = px(c.q)
            for kind in (MESH, UNSURE, SURE):                           # the floor, very light
                k = mine & (c.kind == kind) & (c.m[:, 2] > .7) & (over < KNEE) & (over > -.3)
                splat(im, x[k], y[k], np.broadcast_to(np.array(INK[kind]) * .12 + 255 * .88, (k.sum(), 3)), r)
            band = mine & (over > KNEE) & (over < HEAD)
            # The more of the height is full, the darker: walls stand out from what is only low.
            for kind in (MESH, UNSURE, SURE):
                k = band & (c.kind == kind)
                full = np.zeros((h, w, 13), bool)
                z = ((over[k] - KNEE) / .1).astype(int).clip(0, 12)
                for a in range(-r, r + 1):
                    for b in range(-r, r + 1):
                        u, v = x[k] + a, y[k] + b
                        ok = (u >= 0) & (v >= 0) & (u < w) & (v < h)
                        full[v[ok], u[ok], z[ok]] = True
                n = full.sum(2)
                s = (.3 + .7 * np.minimum(n / 8, 1))[..., None]
                im = np.where((n > 0)[..., None], np.array(INK[kind]) * s + 255 * (1 - s), im).astype("u1")
        else:
            k = mine & (c.m[:, 2] < -.5) & (over > 1.5) & np.isfinite(over)
            z = c.q[k, 2] - zero
            if k.sum() > 50:
                lo, hi = np.percentile(z, [1, 99])
                hi, lo = max(hi, lo + .3), lo
                x, y = px(c.q[k])
                o = np.argsort(-z, kind="stable")                       # the lowest is what one sees from below
                top, kinds = np.full((h, w), np.nan), np.full((h, w), 9, "u1")
                splat(top, x[o], y[o], z[o], r)
                splat(kinds, x[o], y[o], c.kind[k][o], r)
                top = smooth_heights(top, max(1, round(.03 * ppm)))
                gy, gx = np.gradient(top)
                light = np.clip(1 + .9 * np.nan_to_num(gx - gy) * ppm / 2, .55, 1.25)        # relief, lit from one side: steps and slopes show without reading a color
                line = np.zeros((h, w), bool)
                tenth = np.floor(np.nan_to_num(top, nan=-9) / .1 + .5)
                line[:, 1:] |= tenth[:, 1:] != tenth[:, :-1]
                line[1:] |= tenth[1:] != tenth[:-1]
                line &= np.isfinite(top) & (np.hypot(np.nan_to_num(gx), np.nan_to_num(gy)) * ppm > .06)
                for kind in (MESH, UNSURE, SURE):
                    s = (kinds == kind) & np.isfinite(top)
                    im[s] = np.clip(ramp((top[s] - lo) / (hi - lo), HIGH[kind]) * light[s][:, None], 0, 255)
                im[line] = im[line] * .45
                self.scale = lo, hi
            else:
                top, self.scale = np.full((h, w), np.nan), None
        out = Image.fromarray(im)
        d = ImageDraw.Draw(out)
        if self.what == "above":
            way = c.at[g.at]
            x, y = px(way)
            for i in range(len(x) - 1):
                if g.at[i + 1] - g.at[i] < 3 and c.stream:
                    d.line([x[i], y[i], x[i + 1], y[i + 1]], fill=(0, 150, 60), width=1)
            for a, b in zip(x, y):
                d.point([a, b], fill=(0, 150, 60))
        else:
            used = []
            for p in g.parts:
                for a, b in np.argwhere(p.near):
                    q = g.low + (np.array([a, b]) + .5) * PLAN
                    u, v = px(q[None])
                    u, v = int(u[0]), int(v[0])
                    s = max(2, int(.12 * ppm))
                    if min(u, v) < 30 or u > w - 30 or v > h - 14 or any(abs(u - m) < 3.6 * text and abs(v - n) < 2.6 * text for m, n in used):
                        continue
                    t = top[v - s:v + s + 1, u - s:u + s + 1]
                    if np.isfinite(t).mean() > .85 and np.ptp(t[np.isfinite(t)]) < .12:
                        used.append((u, v))
                        say_at(d, (u, v), f"{np.nanmedian(t) * FT:.1f}", text - 2, anchor="mm")
        for p in g.parts:
            for n, (k, at, lo, hi) in enumerate(p.cuts):
                a, b = np.array([[lo, at], [hi, at]]) if k == 0 else np.array([[at, lo], [at, hi]])
                (u, m), (v, n2) = (px(q[None]) for q in (a, b))
                u, v, m, n2 = int(u[0]), int(m[0]), int(v[0]), int(n2[0])
                if self.what == "above":
                    for i in range(0, 1000, 2):
                        s, e = i * 9 / max(abs(m - u) + abs(n2 - v), 1), (i + 1) * 9 / max(abs(m - u) + abs(n2 - v), 1)
                        if s > 1:
                            break
                        d.line([u + (m - u) * s, v + (n2 - v) * s, u + (m - u) * min(e, 1), v + (n2 - v) * min(e, 1)], fill=(200, 0, 90), width=1)
                    x_, y_ = np.clip(u, 8, w - 24), np.clip(v, 10, h - 10)
                    say_at(d, (x_, y_), p.letters[n], text, (200, 0, 90), "lm")
            if self.what == "above":
                a, b = np.nonzero(p.area)
                i = np.argmin((a - a.mean()) ** 2 + (b - b.mean()) ** 2)
                u, v = px((g.low + (np.array([[a[i], b[i]]]) + .5) * PLAN))
                say_at(d, (int(u[0]), int(v[0])), f"part {p.number}", text + 3, (0, 0, 0), "mm", 3)
            for i in p.holes:
                if i.get("number") and (i["in"] == "ceiling") == (self.what != "above"):
                    u, v = px(np.array([i["middle"]]))
                    u, v = int(np.clip(u[0], 10, w - 10)), int(np.clip(v[0], 10, h - 10))
                    s = text * .62
                    d.ellipse([u - s, v - s, u + s, v + s], outline=(210, 0, 0), width=2)
                    say_at(d, (u, v), str(i["number"]), text - 3, (210, 0, 0), "mm", 1)
        return framed(out, self, ppm, text)

    def legend(self, d, x, y, w, text):
        if self.what == "above" or not self.scale:
            return
        lo, hi = self.scale
        kinds = [k for k in (SURE, UNSURE, MESH) if (self.g.c.kind == k).any()]
        for j, k in enumerate(kinds):
            for i in range(w):
                d.line([x + i, y + 6 * j, x + i, y + 6 * j + 5], fill=tuple(ramp(np.array([i / w]), HIGH[k])[0].astype(int)))
        for i in range(0, 4):
            v = lo + (hi - lo) * i / 3
            say_at(d, (x + w * i / 3, y + 6 * len(kinds) + 2), feet(v), text - 4, anchor="la" if i == 0 else "ra" if i == 3 else "ma")


def smooth_heights(top, r):
    """Mean over a square of 2r+1, of what is there and within 6 cm of the middle: noise goes, steps stay."""
    total, n = np.zeros_like(top), np.zeros_like(top)
    for a in range(-r, r + 1, max(1, r // 2)):
        for b in range(-r, r + 1, max(1, r // 2)):
            m = np.roll(top, (a, b), (0, 1))
            ok = np.abs(m - top) < .06
            total[ok] += m[ok]; n[ok] += 1
    with np.errstate(invalid="ignore"):
        return total / np.where(n > 0, n, np.nan)


class Section:
    """A part cut open: what lies in the cut is dark, what one sees behind it is light."""
    THICK = .05

    def __init__(self, p, cut, way, letter):
        self.p, self.way = p, way                                       # which side of the cut one looks at: +1 or -1 along the other axis
        self.k, self.at, self.lo, self.hi = cut
        g, c = p.g, p.g.c
        self.right = (1 if self.k == 0 else -1) * way                   # so that nothing is mirrored
        off = (c.q[:, 1 - self.k] - self.at) * way
        u = c.q[:, self.k]
        over = g.over()
        top = np.nanmax(g.high[p.near]) if np.isfinite(g.high[p.near]).any() else p.level + 2.6
        i = np.flatnonzero((off > -self.THICK) & (u >= self.lo) & (u <= self.hi) & (c.q[:, 2] < top + .25))      # what costs more is asked of these alone
        ok = g.of(p.near, c.q[i], False) & (over[i] > -.6) & np.isfinite(over[i])
        if g.stairs:
            ok &= off[i] < 1.3
        self.i = i[ok]
        self.off, self.u = off[self.i], u[self.i]
        z = c.q[self.i, 2]
        self.z0, self.z1 = (float(z.min()) - .05, float(z.max()) + .05) if len(z) else (p.level, p.level + 2.5)
        self.size = np.array([self.hi - self.lo, self.z1 - self.z0])
        look = {(0, 1): "to the top", (0, -1): "to the bottom", (1, 1): "to the right", (1, -1): "to the left"}[self.k, way]
        self.name = f"{letter}, {look}"
        self.level = p.level

    def draw(self, ppm, text=15):
        c = self.p.g.c
        w, h = pixels(self, ppm)
        im = np.full((h, w, 3), 255, "u1")
        kind, n = c.kind[self.i], c.m[self.i]
        x = ((self.u - self.lo) * ppm).astype(int)
        x = x if self.right > 0 else w - 1 - x
        y = h - 1 - ((c.q[self.i, 2] - self.z0) * ppm).astype(int)
        r = max(0, int(np.ceil(ppm * CELL / 2)))
        o = np.argsort(-self.off)
        face = abs(n[:, 1 - self.k])                                    # square to the eye is light, level and sideways surfaces are darker
        tone = .20 + .22 * (1 - face) + .16 * (n[:, 2] < -.5) - .05 * np.clip(self.off / 4, 0, 1)
        ink = np.array([INK[i] for i in range(3)], float)[kind]
        soft = np.where((kind == UNSURE)[:, None], .25, 0)
        colour = (ink * (tone[:, None] + soft) + 255 * (1 - tone[:, None] - soft)).clip(0, 255)
        far = o[self.off[o] > self.THICK]
        splat(im, x[far], y[far], colour[far], r)
        for k in (MESH, UNSURE, SURE):
            cut = np.flatnonzero((self.off <= self.THICK) & (kind == k))
            splat(im, x[cut], y[cut], np.broadcast_to(np.array(INK[k]), (len(cut), 3)), max(1, r))
        out = Image.fromarray(im)
        d = ImageDraw.Draw(out)
        at = np.flatnonzero(self.off <= self.THICK)
        # Heights of what is overhead in the cut, over the lowest floor of the part
        zero = float(c.floor[self.p.g.at].min()) if self.p.g.stairs else self.level
        last = -99
        for px in range(int(1.5 * text), w - int(1.5 * text), 6):
            if px - last < 5 * text:
                continue
            near = at[(abs(x[at] - px) < .06 * ppm + 1) & (n[at, 2] < -.5) & (c.q[self.i[at], 2] > self.level + (1.5 if not self.p.g.stairs else .8))]
            if len(near) > 4:
                z = float(np.median(c.q[self.i[near], 2]))
                yy = h - 1 - (z - self.z0) * ppm
                say_at(d, (px, yy + 4), f"{(z - zero) * FT:.1f}", text - 3, anchor="ma")
                last = px
        return framed(out, self, ppm, text)

    def legend(self, *_):
        pass


def pixels(view, ppm):
    """Width and height of a view's own picture"""
    return np.maximum((view.size * ppm).astype(int), 40)


def margins(text):
    """above and below a view's picture"""
    return int(text * 1.7), int(text * 2.6)


def framed(im, view, ppm, text):
    """Title above, a scale below, and a thin frame with feet along it."""
    top, low = margins(text)
    out = Image.new("RGB", (im.width + 2, im.height + top + low), "white")
    d = ImageDraw.Draw(out)
    out.paste(im, (1, top))
    d.rectangle([0, top - 1, im.width + 1, top + im.height], outline=(150, 150, 150))
    words = view.name
    while d.textlength(words, font=font(text)) > im.width and len(words) > 12:
        words = words[:-2]
    say_at(d, (0, 1), words, text, halo=0)
    if isinstance(view, Plan):
        (x0, y0), (x1, y1) = view.lo, view.hi
        step = 5 if ppm > 25 else 10
        for v in range(int(np.ceil(x0 * FT / step)) * step, int(x1 * FT) + 1, step):
            p = 1 + (v / FT - x0) * ppm
            d.line([p, top, p, top + 5], fill=(90, 90, 90)); say_at(d, (p + 2, top + 1), str(v), text - 5, (90, 90, 90))
        for v in range(int(np.ceil(y0 * FT / step)) * step, int(y1 * FT) + 1, step):
            p = top + im.height - (v / FT - y0) * ppm
            d.line([1, p, 6, p], fill=(90, 90, 90)); say_at(d, (8, p), str(v), text - 5, (90, 90, 90), "lm")
    y = top + im.height + 5
    if isinstance(view, Plan) and view.what != "above":
        view.legend(d, 1, y, min(im.width - 2, 420), text)
    else:
        n = next((n for n in (5, 2) if im.width > n / FT * ppm * 1.2), 1)
        d.line([1, y + 4, 1 + n / FT * ppm, y + 4], fill="black", width=3)
        say_at(d, (n / FT * ppm + 8, y - 3), f"{n} ft", text - 3)
    return out


# ---- raw maps beside what the camera saw

def upright(im, T):
    up = T[1, :3]
    turn = (0 if up[1] >= 0 else 180) if abs(up[1]) >= abs(up[0]) else 90 if up[0] < 0 else 270
    return im.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}[turn]) if turn else im


def shows(c, m):
    """Whether a good part of what a map shows lies in the place"""
    way, far = rays(m.cam, m.mm / 1000.)
    return len(way) > 0 and c.place.near(c.frame.points(m.T[:3, 3] + way * far[:, None])).mean() > .3


def raw_sheet(c, many):
    """(picture, words) of depth maps spread over the walk, as the phone gave them: nothing filtered. In each stretch the one that shows the most, so no close-ups."""
    st, there = c.stream, np.flatnonzero([m is not None and (not c.place or shows(c, m)) for m in c.maps])
    chosen = []
    for a in np.array_split(there, max(1, min(many, len(there)))) if len(there) else []:
        a = [i for i in a if not st or c.rows[i].get("video") is not None] or list(a)
        far = [np.median(c.maps[i].mm[c.maps[i].mm > 0]) if (c.maps[i].mm > 0).any() else 0 for i in a[:: max(1, len(a) // 40)]]
        chosen.append(int(a[:: max(1, len(a) // 40)][int(np.argmax(far))]))
    shown = {}
    if st:
        try:
            for r, rgb in st.pictures([c.rows[i] for i in chosen if c.rows[i].get("video") is not None], 640):
                shown[r["t"]] = Image.fromarray(rgb)
        except OSError:
            c.s.problems.append("no ffmpeg: the sheet of raw depth has no pictures from the video")
    out = []
    for i in chosen:
        m, row = c.maps[i], c.rows[i]
        z, conf = st.depth(row) if st else row.depth()
        near, far = np.nanpercentile(z, [2, 98]) if np.isfinite(z).any() else (0, 1)
        v = np.nan_to_num((z - near) / max(far - near, .2), nan=1.).clip(0, 1)
        gy, gx = np.gradient(np.nan_to_num(z))
        light = np.clip(1 - 12 * (gx + gy) / np.nan_to_num(z, nan=1.).clip(.3), .7, 1.2)[..., None]
        im = np.where((conf >= 2)[..., None], ramp(v, [(205, 225, 245), (70, 120, 185), (15, 35, 80)]), ramp(v, [(255, 225, 175), (240, 140, 40), (130, 55, 5)])) * light
        im[~np.isfinite(z)] = 255
        deep = upright(Image.fromarray(im.clip(0, 255).astype("u1")), m.T)
        photo = shown.get(row["t"]) if st else row.photo((640, 480))
        photo = upright(photo, m.T) if photo else None
        part = next((p.number for g in c.groups for p in g.parts if i in set(p.maps.tolist())), None)
        out.append((photo, deep, f"{clock(c.t[i])}{f', part {part}' if part else ''}", f"{near * FT:.0f} to {far * FT:.0f} ft, {100 * (conf < 2).mean():.0f}% unsure"))
    return out


def clock(t):
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def draw_sheet(pairs, wide_, high, text):
    """The pairs in rows on a picture that is `wide_` wide, each `high` pixels high."""
    cells = []
    for photo, deep, words, more in pairs:
        w = round(deep.width * high / deep.height)
        im = Image.new("RGB", (2 * w + 3, high + int(text * 2.5)), "white")
        d = ImageDraw.Draw(im)
        if photo:
            im.paste(photo.resize((w, high)), (0, 0))
        else:
            say_at(d, (4, high // 2), "no picture", text)
        im.paste(deep.resize((w, high), Image.Resampling.NEAREST), (w + 2, 0))
        say_at(d, (0, high + 1), words, text, halo=0)
        say_at(d, (0, high + 1 + text * 1.1), more, text - 2, halo=0)
        cells.append(im)
    return flow(cells, wide_, 10)


def flow_rows(ims, width, gap):
    """Which of the pictures stand side by side, as rows, how high each row is, and all of them. Goes by width and height alone."""
    rows, x = [[]], 0
    for im in ims:
        if x and x + im.width > width:
            rows.append([])
            x = 0
        rows[-1].append(im)
        x += im.width + gap
    high = [max((i.height for i in r), default=0) for r in rows]
    return rows, high, max(1, sum(high) + gap * (len(rows) - 1))


def flow(ims, width, gap):
    """Pictures side by side, in as many rows as it takes."""
    rows, high, all_ = flow_rows(ims, width, gap)
    out = Image.new("RGB", (width, all_), "white")
    y = 0
    for r, h in zip(rows, high):
        x = 0
        for im in r:
            out.paste(im, (x, y))
            x += im.width + gap
        y += h + gap
    return out


# ---- words

def words_of(c):
    say = [f"What the depth of {c.s.info['id']} shows (world {c.world})" + (f" {c.place}. Parts, holes and sections are numbered for this place alone" if c.place else ""),
           f"{c.many()} depth maps {'of the recording' if c.stream else 'of photos, and the mesh that the phone made'}. Of their pixels {100 * c.share[2]:.0f}% are sure, {100 * c.share[1]:.0f}% medium and {100 * c.share[0]:.0f}% low: medium and low are called unsure here.",
           ("Feet, in the axes of the walk's own plan, as the walls have them" if c.same else "Feet, in axes of its own: too little sure depth to share those of the walls") + ". x to the right and y up in the pictures from above, z from the lowest floor. A part is what lies between places as narrow as a door, and is not always one room."]
    for g in c.groups:
        for p in g.parts:
            a, b = np.nonzero(p.area)
            lo, hi = (g.low + [a.min() * PLAN, b.min() * PLAN]) * FT, (g.low + [(a.max() + 1) * PLAN, (b.max() + 1) * PLAN]) * FT
            say += ["", f"part {p.number}{' (stairs)' if g.stairs else ''}: x {lo[0]:.1f} to {hi[0]:.1f}, y {lo[1]:.1f} to {hi[1]:.1f}, {p.square * FT ** 2:.0f} sq ft of free ground, " + (f"floor from z {c.floor[g.at].min() * FT:.2f} to {c.floor[g.at].max() * FT:.2f}, " if g.stairs else f"floor at z {p.level * FT + 0.:.2f}, ")
                    + (f"ceiling mostly {p.height * FT:.2f} ({feet(p.height)}) over it" if p.height and not g.stairs else "ceiling see pictures" if p.height else "hardly any ceiling seen")
                    + (f"; walked at {', '.join(f'{clock(u)}-{clock(v)}' for u, v in p.when[:6])}{' ...' if len(p.when) > 6 else ''}" if p.when else "; nobody stood in it") + f"; sections {', '.join(p.letters)}"]
            for what in ("floor", "walls", "ceiling"):
                k = p.cover[what]
                say.append(f"  {what:8}sure {100 * k['sure']:3.0f}%  only unsure {100 * k['unsure']:3.0f}%" + (f"  only mesh {100 * k['mesh']:3.0f}%" if (c.kind == MESH).any() else "")
                           + f"  nothing {100 * k['nothing']:3.0f}%" + (f"  under things {100 * k['covered']:.0f}%" if what == "floor" else f"  opening or glass {100 * k['open']:.0f}%" if what == "walls" else "") + f"  of {k['square_m'] * FT ** 2:.0f} sq ft")
            for h in in_feet(p.holes[:14]):
                say.append("  " + (f"hole {h['number']}: " if h.get("number") else "") + f"{h['covered_by']} on {h['square_ft']:.0f} sq ft of the {h['in'].rstrip('s') if h['in'] == 'walls' else h['in']}"
                           + (f" ({h['side']} side)" if h.get("side") else "") + f", x {h['x'][0]:.1f} to {h['x'][1]:.1f}, y {h['y'][0]:.1f} to {h['y'][1]:.1f}"
                           + (f", {h['above_floor'][0]:.1f} to {h['above_floor'][1]:.1f} over the floor" if "above_floor" in h else "") + (", and goes on outside" if h.get("goes_on") else ""))
            if len(p.holes) > 14:
                say.append(f"  and {len(p.holes) - 14} smaller places, in depth.json")
    others = [w["id"] for w in c.s.info.get("worlds") or [] if w["id"] != c.world]
    if others:
        say += ["", f"Not in here: world {', '.join(others)}. Its places do not fit on these; run depth for it too."]
    return "\n".join(say) + "\n"


def letter(i):
    return (letter(i // 26 - 1) if i >= 26 else "") + chr(65 + i % 26)


# ---- all of it

def overview(c, maps, sections, pairs, words, side=2000):
    """Everything on one picture. The scale is the largest at which it fits."""
    text = 15
    head = Image.new("RGB", (side - 30, 62), "white")
    d = ImageDraw.Draw(head)
    say_at(d, (0, 0), f"Depth of {c.s.info['id']}" + (f" {c.place}" if c.place else ""), 24, halo=0)
    x = 0
    for k in (SURE, UNSURE, MESH):
        if (c.kind == k).any() or k == UNSURE:
            d.rectangle([x, 36, x + 22, 54], fill=INK[k])
            t = {SURE: "depth the phone is sure of (blue to green)", UNSURE: "only depth it marks as unsure (orange)", MESH: "only its mesh (violet)"}[k]
            say_at(d, (x + 28, 35), t, 16, halo=0)
            x += 50 + d.textlength(t, font=font(16))
    say_at(d, (x, 35), "white: nothing seen.  Red numbers: holes, in depth.txt.  Sections: the cut is dark, what lies behind it light", 16, halo=0)
    body = draw_sheet(pairs, side - 30, 175, text)
    lines = words.split("\n")
    keep = [l for l in lines[4:] if l.strip() and not l.startswith("  hole") and not l.startswith("  only") and not l.startswith("  and") and not l.startswith("  nothing")]
    keep = [l.split("; walked")[0] if l.startswith("part") else l for l in keep][:28]
    note = Image.new("RGB", (640, 19 * len(keep) + 6), "white")
    d = ImageDraw.Draw(note)
    for i, l in enumerate(keep):
        say_at(d, (0, 19 * i), l.strip() if l.startswith("part") else "   " + l.strip(), 14, halo=0)
    note = note.crop((0, 0, min(int(max([d.textlength(l, font=font(14)) for l in keep] or [10])) + 20, 1000), note.height)) if keep else note
    if keep and note.width > 640:
        wide_note = Image.new("RGB", (note.width, note.height), "white")
        d = ImageDraw.Draw(wide_note)
        for i, l in enumerate(keep):
            say_at(d, (0, 19 * i), l.strip() if l.startswith("part") else "   " + l.strip(), 14, halo=0)
        note = wide_note
    room = side - 30 - head.height - body.height - 30
    # No larger than the page can hold, so that a place said to be huge is never drawn huge.
    sizes = np.maximum([v.size for v in maps + sections], .1)
    high = max(room, 200)
    hi = min(220., (side - 30) / sizes[:, 0].max(), high / sizes[:, 1].max(), ((side - 30) * high / sizes.prod(1).sum()) ** .5)
    lo, best = min(12., hi / 2), None
    views = maps + sections
    for _ in range(9):                                                  # by their sizes: they are drawn once, when the scale is known
        ppm = (lo + hi) / 2
        boxes = [types.SimpleNamespace(width=int(w) + 2, height=int(h) + sum(margins(text))) for w, h in (pixels(v, ppm) for v in views)] + [note]
        if max(b.width for b in boxes) <= side - 30 and flow_rows(boxes, side - 30, 14)[2] <= room:
            best = lo = ppm
        else:
            hi = ppm
    body_ = flow([v.draw(best or ppm, text) for v in views] + [note], side - 30, 14)
    if best is None:
        body_.thumbnail((side - 30, max(room, 200)))
    best = body_
    out = Image.new("RGB", (side, 15 + head.height + best.height + 14 + body.height + 12), "white")
    out.paste(head, (15, 12))
    out.paste(best, (15, 12 + head.height))
    out.paste(body, (15, 12 + head.height + best.height + 14))
    return out


def place_in(s, world, at=None, near=None):
    """(Place, what walls.own gives) for a photo and a distance, or for x, y and a distance; all in feet, x and y of the walls' plan"""
    own = walls.own(s, world, say=lambda *_: None)
    if at:
        photo, r = at
        near = (*(own[0].points(photo.cam.origin[None])[0, :2] * FT), r)
    return Place(*(v / FT for v in near)), own


def plan_to_world(frame):
    """From feet on the plan to metres of the capture, 4 x 4"""
    T = np.eye(4)
    T[:3, :3], T[:3, 3] = frame.R.T / FT, frame.R.T @ (frame.low + [0, 0, frame.floor])
    return T


def run(s, out, world=None, say=print, at=None, near=None):
    world = world or s.main_world()
    if world not in [w["id"] for w in s.info.get("worlds") or []]:
        raise SystemExit(f"the capture has no world {world!r}")
    os.makedirs(out, exist_ok=True)
    cloud = Cloud(s, world, say, *(place_in(s, world, at, near) if at or near else ()))
    say(".. finding the floors and the things")
    c = place_of(cloud)
    if not c.groups:
        raise SystemExit(f"the walk shows no free ground {c.place}" if c.place else "no place that somebody stood in can be made out of this depth")
    n, maps, sections, files = 0, [], [], []

    def keep(im, name):
        im.save(os.path.join(out, name))
        files.append(name)
    number = 0
    say(".. drawing the pictures")
    for i, g in enumerate(c.groups, 1):
        g.number = i
        cover(g)
        for p in g.parts:
            p.cuts = cuts_of(p)
            p.letters = [letter(n + j) for j in range(len(p.cuts))]
            n += len(p.cuts)
            for h in p.holes:
                if h["covered_by"] == "nothing" and h["square_m"] >= .5 and number < 60:
                    number += 1
                    h["number"] = number
        maps += [Plan(g, "above"), Plan(g, "ceiling")]
    for v in maps:
        ppm = checked.pixels(*v.size, min(220, 2600 / max(v.size)))
        keep(v.draw(ppm, 20), f"{'above' if v.what == 'above' else 'ceiling'}-{v.g.number}.png")
    for g in c.groups:
        for p in g.parts:
            for cut, l in zip(p.cuts, p.letters):
                both = [Section(p, cut, way, l) for way in (1, -1)]
                both = [v for v in both if len(v.i) > 50]
                if not both:
                    continue
                ims = [v.draw(min(220, 2400 / max(v.size)), 20) for v in both]
                keep(flow(ims, max(i.width for i in ims), 20), f"section-{l}.png")
                sections.append(max(both, key=lambda v: len(np.unique(np.floor(np.c_[v.u, c.q[v.i, 2]] / .05) @ [1e6, 1]))))
    pairs = raw_sheet(c, 8 if c.place else 20)
    keep(draw_sheet(pairs, 2400, 385, 18), "raw.png")
    words = words_of(c)
    few = pairs[:: max(1, -(-len(pairs) // 7))]
    keep(overview(c, maps, sections, few, words), "overview.png")
    open(os.path.join(out, "depth.txt"), "w").write(words)
    from roomcapture import plain
    to_world = plan_to_world(c.frame)
    told = plain(in_feet({"units": "feet", "capture": s.info["id"], "world": world, "maps": c.many(), "from": "recording" if c.stream else "photos and mesh", "confidence": dict(zip(("low", "medium", "high"), c.share)), "plan_to_world": to_world,
                     "parts": [{"part": p.number, "stairs": bool(g.stairs), "floor": p.level, "ceiling_over_floor": p.height, "free_ground_square_m": p.square, "walked": p.when, "picture": g.number,
                                "cover": p.cover, "holes": p.holes, "sections": [{"letter": l, "along": "xy"[k], "xy"[1 - k]: at, "from": lo, "to": hi} for l, (k, at, lo, hi) in zip(p.letters, p.cuts)]} for g in c.groups for p in g.parts],
                     "files": files}))
    if c.place:
        told["place"] = plain({"x": c.place.at[0] * FT, "y": c.place.at[1] * FT, "radius": c.place.r * FT})
    told["plan_to_world"] = to_world.round(6).tolist()                   # thousandths would be off by half an inch across a house
    json.dump(told, open(os.path.join(out, "depth.json"), "w"), indent=1)
    say(words)
    say(f"{os.path.join(out, 'depth.txt')} has the same text.")
    say(f"look at {os.path.join(out, 'overview.png')} first; larger: {', '.join(f for f in files if f != 'overview.png')}")
    return c
