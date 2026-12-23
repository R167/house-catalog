"""Floors that are not level, as an old deck. Used by `walls.py`, and by `roomcapture.py` for heights over the floor.

A floor counts as one surface where each place is as high as the places beside it, to within a step. If all of that lies on a slope, and it falls
by more than a scan's own error, the floor is not level. Where only a part of it is lower or higher than the rest, it sags or rises there.

What is steeper than 1 in 20 is a ramp. It is cut out, so level floors at its two ends stay two level floors, and so do those with a step between.

A phone makes two errors that look like a slope. It can lose its own height by and by, while it is carried along: then each depth map by itself still
shows the floor level, as it is taken at once. So the maps are asked too. And it can have a wrong idea of what is upright: `upright.py` measures
that by the upright edges in the pictures, and it is taken off before a floor is judged. Heights stay as the scan has them, as all else in it leans alike.

What `walls` found is kept beside the capture, for the commands that may not wait for it.

Metres here, z up. Points in the capture's own axes, y up, have to be turned first."""
import contextlib
import hashlib
import os
import zipfile

import numpy as np

import fusion
import upright

CELL, FEW = .2, 8                           # a piece of floor, and the least points in it
FLAT, STEP = .02, .025                      # one height: how far its points may scatter, and the most between it and the next piece
RAMP = .05                                  # 1 in 20: steeper over a metre is a ramp, or a step that the depth has rounded off
LEAST, LONG = 1.5, 3.                       # m2 and m: smaller floors say nothing
ERROR, LEAN = .076, .01                     # What a scan makes of a level floor. In ten walks over floors known to be level, 10 to 28 ft long, the worst fall was 2.4 in, and past 13 ft none fell by more than 1 in 100. So: 3 in, or 1 in 100 where that is more
WORTH = .038                                # half of it: from here on it is said that the scan shows a slope, and that this is no more than its error
PLANE = .5                                  # how much of the unevenness may be left once the slope is taken off
MAPS = .5                                   # the share of the slope that the maps have to show, each by itself
NEAR = .05                                  # what lies so close to the floor's height is the floor
AROUND, FEWMAPS = 3., 4                     # seconds before and after a photo, and how many depth maps of them say how high the floor is there
APART = 1 / 1.0936                          # a yard between the heights that are written down


class Slope:
    """One floor that falls. at, z: its pieces and their heights. way: up the slope, on the plan. fall: from one end to the other, long: how far that is.
    lean: how much of a metre for each metre the scan leans along the slope, or None if nothing upright says so. It is there once `judged`, and fall is then without it"""
    lean = None

    def __init__(self, at, z):
        self.at, self.z = at, z
        mid, w = at.mean(0), np.ones(len(z))
        A = np.c_[at - mid, w]
        for _ in range(20):                                                 # a rug or the foot of a cupboard counts for little
            k = np.linalg.lstsq(A * w[:, None], z * w, rcond=None)[0]
            off = z - A @ k
            w = 1 / np.sqrt(1 + (off / .02) ** 2)
        self.steep = float(np.hypot(*k[:2]))
        self.way = k[:2] / max(self.steep, 1e-12)
        along = at @ self.way
        a, b = np.percentile(along, [2, 98])
        self.long, self.fall = float(b - a), float(b - a) * self.steep
        self.rest = float(np.std(off) / max(np.std(z), 1e-12))
        self.ends = [at[along <= np.percentile(along, 5)].mean(0), at[along >= np.percentile(along, 95)].mean(0)]      # the lower, the higher
        self.middle = float(np.median(z))
        low, high = np.percentile(z, [2, 98])
        self.part = float(max(self.middle - low, high - self.middle))           # how far a part of it is off the rest
        self.wide = float(np.ptp(at, axis=0).max())                             # its own length, whichever way it falls
        self.down = bool(self.middle - low >= high - self.middle)
        self.there = at[z <= low if self.down else z >= high].mean(0)
        self._cells = {tuple(c): h for c, h in zip(np.floor(at / CELL).astype(int).tolist(), z)}

    @property
    def limit(self):
        """What a scan's own error may come to over its length"""
        return max(ERROR, LEAN * self.long)

    @property
    def beyond(self):
        """Whether it falls by more than the scan's error, as a whole"""
        return self.fall > self.limit and self.rest < PLANE

    @property
    def partly(self):
        """Whether only a part of it is off the rest, and by more than the scan's error"""
        return not self.beyond and self.part > max(ERROR, LEAN * self.wide)

    def judged(self, lean):
        """The same floor once the lean of the scan is off it: how `upright.leans` gives it, on the plan of this floor. Its heights are then those of a scan that stands upright"""
        if lean is None or np.sqrt(self.way @ lean[1] @ self.way) > upright.SURE:
            return self
        out = Slope(self.at, self.z + (self.at - self.at.mean(0)) @ lean[0])
        out.lean = float(lean[0] @ self.way)
        return out

    def under(self, at):
        """The floor's height at places of the plan, from the nearest pieces; and how far off the nearest one is"""
        at = np.asarray(at, float).reshape(-1, 2)
        z, far = np.zeros(len(at)), np.zeros(len(at))
        for i in range(0, len(at), 2000):
            d = np.linalg.norm(at[i:i + 2000, None] - self.at[None], axis=2)
            near = np.argpartition(d, min(8, len(self.z) - 1), 1)[:, :9]
            far[i:i + 2000] = d.min(1)
            z[i:i + 2000] = (self.z[near] + np.clip((at[i:i + 2000, None] - self.at[near]) @ self.way, -1, 1) * self.steep).mean(1)      # beside them the slope goes on, for a metre
        return z, far

    def on(self, p):
        """Which points are of this floor"""
        c = np.floor(p[:, :2] / CELL).astype(int)
        cells, i = np.unique(c, axis=0, return_inverse=True)
        z = np.array([self._cells.get(tuple(c), np.nan) for c in cells.tolist()])
        lost = np.flatnonzero(np.isnan(z))
        if len(lost):
            h, far = self.under((cells[lost] + .5) * CELL)
            z[lost] = np.where(far < 2 * CELL, h, np.nan)
        with np.errstate(invalid="ignore"):
            return abs(p[:, 2] - z[i.ravel()]) < NEAR

    def heights(self):
        """(x, y, z) of about one place in each square yard"""
        _, i = np.unique(np.floor(self.at / APART).astype(int), axis=0, return_inverse=True)
        i = i.ravel()
        n = np.bincount(i)
        return np.stack([np.bincount(i, v) / n for v in (*self.at.T, self.z)], 1)


