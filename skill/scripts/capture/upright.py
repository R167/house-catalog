"""How far a whole scan leans: the phone's idea of what is upright, against the upright edges in its pictures. Used by `slope.py` and `walls.py`.

Edges of doors, windows, corners and posts are upright, some a little off this way and some that way, and a phone that was wrong by 1 in 100 has them all
off by as much. The way that the surfaces of walls look in the depth maps cannot be used for that: it changes with the slant at which a wall is seen. One wall of a
deck leaned 2 in 100 one way in the maps that see it from above, and 1 to 3 the other way in the rest. All walls together gave 1.1, where the edges in the photos,
and those in the video, gave .2 to .3.

Each picture is drawn anew on an upright plane before the camera. What is upright runs along its columns there, however the phone was held."""
import shutil

import numpy as np

import checked
import fusion

WIDE, MOST = 960, 60                        # pixels across a picture of the video, and how many are looked at
TALL, WEAK = 60, 4                          # rows that an edge goes on for, and the least step in brightness across it
OFF = .05                                   # what is further off is not meant to be upright
SPREAD = .006                               # how far edges are off that are
FEWEST, SURE = 100, .002                    # with fewer edges, or an answer less certain than this, nothing upright holds the scan


def drawn(grey, cam):
    """A picture on an upright plane: brightness by row and column, both the same step apart; ahead, right: the way of the plane; u, v: right and up at each column and row. None where the camera looks straight down"""
    h, w = grey.shape
    f = cam.K[0, 0]
    corners = np.stack([cam.ray(x, y) for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w / 2, h / 2))])
    ahead = (corners * [1, 0, 1]).sum(0)
    if np.linalg.norm(ahead) < .5:
        return None
    ahead /= np.linalg.norm(ahead)
    right = np.cross(ahead, [0, 1, 0])
    far = corners @ ahead
    seen = corners[far > .2] / far[far > .2][:, None]
    if len(seen) < 3:
        return None
    (u0, u1), (v0, v1) = ((v.min().clip(-1.2, 1.2), v.max().clip(-1.2, 1.2)) for v in (seen @ right, seen[:, 1]))
    f = checked.pixels(u1 - u0, v1 - v0, f, 4 * w * h)                      # whatever the lens is said to be
    u, v = np.arange(u0, u1, 1 / f), np.arange(v0, v1, 1 / f)
    if min(len(u), len(v)) < TALL:
        return None
    x, y, z = cam.project(cam.origin + ahead + u[None, :, None] * right + v[:, None, None] * np.array([0, 1., 0]))
    with np.errstate(invalid="ignore"):
        there = np.isfinite(z) & (x >= 0) & (x < w - 1) & (y >= 0) & (y < h - 1)
    x, y = np.where(there, x, 0), np.where(there, y, 0)
    i, j = x.astype(int), y.astype(int)
    a, b = x - i, y - j
    out = (grey[j, i] * (1 - a) + grey[j, i + 1] * a) * (1 - b) + (grey[j + 1, i] * (1 - a) + grey[j + 1, i + 1] * a) * b
    return np.where(there, out, np.nan), ahead, right, u, v


