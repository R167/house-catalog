"""A long walk put right by itself, where there is no model of the house: what the phone saw twice, with time between, has to lie in one place. Used by
`missed.py align --drift` without a model, and by walls.py, which says when walls lie double.

drift.py lays each few seconds of a walk on surfaces that are known. Here none are, so each few seconds are laid on what the others saw, all at once. That a walk
agrees with itself is less than that it is right: a slide that nothing seen again contradicts stays, and so does a turn or a length that is wrong all along.

Nothing here knows how a house should be: no wall is made square and no floor level. But surfaces that look the same way and lie nearer than FAR can be taken for one.
Seen together at some time, two such surfaces stay two, as do a wall that is a little crooked and a step. Seen one only early and the other only late, a cupboard and the wall behind it or two walls of
alike rooms, they may be drawn together, and the walk bent with them. So the moves can also bend a walk that was right."""
import numpy as np

import drift
from drift import EVERY

SLIDES = .04, .04, .016, np.radians(.15)    # what x, y, z (feet) and the turn change by from one move to the next. Less than in drift.py: nothing outside holds the walk, so a loose one bends to its noise
FAR, GAIN, ENOUGH = (.7, 1.5), .04, .9      # feet: how far apart one surface may lie. Farther only where less than ENOUGH agrees, and only for so much more
REACH = 1., .7, .5, .4, .3, .3, .25, .25, .2, .2
TIMES, STILL = 3, .002                      # rounds at each of them at most, and feet: a round that moves nothing by more is the last
MOST = 600                                  # moves: more than half an hour gets longer steps
CELL, FACES = .25, .7                       # feet: points of a few seconds in one such cell are one; and a wall is what leans less than this
BLOCK, APART = 12., 21.                     # seconds that are laid on together, and that have to lie between two looks at one surface for it to be seen again
HOLDS = .1, .1, .1, np.radians(1)          # a move is held where what was seen again says it at least this well by itself
NOISE, READINGS = .08, 60                   # feet, and how many readings a few seconds and a block give each other at most: a large bare wall is no surer than a small one
ON, WIDE = .15, 1.                          # feet: this near is the same surface, of what is found within this
SEEN, FEW = .1, 300                         # what share of the walls has to be seen again, and how many points, for a word about the walk
BETTER, BAD, DOUBLE = .1, .7, .7            # so much more has to agree for a walk to be moved; under BAD it is not put right, and under DOUBLE walls says so