def pieces(p, n):
    """Pieces of what is level: their middle on the plan, and height. Where one thing lies over another there are two of one place"""
    p = p[n[:, 2] > .95]
    if not len(p):
        return np.zeros((0, 2)), np.zeros(0)
    c = np.floor(p[:, :2] / CELL).astype(int)
    low = c.min(0)
    key = (c - low) @ [np.ptp(c[:, 1]) + 1, 1]
    o = np.lexsort((p[:, 2], key))
    key, z, c = key[o], p[o, 2].astype(float), c[o]
    first = np.r_[True, (np.diff(key) != 0) | (np.diff(z) > .03)]
    of = np.cumsum(first) - 1
    many = np.bincount(of)
    high = np.bincount(of, z) / many
    scatter = np.sqrt(np.bincount(of, (z - high[of]) ** 2) / many)
    good = (many >= FEW) & (scatter < FLAT)
    return (c[first][good] + .5) * CELL, high[good]


def together(at, z):
    """The number of the surface that each piece is of"""
    where, cells = {}, np.floor(at / CELL).astype(int).tolist()
    for i, c in enumerate(cells):
        where.setdefault(tuple(c), []).append(i)
    z, of, n = z.tolist(), np.full(len(z), -1), 0
    beside = [(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1) if a or b]
    for i in range(len(z)):
        if of[i] >= 0:
            continue
        of[i], todo = n, [i]
        while todo:
            k = todo.pop()
            x, y = cells[k]
            for a, b in beside:
                for j in where.get((x + a, y + b), ()):
                    if of[j] < 0 and abs(z[j] - z[k]) < STEP:
                        of[j] = n
                        todo.append(j)
        n += 1
    return of


def ramps(at, z):
    """Which pieces of one surface are where it is steep, over the metre around each"""
    c = np.floor(at / CELL).astype(int)
    c -= c.min(0) - 2
    grid = np.full(c.max(0) + 3, np.nan)
    grid[tuple(c.T)] = z
    d = np.array([(a, b) for a in range(-2, 3) for b in range(-2, 3)])
    h = np.stack([grid[tuple((c + v).T)] for v in d], 1)
    there = ~np.isnan(h)
    n, h = there.sum(1), np.nan_to_num(h)
    xy = d[None] * CELL * there[:, :, None]
    mid, level = xy.sum(1) / n[:, None], h.sum(1) / n
    xx = np.einsum("ijk,ijl->ikl", xy, xy) / n[:, None, None] - mid[:, :, None] * mid[:, None, :]
    xz = np.einsum("ijk,ij->ik", xy, h) / n[:, None] - mid * level[:, None]
    wide = np.linalg.det(xx) > (.8 * CELL ** 2) ** 2                         # a strip of one piece's width has no slope across
    out = np.zeros(len(z), bool)
    out[wide] = np.linalg.norm(np.linalg.solve(xx[wide], xz[wide][:, :, None])[:, :, 0], axis=1) > RAMP
    return out