def lines(picture):
    """Lines that run nearly along the columns: row and column of the middle, columns to the right for each row, and rows long"""
    step = np.zeros_like(picture)
    step[:, 2:-2] = np.nan_to_num(picture[:, 4:] + 2 * picture[:, 3:-1] - 2 * picture[:, 1:-3] - picture[:, :-4]) / 8
    m = abs(step)
    top = np.zeros(m.shape, bool)
    top[:, 1:-1] = (m[:, 1:-1] > WEAK) & (m[:, 1:-1] >= m[:, :-2]) & (m[:, 1:-1] > m[:, 2:])
    rows, columns, of, count = [], [], [], 0
    last = np.zeros(0), np.zeros(0), np.zeros(0, int)
    for i in range(len(m)):
        j = np.flatnonzero(top[i])
        a, b, c = m[i, j - 1], m[i, j], m[i, j + 1]
        at, sign, mine = j + .5 * (a - c) / (a - 2 * b + c), np.sign(step[i, j]), np.full(len(j), -1)
        if len(last[0]) and len(j):                                         # it goes on from the row before, within a column, and with the same side bright
            k = np.clip(np.searchsorted(last[0], at), 1, max(1, len(last[0]) - 1))
            k = np.where(abs(last[0][k - 1] - at) <= abs(last[0][np.minimum(k, len(last[0]) - 1)] - at), k - 1, np.minimum(k, len(last[0]) - 1))
            on = np.flatnonzero((abs(last[0][k] - at) < .8) & (last[1][k] == sign))
            on = on[np.unique(k[on], return_index=True)[1]]
            mine[on] = last[2][k[on]]
        new = mine < 0
        mine[new] = count + np.arange(new.sum())
        count += new.sum()
        rows.append(np.full(len(j), float(i)))
        columns.append(at)
        of.append(mine)
        last = at, sign, mine
    r, c, of = (np.concatenate(v) for v in (rows, columns, of))
    keep = np.bincount(of, minlength=1)[of] >= TALL
    r, c, of = r[keep], c[keep], np.unique(of[keep], return_inverse=True)[1]
    n = np.bincount(of)
    mean = lambda v: np.bincount(of, v) / n
    row, column = mean(r), mean(c)
    dr, dc = r - row[of], c - column[of]
    lean = mean(dr * dc) / mean(dr * dr)
    straight = np.sqrt(mean((dc - lean[of] * dr) ** 2)) < .7
    return row[straight], column[straight], lean[straight], n[straight]


def edges(rgb, cam):
    """The upright edges of a picture: for each the way that the plane through it and the eye looks, and how long it is"""
    got = drawn(np.asarray(rgb, float).mean(2), cam)
    if got is None:
        return np.zeros((0, 4))
    picture, ahead, right, u, v = got
    row, column, lean, long = lines(picture)
    at = ahead + np.interp(column, np.arange(len(u)), u)[:, None] * right + np.interp(row, np.arange(len(v)), v)[:, None] * np.array([0, 1., 0])
    n = np.cross(at, lean[:, None] * right + [0, 1., 0])
    n /= np.linalg.norm(n, axis=1)[:, None]
    return np.c_[n, long][abs(n[:, 1]) < OFF]


def leans(found):
    """found: the edges of each picture. How far what is upright leans in the phone's axes, along x and z for each metre up, and how uncertain that is, as a 2 x 2 matrix. None where too little says so"""
    found = [e for e in found if len(e)]
    if len(found) < 5 or sum(map(len, found)) < FEWEST:
        return None

    def fit(e):
        A, w0, w = -e[:, [0, 2]], np.sqrt(e[:, 3]), 1.
        for _ in range(30):
            k = np.linalg.lstsq(A * (w * w0)[:, None], e[:, 1] * w * w0, rcond=1e-9)[0]
            w = 1 / (1 + ((e[:, 1] - A @ k) / SPREAD) ** 2)
        return k
    rng = np.random.default_rng(0)                                          # what comes out of other pictures of the same walk
    again = np.array([fit(np.concatenate([found[i] for i in rng.integers(0, len(found), len(found))])) for _ in range(20)])
    return fit(np.concatenate(found)), np.cov(again.T)


def scan(s, world):
    """`leans` of a walk, by the pictures of its video, or by its photos where it has none"""
    if any(n.startswith("video/") for n in s.names) and "frames.jsonl" in s.names and shutil.which("ffmpeg"):
        stream = fusion.Stream(s)
        rows = [r for r in stream.rows if r.get("video") is not None and r["world"] == world]
        rows = rows[::max(1, -(-len(rows) // MOST))]
        return leans([edges(rgb, stream.camera(r, rgb.shape[1], rgb.shape[0])) for r, rgb in stream.pictures(rows, WIDE)])
    pictures = (m.picture() for m in fusion.still_maps(s, world))
    return leans([edges(rgb, cam) for rgb, cam in pictures])
