"""Spots that two walks can know again, from their photos. Used by together.py.

The depth of a photo says how far a spot is and which way its surface looks. So each is cut out as if seen straight on, upright and at its true size, from wherever it was
taken, and what is left to compare is only what is on it. A spot that looks alike in two walks, and like nothing else in either, is a match. Many are chance: a door has the
same panels as the next. Matches count together, where one place of a walk on the other brings many of them, a foot or more from each other, onto their fellows.

Points are in feet, z up, in the frame of the walk; ways are the directions the surfaces look."""
import contextlib
import os
import zipfile

import numpy as np

import fusion

FT = 1 / .3048
SIZES = .006, .012, .03                     # metres between two samples of a spot: it is 16 of them wide and high, so 4, 8 and 19 inches
SIDE = 16
WIDE = 2000                                 # pixels, that a photo is made small to
FILM, SLOW = 1440, .5                       # the same for the video; and how fast the phone may turn, in rad/s, for a picture of it to be sharp
MOST, FAINT = 300, 1.5                      # spots of one size and level in a photo; the least that one stands out, of 255
ALIKE = .85                                 # the second best may be this much of the way off, else it could be either
APART = 1.                                  # feet: what is nearer is the same thing seen again


def spots(img, cam, m):
    """img: a grey photo, cam: its Camera, m: the depth Map taken with it. Points and ways in the axes of the capture, what each looks like, and its size"""
    import scipy.ndimage as nd
    p, n, _ = m.points()
    out, c, K = [], m.cam, cam.K.copy()
    if not len(p):
        return out
    x, y = np.rint(c.K[0, 2] - c.K[0, 0] * p[:, 0] / p[:, 2]).astype(int), np.rint(c.K[1, 2] + c.K[1, 1] * p[:, 1] / p[:, 2]).astype(int)
    far, way = np.full((c.h, c.w), np.nan, "f4"), np.full((c.h, c.w, 3), np.nan, "f4")
    far[y, x], way[y, x] = -p[:, 2], n @ m.T[:3, :3].T
    while min(img.shape) > 60:
        G = [nd.gaussian_filter(img, blur) for blur in (1.41, 2, 2.83, 4)]
        for i, blur in (1, 2.), (2, 2.83):
            e = abs(G[i + 1] - G[i - 1])
            y, x = np.nonzero((e == nd.maximum_filter(e, 7)) & (e > FAINT))
            v, u = np.rint((y - K[1, 2]) / K[1, 1] * c.K[1, 1] + c.K[1, 2]).astype(int), np.rint((x - K[0, 2]) / K[0, 0] * c.K[0, 0] + c.K[0, 2]).astype(int)
            ok = (u >= 0) & (v >= 0) & (u < c.w) & (v < c.h)
            x, y, z, k = x[ok], y[ok], far[v[ok], u[ok]], way[v[ok], u[ok]]
            for which, size in enumerate(SIZES):                            # where a sample of this size is about as large as what the blur leaves; floors and ceilings have no way up
                j = np.flatnonzero((abs(np.log2(size * K[0, 0] / z / blur)) <= .25) & (abs(k[:, 1]) < .5))
                j = j[np.argsort(-e[y[j], x[j]], kind="stable")[:MOST]]
                if len(j):
                    q, w, d = straight(G[i - 1], K, cam.T, x[j], y[j], z[j], k[j], size)
                    out.append((q, w, d, np.full(len(q), which)))
        img, K = G[1][::2, ::2], K / [[2], [2], [1]]
    return out


