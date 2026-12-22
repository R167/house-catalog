"""What differs between two house models, part by part: an old build and a new one.

usage: compare.py OLD.glb NEW.glb [--within FT]

How far: the farthest that any point of either surface is from the other's, in feet. Points are the corners and a sampling of 20 per square foot.
Exit 0: the same parts in the same places, each within --within (default .001)."""
import argparse
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import glb


def samples(tris, rng):
    area = np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1) / 2
    t = tris[rng.choice(len(tris), min(4000, int(area.sum() * 20) + 1), p=area / area.sum())]
    u, v = rng.random((2, len(t), 1))
    u, v = np.where(u + v > 1, 1 - u, u), np.where(u + v > 1, 1 - v, v)
    return np.vstack([np.unique(tris.reshape(-1, 3), axis=0), t[:, 0] + u * (t[:, 1] - t[:, 0]) + v * (t[:, 2] - t[:, 0])])


def apart(points, tris):
    """how far each point is from a surface"""
    a, ab, ac = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    n = np.cross(ab, ac)
    ok = (n ** 2).sum(1) > 1e-16
    a, ab, ac, n = a[ok], ab[ok], ac[ok], n[ok]
    nn, best = (n ** 2).sum(1), np.full(len(points), np.inf)
    for i in range(0, len(points), 500):
        p = points[i:i + 500, None] - a
        v, w = (np.cross(p, ac) * n).sum(-1) / nn, (np.cross(ab, p) * n).sum(-1) / nn
        flat = np.where((v >= 0) & (w >= 0) & (v + w <= 1), abs((p * n).sum(-1)) / np.sqrt(nn), np.inf)
        for q, e in ((p, ab), (p, ac), (p - ab, ac - ab)):
            k = np.clip((q * e).sum(-1) / (e ** 2).sum(1), 0, 1)
            flat = np.minimum(flat, np.linalg.norm(q - k[..., None] * e, axis=-1))
        best[i:i + 500] = flat.min(1)
    return best


def report(old, new, within=.001):
    """prints what differs between two files; gives whether anything does"""
    old, new = ({p["name"]: p for p in glb.read(f)} for f in (old, new))
    rng, rows = np.random.default_rng(0), []
    for n in sorted(old.keys() & new.keys()):
        p, q = old[n]["tris"], new[n]["tris"]
        far, at = 0., p[0, 0]
        if not np.array_equal(p, q):  # measuring takes long
            there, back = samples(p, rng), samples(q, rng)
            d, e = apart(there, q), apart(back, p)
            far, at = max(d.max(), e.max()), there[d.argmax()] if d.max() > e.max() else back[e.argmax()]
        rows.append((far, n, at, old[n]["chain"][1:-1] != new[n]["chain"][1:-1], bool(abs(old[n]["rgb"] - new[n]["rgb"]).max() > .005)))
    gone, more = sorted(old.keys() - new.keys()), sorted(new.keys() - old.keys())
    print("gone:", ", ".join(gone) or "none", "\nnew:", ", ".join(more) or "none")
    rows.sort(key=lambda r: -r[0])
    for far, n, at, moved, colored in rows:
        if far > within or moved or colored:
            print(f"{n}: {far:.4f} ft apart near {at.round(2).tolist()}", "in another place of the tree" * moved, "another color" * colored)
    same = sum(r[0] <= within and not r[3] and not r[4] for r in rows)
    print(f"{same} of {len(rows)} parts are the same within {within} ft")
    return bool(gone or more or same < len(rows))


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("old")
    a.add_argument("new")
    a.add_argument("--within", type=float, default=.001)
    a = a.parse_args()
    sys.exit(report(a.old, a.new, a.within))


if __name__ == "__main__":
    main()