def slopes(p, n):
    """The floors that a cloud shows with a fall worth a word, the largest first. Whether each is more than the scan's own error, `beyond` says"""
    at, z = pieces(p, n)
    keep = np.zeros(len(z), bool)
    of = together(at, z)
    large = lambda of: [np.flatnonzero(of == i) for i in np.argsort(-np.bincount(of), kind="stable") if (of == i).sum() * CELL ** 2 > LEAST] if len(of) else []
    for i in large(of):
        keep[i[~ramps(at[i], z[i])]] = True
    at, z = at[keep], z[keep]
    found = [Slope(at[i], z[i]) for i in large(together(at, z))]
    return [s for s in found if s.fall > WORTH and s.long > LONG or s.partly]


def thin(p, n):
    """Whether so few points lie on what is level that nobody can say how level it is"""
    p = p[n[:, 2] > .95]
    seen = len(np.unique(np.floor(p[:, :2] / CELL).astype(int), axis=0))
    return seen * CELL ** 2 > LEAST and len(np.unique(pieces(p, np.tile([0, 0, 1.], (len(p), 1)))[0], axis=0)) < seen / 2


def alone(looks, slope):
    """As `shown`, for a floor of which only a part is off the rest: the share of that which maps show, of those that have both in view"""
    both = wide = 0.
    for p, n in looks:
        p = p[n[:, 2] > .95]
        p = p[slope.on(p)] if len(p) else p
        if len(p) < 100:
            continue
        h = slope.under(p[:, :2])[0]
        if np.ptp(np.percentile(h, [5, 95])) < slope.part / 2:
            continue
        h = h - h.mean()
        both, wide = both + float((h * (p[:, 2] - p[:, 2].mean())).mean()), wide + float((h * h).mean())
    return both / wide if wide else None


def shown(looks, slope):
    """The share of the slope that depth maps show, each by itself, whatever height the phone thought it had; None where they show too little of the floor.
    looks: of each map its points, and the way each looks"""
    fall = wide = 0.
    for p, n in looks:
        p = p[n[:, 2] > .95]
        p = p[slope.on(p)] if len(p) else p
        if len(p) < 100:
            continue
        u = p[:, :2] @ slope.way
        u = u - u.mean()
        fall, wide = fall + float((u * (p[:, 2] - p[:, 2].mean())).mean()), wide + float((u * u).mean())
    return fall / wide / slope.steep if wide > 1 else None


def looks(s, world, points, ways, rate=2):
    """The depth maps of a walk for `shown`. points, ways: from the capture's axes to those of the slope"""
    has = "frames.jsonl" in s.names and "depth.bin" in s.names
    for m in fusion.stream_maps(s, world, rate=rate) if has else fusion.still_maps(s, world):
        p, n, _ = m.points()
        if len(p):
            yield points(p[::4] @ m.T[:3, :3].T + m.T[:3, 3]), ways(n[::4] @ m.T[:3, :3].T)


# ---- kept in the shared folder

def _name(s, world):
    return f"floors-{fusion.name_of(s, world, 'slope.py', 'upright.py', 'walls.py')}.npz"


def keep(s, world, floors):
    """Keeps the floors that are not level, also that there are none. floors: of each its pieces in the capture's axes, y up. Where that cannot be written it is not kept"""
    name = _name(s, world)
    for folder in fusion.folders(s):
        path = os.path.join(folder, name)
        new = f"{path}.{os.getpid()}.new"
        with contextlib.suppress(OSError):
            fusion.private(folder)
            try:
                with os.fdopen(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "wb") as f:
                    np.savez(f, many=len(floors), **{f"floor{i}": p for i, p in enumerate(floors)})
                os.replace(new, path)
            finally:
                with contextlib.suppress(OSError):
                    os.remove(new)
            return


def kept(s, world):
    """The floors that `walls` found not level, x and z of the capture as their plan; None where it has not looked"""
    name = _name(s, world)
    for folder in fusion.folders(s):
        path = os.path.join(folder, name)
        if not os.path.exists(path):
            continue
        try:
            fusion.private(folder)
            with np.load(path, allow_pickle=False) as z:
                found = [z[f"floor{i}"] for i in range(int(z["many"]))]
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            continue
        if all(p.ndim == 2 and p.shape[1] == 3 and len(p) > 2 and np.isfinite(p).all() for p in found):
            fusion.used(path)
            return [Slope(p[:, [0, 2]], p[:, 1]) for p in found]
    return None


def around(stream, world, t):
    """Pieces of what is level in the few depth maps nearest to a second: x and z of the capture, and height"""
    rows = sorted((r for r in stream.rows if r["world"] == world and r.get("depth") and abs(r["t"] - t) < AROUND), key=lambda r: abs(r["t"] - t))
    rows = sorted(rows[::max(1, len(rows) // FEWMAPS)][:FEWMAPS], key=lambda r: r["t"])
    P = [np.zeros((0, 6))]
    for m in stream.maps(rows):
        p, n, _ = m.points()
        P.append(np.c_[p[::4] @ m.T[:3, :3].T + m.T[:3, 3], n[::4] @ m.T[:3, :3].T])
    P = np.concatenate(P)
    return pieces(P[:, [0, 2, 1]], P[:, [3, 5, 4]])