def straight(img, K, T, x, y, z, k, size):
    """Those of the pixels, z metres away on a surface that looks to k, that show more than an edge: point, way, and what is on it: the slopes of the light, 8 ways, in 4 x 4 fields"""
    import scipy.ndimage as nd
    p = np.c_[(x - K[0, 2]) / K[0, 0] * z, -(y - K[1, 2]) / K[1, 1] * z, -z] @ T[:3, :3].T + T[:3, 3]
    up = [0, 1., 0] - k[:, 1:2] * k
    up /= np.linalg.norm(up, axis=1, keepdims=True)
    t = (np.arange(SIDE + 2) - (SIDE + 1) / 2) * size
    c = (p[:, None, None] + np.cross(up, k)[:, None, None] * t[None, None, :, None] - up[:, None, None] * t[None, :, None, None] - T[:3, 3]) @ T[:3, :3]
    d = np.where(c[..., 2] < -.1, -c[..., 2], np.nan)
    X, Y = K[0, 0] * c[..., 0] / d + K[0, 2], -K[1, 1] * c[..., 1] / d + K[1, 2]
    ok = ((X > 1) & (X < img.shape[1] - 2) & (Y > 1) & (Y < img.shape[0] - 2)).all((1, 2))
    p, k = p[ok], k[ok]
    v = nd.map_coordinates(img, [Y[ok], X[ok]], order=1)
    gy, gx = v[:, 2:, 1:-1] - v[:, :-2, 1:-1], v[:, 1:-1, 2:] - v[:, 1:-1, :-2]
    a, b, d = (gx * gx).sum((1, 2)), (gx * gy).sum((1, 2)), (gy * gy).sum((1, 2))
    ok = a * d - b * b > .04 * (a + d) ** 2                                 # an edge alone looks the same all along itself
    p, k, gx, gy = p[ok], k[ok], gx[ok], gy[ok]
    j = np.arange(SIDE)
    fall = np.exp(-(j - (SIDE - 1) / 2) ** 2 / (SIDE ** 2 / 2))
    strong, turn = np.hypot(gx, gy) * fall[None, :, None] * fall, np.arctan2(gy, gx) / (np.pi / 4) % 8
    field = np.maximum(0, 1 - abs((j + .5) / 4 - .5 - np.arange(4)[:, None]))
    out = np.stack([np.einsum("nij,ai,bj->nab", strong * np.maximum(0, 1 - abs((turn - q + 4) % 8 - 4)), field, field) for q in range(8)], -1).reshape(len(p), 128)
    out = np.minimum(out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9), .2)
    return p, k, np.sqrt(out / np.maximum(out.sum(1, keepdims=True), 1e-9)).astype("f2").astype("f4")   # as fine as it is kept


class Sights:
    """The spots of a walk. p, n: where, and which way it looks. d: what is on it. size: which of SIZES.
    photo: which of its photos shows it, and after those which picture of the video. film: the second of each of these"""

    def __init__(self, parts=(), film=()):
        self.film = [float(t) for t in film]
        rows = [(*r, np.full(len(r[0]), i)) for i, part in enumerate(parts) for r in part]
        self.p, self.n, self.d, self.size, self.photo = (np.concatenate(v) for v in zip(*rows)) if rows else (np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 128), "f4"), np.zeros(0, int), np.zeros(0, int))
        self.p, self.n = (np.c_[v[:, 0], -v[:, 2], v[:, 1]] for v in (self.p * FT, self.n))