class Walk:
    """The maps of drift.looks as points of each few seconds. i, b: the move before each, and how far to the next; eye, p, n: where it was seen from, itself, the way it looks"""

    def __init__(self, maps):
        T = np.array([m[0] for m in maps], float)
        if not (np.isfinite(T).all() and all(np.isfinite(v).all() for m in maps for v in m[1:])):
            raise SystemExit("the depth maps hold what is no number: no drift can be followed through that")
        long = float(np.ptp(T)) if len(T) else 0.
        self.n = min(MOST, max(2, int(np.ceil(long / EVERY)) + 1))
        self.at = np.linspace(T.min(), T.min() + max(long, 1e-3), self.n) if len(T) else np.arange(2.)
        self.step = self.at[1] - self.at[0]
        self.slides = np.array(SLIDES) * np.sqrt(self.step / EVERY)
        self.block, self.apart = max(1, round(BLOCK / self.step)), int(np.ceil(APART / self.step))
        i = np.clip(np.searchsorted(self.at, T, "right") - 1, 0, self.n - 2)
        rows = [np.zeros((0, 11))]
        for k in np.unique(i):
            some = np.flatnonzero(i == k)
            p, n = (np.concatenate([maps[j][c] for j in some]) for c in (2, 3))
            of = np.repeat(some, [len(maps[j][2]) for j in some])
            eye = np.array([maps[j][1] for j in some])[np.searchsorted(some, of)]
            axis = abs(n).argmax(1)
            _, cell, many = np.unique(np.c_[np.floor(p / CELL), 2 * axis + (n[np.arange(len(n)), axis] > 0)], axis=0, return_inverse=True, return_counts=True)
            both = np.c_[np.full(len(p), k), (T[of] - self.at[k]) / self.step, eye, p, n]
            mean = np.stack([np.bincount(cell.ravel(), v) for v in both.T], 1) / many[:, None]
            size = np.linalg.norm(mean[:, 8:], axis=1)
            mean[:, 8:] /= np.maximum(size, 1e-9)[:, None]
            rows.append(mean[(many > 1) & (size > .9)])                     # one point alone, or an edge, is no surface
        rows = np.concatenate(rows)
        self.i, self.b, self.eye, self.p, self.n_ = np.round(rows[:, 0]).astype(int), rows[:, 1], rows[:, 2:5], rows[:, 5:8], rows[:, 8:]
        self.wall = abs(self.n_[:, 2]) < FACES

    def moved(self, x):
        m = (1 - self.b)[:, None] * x[self.i] + self.b[:, None] * x[self.i + 1]
        c, s = np.cos(m[:, 3]), np.sin(m[:, 3])
        turn = lambda v: np.c_[v[:, 0] * c - v[:, 1] * s, v[:, 0] * s + v[:, 1] * c, v[:, 2]]
        return turn(self.p - self.eye) + self.eye + m[:, :3], turn(self.n_)

    def pairs(self, x, r):
        """Points a, and b of another time on the same surface, less than r apart across it; and by how much, with all points and ways where x puts them"""
        from scipy.spatial import cKDTree
        p, n = self.moved(x)
        A, B, E = [np.zeros(0, int)], [np.zeros(0, int)], [np.zeros(0)]
        for first in range(0, self.n - 1, self.block):
            on = np.flatnonzero((self.i >= first) & (self.i < first + self.block))
            if len(on) < 30:
                continue
            of = np.flatnonzero((self.i < first - self.apart) | (self.i >= first + self.block + self.apart))
            of = of[((p[of] > p[on].min(0) - r) & (p[of] < p[on].max(0) + r)).all(1)]
            d, j = cKDTree(np.c_[p[on], n[on] * 1.5]).query(np.c_[p[of], n[of] * 1.5], distance_upper_bound=r * 1.4, workers=-1)
            a, b = of[np.isfinite(d)], on[j[np.isfinite(d)]]
            e = np.einsum("ij,ij->i", p[a] - p[b], n[b])
            k = abs(e) < r
            A.append(a[k]); B.append(b[k]); E.append(e[k])
        return *map(np.concatenate, (A, B, E)), p, n

    def weights(self, a, b, r):
        """Of pairs: as many readings as count between a few seconds and a block, each as good as the noise"""
        _, of, many = np.unique(self.i[a] * self.n + self.i[b] // self.block, return_inverse=True, return_counts=True)
        return np.minimum(1, READINGS / many[of.ravel()]) / max(NOISE, r / 4) ** 2

    def laid(self, x, r, far):
        """The moves after one round: what lies less than r apart is drawn together"""
        a, b, e, p, n = self.pairs(x, r)
        size = 4 * self.n
        H, g = np.zeros((size, size)), np.zeros(size)
        w, way = self.weights(a, b, r) / (1 + (e / max(NOISE, r / 4)) ** 2) ** 2, n[b]

        def asks(k):
            at = (1 - self.b[k])[:, None] * x[self.i[k]] + self.b[k][:, None] * x[self.i[k] + 1]
            u = p[k] - self.eye[k] - at[:, :3]
            J = np.c_[way, u[:, 0] * way[:, 1] - u[:, 1] * way[:, 0]]
            return np.c_[J * (1 - self.b[k])[:, None], J * self.b[k][:, None]]
        J = np.c_[asks(a), -asks(b)]
        key = self.i[a] * self.n + self.i[b]
        order = np.argsort(key, kind="stable")
        key, J, w, e = key[order], J[order], w[order], e[order]
        ends = np.r_[np.flatnonzero(np.diff(key, prepend=-1)), len(key)]
        for low, high in zip(ends, ends[1:]):
            at = np.concatenate([np.arange(8) + 4 * int(q) for q in divmod(key[low], self.n)])
            Jw = J[low:high] * w[low:high, None]
            H[np.ix_(at, at)] += Jw.T @ J[low:high]
            g[at] -= Jw.T @ e[low:high]
        stiff = np.tile(1 / self.slides ** 2, self.n - 1)
        k, d = np.arange(size - 4), np.diff(x, axis=0).ravel()
        H[k, k] += stiff; H[k + 4, k + 4] += stiff; H[k, k + 4] -= stiff; H[k + 4, k] -= stiff
        g[:-4] += stiff * d; g[4:] -= stiff * d
        zero = np.tile(.01 / np.array([far, far, far, np.radians(5)]) ** 2, self.n)      # weakly: the walk as a whole stays where it is
        H[np.diag_indices(size)] += zero
        return x + np.linalg.solve(H, g - zero * x.ravel()).reshape(x.shape)

    def agrees(self, x):
        """Of what was seen again, the share that lies on it: of walls, and of floors and ceilings (nan where too little was). The share of the walls that was seen again. And that of the walls, for each few seconds"""
        a, _, e, _, _ = self.pairs(x, WIDE)
        wall, near = self.wall[a], abs(e) < ON
        share = lambda k: float(near[k].mean()) if k.sum() >= FEW else np.nan
        seen = np.bincount(self.i[a], wall, self.n - 1)
        with np.errstate(invalid="ignore"):
            each = np.where(seen >= 10, np.bincount(self.i[a], wall & near, self.n - 1) / seen, np.nan)
        return share(wall), share(~wall), len(np.unique(a[wall])) / max(1, self.wall.sum()), each

    def held(self, x):
        """How strongly each move is held by what was seen again: 4 x 4 for x, y, z and turn. Under 1 along a direction, it goes by its neighbours there"""
        a, b, _, p, n = self.pairs(x, REACH[-1])
        ways, way = drift.main_ways(n)
        v = drift.held_only(n[b], way[b], self.i[a], np.bincount(self.i, np.hypot(self.n_[:, 0], self.n_[:, 1]) > drift.ASKEW, self.n - 1), ways)
        u, w = p[a] - self.eye[a], self.weights(a, b, REACH[-1])
        J = np.c_[v, u[:, 0] * n[b, 1] - u[:, 1] * n[b, 0]]
        D = np.zeros((self.n, 4, 4))
        for at, part in ((self.i[a], 1 - self.b[a]), (self.i[a] + 1, self.b[a])):
            for r in range(4):
                for c in range(4):
                    D[:, r, c] += np.bincount(at, J[:, r] * J[:, c] * w * part ** 2, self.n)
        return D * np.array(HOLDS)[:, None] * HOLDS


def doubled(maps):
    """The share of the walls seen again that lies where it lay, or None where too little was seen again to say"""
    share, _, seen, _ = Walk(maps).agrees(np.zeros((MOST, 4)))
    return None if np.isnan(share) or seen < SEEN else share


def find(maps):
    """What drift.find gives, by the walk itself: the moves, seconds, share of the walls seen again that agree about then, before and after, and how each move is held.
    Then those shares of the whole walk, (walls, level) before and after, and why the moves are not to be used, or None"""
    walk = Walk(maps)
    nothing = np.zeros((walk.n, 4))
    *before, seen, each = walk.agrees(nothing)
    if np.isnan(before[0]) or seen < SEEN:
        return np.c_[walk.at, nothing], walk.at[:-1] + walk.step / 2, each, each, np.zeros((walk.n, 4, 4)), before, before, f"too few walls were seen again {APART:.0f} seconds later or more, so nothing says whether the walk slid"
    best = None
    for far in FAR:
        x = nothing
        for r in (far, far, *(r for r in REACH if r < far)):
            for _ in range(TIMES):
                x, was = walk.laid(x, r, far), x
                if abs(x - was).max() < STILL:
                    break
        got = walk.agrees(x)
        if best is None or got[0] > best[1][0] + GAIN:
            best = x, got
        if best[1][0] >= ENOUGH:
            break
    x, (*after, _, now) = best
    why = None
    if not max(np.nan_to_num(np.subtract(after, before))) >= BETTER:
        why = "NO DRIFT TO SPEAK OF, as far as what was seen twice can tell" if before[0] >= DOUBLE else "NOT PUT RIGHT: the walls lie double, and no moves were found that bring them together"
    elif after[0] < BAD:
        why = "NOT PUT RIGHT: with the best moves that were found, too much still lies double, so they may be worse than none"
    return np.c_[walk.at, x], walk.at[:-1] + walk.step / 2, each, now, walk.held(x), before, after, why
