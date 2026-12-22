"""Floors that are not level, as an old deck. Used by `walls.py`, and by `roomcapture.py` for heights over the floor.

A floor counts as one surface where each place is as high as the places beside it, to within a step. If all of that lies on a slope, and not on two
heights with something between them, and it falls by more than a scan's own error, the floor is not level.

What is steeper than 1 in 20 is a ramp. It is cut out, so level floors at its two ends stay two level floors, and so do those with a step between.

A phone makes two errors that look like a slope. It can lose its own height by and by, while it is carried along: then each depth map by itself still
shows the floor level, as it is taken at once. So the maps are asked too. And it can have a wrong idea of what is upright: nothing in the walk shows that for
certain, so the fall has to be larger than any that came out on floors known to be level.

Metres here, z up. Points in the capture's own axes, y up, have to be turned first."""
import numpy as np

import fusion

CELL, FEW = .2, 8                           # a piece of floor, and the least points in it
FLAT, STEP = .02, .025                      # one height: how far its points may scatter, and the most between it and the next piece
RAMP = .05                                  # 1 in 20: steeper over a metre is a ramp, or a step that the depth has rounded off
LEAST, LONG = 1.5, 3.                       # m2 and m: smaller floors say nothing
ERROR, LEAN = .076, .01                     # What a scan makes of a level floor. In ten walks over floors known to be level, 10 to 28 ft long, the worst fall was 2.4 in, and past 13 ft none fell by more than 1 in 100. So: 3 in, or 1 in 100 where that is more
WORTH = .038                                # half of it: from here on it is said that the scan shows a slope, and that this is no more than its error
PLANE = .5                                  # how much of the unevenness may be left once the slope is taken off
THIRD = .65                                 # and how much of the fall may be within a third of the length: with more it is a flat ramp between two level floors
MAPS = .5                                   # the share of the slope that the maps have to show, each by itself
NEAR = .05                                  # what lies so close to the floor's height is the floor
APART = 1 / 1.0936                          # a yard between the heights that are written down


class Slope:
    """One floor that falls. at, z: its pieces and their heights. way: up the slope, on the plan. fall: from one end to the other, long: how far that is"""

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
        part = np.clip(((along - a) / max(self.long, 1e-12) * 12).astype(int), 0, 11)
        high = np.array([np.median(z[part == i]) if (part == i).any() else np.nan for i in range(12)])
        self.third = float(np.nanmax(high[4:] - high[:-4]) / max(self.fall, 1e-12)) if self.long else 0.
        self.ends = [at[along <= np.percentile(along, 5)].mean(0), at[along >= np.percentile(along, 95)].mean(0)]      # the lower, the higher
        self.middle = float(np.median(z))
        self._cells = {tuple(c): h for c, h in zip(np.floor(at / CELL).astype(int).tolist(), z)}

    @property
    def beyond(self):
        """Whether it falls by more than the scan's error, and all along, or nearly"""
        return self.fall > max(ERROR, LEAN * self.long) and self.rest < PLANE and self.third < THIRD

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
    return [s for s in found if s.fall > WORTH and s.long > LONG]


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