def of(stills, maps, frames=(), tell=lambda what: None):
    """The Sights of photos and the depth map of each. frames: (second, grey picture, its Camera, the depth map) of the video, which looks where no photo was taken.
    tell: is told before the first photo and each 20th, and may raise to end it"""
    from roomcapture import Camera
    parts = []
    for i, (t, m) in enumerate(zip(stills, maps)):
        if i % 20 == 0:
            tell(f"photo {i + 1} of {len(stills)}")
        im = t.photo(small=(WIDE, WIDE * 3 // 4)).convert("L")
        im = im.reduce(max(1, round(im.width / WIDE)))
        k, K = im.width / t.cam.w, t.cam.K.copy()
        K[:2] *= k
        K[:2, 2] += .5 * k - .5
        parts.append(spots(np.asarray(im, "f4"), Camera(K, t.cam.T, im.width, im.height), m) if t.row["turn_rps"] < fusion.TURNING else [])
    film = []
    for t, *f in frames:
        if len(film) % 20 == 0:
            tell(f"the video at second {t:.0f}")
        film.append(t)
        parts.append(spots(*f))
    return Sights(parts, film)


def frames(s, world):
    """What the video shows, a picture in 1.5 seconds: see `of`"""
    st, rows = fusion.stream_rows(s, world, rate=1 / 1.5)
    rows = [r for r in rows if r.get("turn", 0) < SLOW]
    maps = {m.t: m for m in st.maps(rows)}
    for r, rgb in st.pictures(rows, FILM):
        if r["t"] in maps:
            yield r["t"], rgb.astype("f4") @ np.array([.299, .587, .114], "f4"), st.camera(r, rgb.shape[1], rgb.shape[0]), maps[r["t"]]


KINDS = dict(p="f4", n="f4", d="f2", size="u1", photo="u2", film="f8")      # what is kept of them


def name_of(s, world):
    """The name of the file with the Sights of a walk"""
    return f"sights-{fusion.name_of(s, world, 'sights.py')}.npz"


def kept(s, world, make):
    """The Sights of a walk from the shared folder, or else what `make` gives, which is kept there"""
    name = name_of(s, world)
    for folder in fusion.folders(s):
        path = os.path.join(folder, name)
        with contextlib.suppress(OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            fusion.private(folder)
            with np.load(path, allow_pickle=False) as z:
                out = Sights()
                for k in KINDS:
                    setattr(out, k, z[k])
            n = len(out.p)
            if all(getattr(out, k).shape == shape for k, shape in dict(p=(n, 3), n=(n, 3), d=(n, 128), size=(n,), photo=(n,)).items()) and np.isfinite(out.p).all() and np.isfinite(out.n).all():
                fusion.used(path)
                out.d, out.size, out.photo = out.d.astype("f4"), out.size.astype(int), out.photo.astype(int)
                return out
    out = make()
    for folder in fusion.folders(s):
        path = os.path.join(folder, name)
        new = f"{path}.{os.getpid()}.new"
        with contextlib.suppress(OSError):
            fusion.private(folder)
            try:
                with os.fdopen(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "wb") as f:
                    np.savez(f, **{k: np.asarray(getattr(out, k), t) for k, t in KINDS.items()})
                os.replace(new, path)
            finally:
                with contextlib.suppress(OSError):
                    os.remove(new)
            break
    return out


def nearest(a, b, i, j):
    """For each spot j of b: the one of the spots i of a that looks most like it, and whether nothing else in a does"""
    out, sure, one = np.zeros(len(j), int), np.zeros(len(j), bool), np.arange(len(j))
    for c in range(0, len(j), 2000):
        s = b.d[j[c:c + 2000]] @ a.d[i].T
        k = np.argpartition(-s, 7, axis=1)[:, :8]
        v = np.take_along_axis(s, k, 1)
        o = np.argsort(-v, axis=1)
        k, v, r = np.take_along_axis(k, o, 1), np.take_along_axis(v, o, 1), one[:len(s)]
        other = np.linalg.norm(a.p[i[k]] - a.p[i[k[:, :1]]], axis=2) > APART
        second = np.where(other.any(1), v[r, other.argmax(1)], v[:, -1])
        out[c:c + 2000], sure[c:c + 2000] = k[:, 0], 1 - v[:, 0] < ALIKE ** 2 * (1 - second)
    return out, sure


def matches(a, b):
    """The spots of a and of b that look alike, and like nothing else: which of a, which of b"""
    I, J = [np.zeros(0, int)], [np.zeros(0, int)]
    for q in range(len(SIZES)):
        i, j = np.flatnonzero(a.size == q), np.flatnonzero(b.size == q)
        if min(len(i), len(j)) >= 8:
            (k, sure), (back, too) = nearest(a, b, i, j), nearest(b, a, j, i)
            x = np.flatnonzero(sure & too[k])
            x = x[np.linalg.norm(b.p[j[back[k[x]]]] - b.p[j[x]], axis=1) < APART / 3]
            I.append(i[k[x]])
            J.append(j[x])
    return np.concatenate(I), np.concatenate(J)
