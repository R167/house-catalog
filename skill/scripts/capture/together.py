"""Several walks in one frame, by what they saw of the same rooms. Used by `missed.py join`; `missed.py align` takes from it what one walk says of another's place.

Two walks fit where the surfaces of both lie on each other. That alone is not enough: a closet fits a corner of any room. So each place is also asked
whether the cameras of one walk look straight through what the other saw, whether another place fits about as well, and whether the two walks saw enough of the
same surfaces to hold it both ways. What fails one of these is not placed: a walk in a wrong place spoils all that is laid on it.

Feet, z up. A walk's own frame has 0 where the phone began; place.Place takes it into the common one."""
import numpy as np

import fusion
import place as places

FT = 1 / .3048
MAPS, CAMERAS = 400, 120                    # depth maps of a walk whose points count, and whose cameras are asked; more say little new
FINE = .2                                   # feet: one point is kept in each cube of this size
CELL, BLUR, ROUND = .15, 1.5, 7             # feet, a cell of the picture of the walls; how far that is blurred, and how far apart two places are at least, in cells
BANDS = .5, 2.7, 4.9, 7.1                   # feet over the floor: low, middle, high. What stands at one height is not in what is empty at another
AIR = 1.                                    # what a foot of wall in the empty takes away, beside a foot of wall that lies on a wall
TRIES = 24                                  # places from the picture that are looked into
WIDE = 1.2, .8, .6, .4, .25, .2             # feet: how far a surface may be from its partner, from round to round
SETTLE = (.4,) * 10 + (.25,) * 5 + (.2,)    # and then until it stands still, or its place depends on where it began
# What makes a place certain. In a real house, walked room by room and then measured with a laser, the wrong places that were found either looked through 7 % and more
# or were held by 18 square feet at most. Most right ones had less than 3 % and 20 square feet or more. Some had up to 10 %, or were held by less: they are left out.
THROUGH = .03                               # the most of what walks say of each other that may be looking through walls: doors and things that were moved
HELD = 24.                                  # square feet, a piece of wall 3 ft wide and as high as a room, that hold a walk in the direction that has least
ALONE = 300                                 # seen points, below which there is nothing to judge
RIVAL = .5                                  # another place with this share of the points of the best makes both doubtful
STILL = 5e-4, 5e-5                          # feet and radians


def rot(p, turn):
    c, s = np.cos(turn), np.sin(turn)
    return np.c_[p[:, 0] * c - p[:, 1] * s, p[:, 0] * s + p[:, 1] * c, p[:, 2]]


def one_each(p, size):
    """The first point in each cube"""
    return np.sort(np.unique(fusion.keys(p, size), return_index=True)[1]) if len(p) else np.zeros(0, int)


class Walk:
    """maps: depth maps in the capture's axes. p, n: points of them in feet, z up, and the way each looks. floors: the heights of those it saw"""

    def __init__(self, name, id, world, maps, floors=()):
        self.name, self.id, self.world, self.maps = name, id, world, maps[::max(1, -(-len(maps) // CAMERAS))]
        own, P, N = places.Place(0, [0, 0, 0]), [np.zeros((0, 3))], [np.zeros((0, 3))]
        for m in maps[::max(1, -(-len(maps) // MAPS))]:
            p, n, _ = m.points()
            k = one_each(p, FINE / 2 / FT)
            P.append(own.points(p[k] @ m.T[:3, :3].T + m.T[:3, 3]))
            N.append(own.ways(n[k] @ m.T[:3, :3].T))
        p, n = np.concatenate(P), np.concatenate(N)
        k = one_each(p, FINE)
        self.p, self.n = p[k], n[k]
        A = [np.zeros((0, 3))]
        for m in self.maps:                                                # where it looked through: along a few hundred rays of each map, to half a foot before what stopped them
            v, u = np.nonzero(m.mm[3::6, 3::6])
            u, v = u * 6 + 3, v * 6 + 3
            z = m.mm[v, u] / 1000
            ray = np.c_[(u - m.cam.K[0, 2]) / m.cam.K[0, 0], (m.cam.K[1, 2] - v) / m.cam.K[1, 1], np.full(len(u), -1.)]
            d = np.arange(.3, fusion.FAR, .09)[:, None]
            i, j = np.nonzero(d < z - .15)
            q = ray[j] * d[i]
            q = q[one_each(q, .09)]
            A.append(own.points(q @ m.T[:3, :3].T + m.T[:3, 3]))
        a = np.concatenate(A)
        self.air = a[one_each(a, .3)]
        level = self.p[self.n[:, 2] > .95, 2]
        self.floors = [*floors] or [float(np.percentile(level, 5)) if len(level) else 0.]


def cloud(name, p, n):
    """A walk of which only the points are there, placed already: it can be looked at, but says nothing itself"""
    w = Walk(name, name, name, [])
    k = one_each(p, FINE)
    w.p, w.n = np.asarray(p[k], float), np.asarray(n[k], float)
    return w


def walk(s, name, rate=1.7):
    """The walk of a capture. rate: depth maps a second, of the recording if there is one"""
    world, maps = s.main_world(), []
    if s.stills:
        maps += fusion.still_maps(s, world)
    if "frames.jsonl" in s.names and "depth.bin" in s.names:
        maps += fusion.stream_maps(s, world, rate=rate)
    return Walk(name, str(s.info["id"]), str(world), sorted(maps, key=lambda m: m.t), [f.y * FT for f in s.floors(world)])


class Body:
    """Walks that keep their places to each other: those of one ARKit world, or those that are placed. at: the Place of each, in the frame of the body"""

    def __init__(self):
        self.walks, self.at, self.kept = [], [], {}
        self.p, self.n, self.air = (np.zeros((0, 3)) for _ in range(3))

    def add(self, w, at):
        self.walks.append(w)
        self.at.append(at)
        self.p, self.n, self.kept = np.r_[self.p, rot(w.p, at.turn) + at.move], np.r_[self.n, rot(w.n, at.turn)], {}
        self.air = np.r_[self.air, rot(w.air, at.turn) + at.move]

    @property
    def name(self):
        return " + ".join(w.name for w in self.walks)

    def tree(self):
        if "tree" not in self.kept:
            from scipy.spatial import cKDTree
            self.kept["tree"] = cKDTree(self.p)
        return self.kept["tree"]

    def ways(self):
        """How much of its walls looks each way, by half degrees, a quarter turn counted as none"""
        if "ways" not in self.kept:
            n = self.n[abs(self.n[:, 2]) < .15]
            h = np.bincount((np.degrees(np.arctan2(n[:, 1], n[:, 0])) % 90 * 2).astype(int) % 180, minlength=180)
            self.kept["ways"] = sum(np.roll(h, i) * w for i, w in ((-2, 1), (-1, 2), (0, 3), (1, 2), (2, 1))).astype(float)
        return self.kept["ways"]

    def floors(self):
        """The heights of all floors that were seen, those within .4 feet as one"""
        out = []
        for z in sorted(z + p.move[2] for w, p in zip(self.walks, self.at) for z in w.floors):
            if not out or z - out[-1] > .4:
                out.append(z)
        return out

    def picture(self, turn, size, floor):
        """The spectra of its plan, turned: its walls, a picture for each of 8 ways to look; its walls again, and what it saw to be empty, each at three heights
        over the floor. And what is in the middle of the pictures"""
        key = round(turn, 6), size, floor
        if key not in self.kept:
            import scipy.fft
            import scipy.ndimage
            z = self.p[:, 2] - floor
            k = (abs(self.n[:, 2]) < .3) & (z > BANDS[0]) & (z < BANDS[-1])
            p, n, z = rot(self.p[k], turn), rot(self.n[k], turn), z[k]
            q, own = rot(self.air, turn), rot(self.p, turn)[:, :2]
            mid = (own.min(0) + own.max(0)) / 2 if len(own) else np.zeros(2)

            def count(kind, kinds, xy, z, step):                           # at how many heights there is something, in each cell
                x, y = (np.floor((xy - mid) / CELL).astype(int) + size // 2).T % size
                at, high = np.unique(np.unique(((kind * size + x) * size + y) * 64 + (z / step).astype(int)) // 64, return_counts=True)
                h = np.zeros((kinds, size, size), "f4")
                h.ravel()[at] = high
                return h

            band = np.searchsorted(BANDS, z) - 1
            sides = np.minimum(count(np.round(np.arctan2(n[:, 1], n[:, 0]) / (np.pi / 4)).astype(int) % 8, 8, p[:, :2], z, .3) / 10, 1)
            sides[1::2] *= 3                                               # a slanted wall says more than one of the many that run along the axes
            solid = count(band, 3, p[:, :2], z, .3) >= 3
            z = q[:, 2] - floor
            k = (z > BANDS[0]) & (z < BANDS[-1])
            free = count(np.searchsorted(BANDS, z[k]) - 1, 3, q[k, :2], z[k], .3) >= 2
            x, y = (slice(max(0, i.min() - 3), i.max() + 4) if len(i) else slice(0, 1) for i in np.nonzero((free | solid).any(0)))
            free[:, x, y] = scipy.ndimage.binary_closing(free[:, x, y], np.ones((1, 3, 3))) & ~scipy.ndimage.binary_dilation(solid[:, x, y], np.ones((1, 5, 5)))
            half, wave = size // 4, np.exp(-2 * (np.pi * BLUR * scipy.fft.fftfreq(size)) ** 2)      # the blur leaves nothing of the finer waves
            keep = np.r_[:half, size - half:size]

            def spectra(h):
                f = scipy.fft.fft(scipy.fft.rfft(h.astype("f4"), axis=2)[:, :, :half + 1], axis=1)[:, keep]
                return f * (wave[keep][:, None] * wave[None, :half + 1]).astype("f4")
            self.kept[key] = spectra(sides), spectra(solid), spectra(free), mid
        return self.kept[key]


def turns(a, b, most=3):
    """The turns, but for quarters, that bring the walls of body b to look as those of a do: more than one where a building has slanted parts"""
    c = np.fft.irfft(np.fft.rfft(a.ways()) * np.conj(np.fft.rfft(b.ways())), 180)
    out, top = [], c.max()
    while len(out) < most and c.max() > max(.4 * top, 0):
        i = int(c.argmax())
        out.append(np.radians(i / 2))
        c[np.arange(i - 10, i + 11) % 180] = 0
    return out


def heights(a, b):
    """How far up body b may have to go for a floor of it to lie on one of a: (that, the floor of a, the floor of b)"""
    out = []
    for u in a.floors():
        for v in b.floors():
            if all(abs(u - v - o[0]) > .4 for o in out):
                out.append((u - v, u, v))
    return out


def tries(a, b, most=TRIES):
    """Places for body b where, on the plan, its walls lie best on those of a and least in what the other saw to be empty: (goodness, turn, move), the best first"""
    import scipy.fft
    need = sum(np.linalg.norm(np.ptp(q.p[:, :2], axis=0)) for q in (a, b)) / CELL
    size, out = 1 << int(np.ceil(np.log2(max(need, 64)))), []
    half = size // 4
    for up, u, v in heights(a, b):
        A, As, Af, mid = a.picture(0., size, u)
        for turn in (t + q * np.pi / 2 for t in turns(a, b) for q in range(4)):
            B, Bs, Bf, own = b.picture(turn, size, v)
            f = np.zeros((size, half + 1), "c8")
            f[np.r_[:half, size - half:size]] = 5 * np.einsum("dij,dij->ij", A, np.conj(B)) - AIR * (np.einsum("dij,dij->ij", As, np.conj(Bf)) + np.einsum("dij,dij->ij", Af, np.conj(Bs)))
            c = scipy.fft.irfft(scipy.fft.ifft(f, axis=0), n=size, axis=1)
            for _ in range(8):
                i = np.unravel_index(np.argmax(c), c.shape)
                x, y = ((np.array(i) + size // 2) % size - size // 2) * CELL + mid - own
                out.append((float(c[i]), turn, np.array([x, y, up])))
                c[np.ix_(*(np.arange(j - ROUND, j + ROUND + 1) % size for j in i))] = -np.inf
    return sorted(out, key=lambda r: -r[0])[:most]


def lay(a, p, n, turn, move, rounds, most=1):
    """Moves points onto the surfaces of body a, by a turn on the plan and a move; at the last distance until they stand still, `most` times at most.
    Gives turn, move, and how many points lie on it, those that are a little off as a part"""
    turn, move, tree = float(turn), np.array(move, float), a.tree()
    for i, far in enumerate([*rounds, *[rounds[-1]] * (most - 1)]):
        q, m = rot(p, turn) + move, rot(n, turn)
        d, j = tree.query(q, distance_upper_bound=far)
        k = np.flatnonzero(np.isfinite(d))
        k = k[np.einsum("ij,ij->i", a.n[j[k]], m[k]) > .9]
        if len(k) < 30:
            return turn, move, 0.
        q, v = q[k], a.n[j[k]]
        mid = q.mean(0)
        e = np.einsum("ij,ij->i", q - a.p[j[k]], v)
        w = 1 / (1 + (e / (far / 3)) ** 2) ** 2
        J = np.c_[v[:, 1] * (q[:, 0] - mid[0]) - v[:, 0] * (q[:, 1] - mid[1]), v]
        x = -np.linalg.solve((J.T * w) @ J + np.eye(4) * 1e-6 * len(k), (J.T * w) @ e)
        turn, move = turn + x[0], rot((move - mid)[None], x[0])[0] + mid + x[1:]
        if i >= len(rounds) and np.linalg.norm(x[1:]) < STILL[0] and abs(x[0]) < STILL[1]:
            break
    return turn, move, float(w.sum())


def firm(a, b, turn, move):
    """The place near this one where most of body b lies on a. It is tried from a few degrees to both sides, as a walk can come to rest a little turned, on a part of its walls"""
    some, mid = max(1, len(b.p) // 8000), b.p.mean(0)[None]
    at = rot(mid, turn) + move
    return max((lay(a, b.p[::some], b.n[::some], turn + d, (at - rot(mid, turn + d))[0], SETTLE, 60) for d in np.radians([0, -5, -2.5, 2.5, 5])), key=lambda r: r[2])[:2]


def looked(walks, p):
    """Of points in the common frame, walk by walk: which of them its cameras saw at their place, and which they looked through, two cameras at least and none that saw it.
    walks: (Walk, Place) each. Each walk speaks for itself: one that saw a door shut must not hide that another looks through a wall"""
    for w, place in walks:
        yes, no = fusion.seen_through(place.back(p), w.maps)
        yield yes > 0, (no >= min(2, len(w.maps))) & (yes == 0)


class Fit:
    """What speaks for a place of body b, and against it. some: which of the points of both are asked"""

    def __init__(self, a, b, turn, move, some=1):
        self.turn, self.move = turn, move
        here = [(w, places.Place(p.turn + turn, rot(p.move[None], turn)[0] + move)) for w, p in zip(b.walks, b.at)]
        self.at = [p for _, p in here]
        q, n = rot(b.p[::some], turn) + move, rot(b.n[::some], turn)
        p = a.p[::some]
        p = p[((p > q.min(0) - 3) & (p < q.max(0) + 3)).all(1)]
        self.agree = self.through = 0
        both = np.zeros(len(q), bool)
        for points, walks in ((q, list(zip(a.walks, a.at))), (p, here)):
            for at, through in looked(walks, points):
                self.agree += int(at.sum()) * some
                self.through += int(through.sum()) * some
                if points is q:
                    both |= at
        m = n[both, :2]
        self.held = float(np.linalg.eigvalsh(m.T @ m)[0]) * some * FINE ** 2                             # square feet of wall seen by both that hold it, in the direction that has least
        self.good = self.agree / (self.agree + 20 * self.through + 800)

    def __str__(self):
        return f"{self.agree} points seen where the others say, {self.share:.1%} looked through, {self.held:.0f} square feet of wall hold it"

    @property
    def share(self):
        """How much of what one walk can say of the other's surfaces is that it looks through them"""
        return self.through / max(1, self.agree + self.through)


def alone(w, place=None):
    """A body of one walk"""
    b = Body()
    b.add(w, place or places.Place(0, [0, 0, 0]))
    return b


def said(fit):
    """What a walk that is placed says of a place that was found some other way: (that, None or what speaks against the place)"""
    if fit.agree + fit.through < ALONE:
        return "not seen by the placed walk", "nothing but the fit of the walls speaks for this place"
    return str(fit), verdict([fit])


def best(a, b):
    """The places of body b on a that are worth a look, the best first; a part of the points finds them"""
    some = max(1, len(b.p) // 3000)
    out = []
    for _, turn, move in tries(a, b):
        turn, move, on = lay(a, b.p[::some], b.n[::some], turn, move, (*WIDE, *SETTLE), 20)
        if on and not any(same(turn, move, f, b) for f in out):
            out.append(Fit(a, b, turn, move, 3))
    return sorted(out, key=lambda f: -f.good)


def same(turn, move, f, b, near=.5):
    """whether two places are one: what is in the middle of the body lies within `near` feet, and it is turned the same way to 3 degrees"""
    mid = b.p.mean(0)[None]
    return abs((turn - f.turn + np.pi) % (2 * np.pi) - np.pi) < np.radians(3) and np.linalg.norm(rot(mid, turn) + move - rot(mid, f.turn) - f.move) < near


def verdict(fits):
    """Whether the first of the places of a body is certain, next to the others that were found: None, or why it is not"""
    f = fits[0] if fits else None
    if f is None or f.agree < ALONE:
        return "the placed walks saw next to nothing of what it saw"
    if f.share > THROUGH:
        return f"where it fits best, {f.share:.0%} of what one walk can say of the other is that it looks through its walls"
    if f.held < HELD:
        return f"only {f.held:.0f} square feet of wall that both saw hold it in one direction, {HELD:.0f} are needed: it could lie further along"
    for r in fits[1:]:
        if r.share <= 2 * THROUGH and r.agree >= f.agree * RIVAL:
            return f"it fits another place about as well, turned by {abs(np.degrees(r.turn - f.turn) + 180) % 360 - 180:.0f} degrees from the first: {r.agree / f.agree:.0%} as many points"
    return None


class Unit:
    """A body and where it is in the common frame. fit: what spoke for that when it was last looked at"""

    def __init__(self, body, turn=0., move=(0., 0., 0.), fit=None, fixed=False):
        self.body, self.turn, self.move, self.fit, self.fixed = body, float(turn), np.array(move, float), fit, fixed

    def places(self):
        return [(w, places.Place(p.turn + self.turn, rot(p.move[None], self.turn)[0] + self.move)) for w, p in zip(self.body.walks, self.body.at)]


def one(units):
    out = Body()
    for u in units:
        for w, p in u.places():
            out.add(w, p)
    return out


def settle(units, rounds=12):
    """Lays each on all the others until none moves: where it ends does not depend on who came first"""
    for _ in range(rounds):
        most = 0.
        for u in units:
            if u.fixed or len(units) < 2:
                continue
            mid = u.body.p.mean(0)[None]
            turn, move = firm(one([v for v in units if v is not u]), u.body, u.turn, u.move)
            most = max(most, float(np.linalg.norm(rot(mid, turn) + move - rot(mid, u.turn) - u.move)))
            u.turn, u.move = turn, move
        if most < .01:
            break


def join(walks, placed=(), say=print):
    """walks: Walks. placed: {name: Place} of those whose place is known; without one, the largest body stays where it is, turned so that its walls run along the axes.
    Gives the placed Units, and [(body, why not)] of the rest"""
    placed, worlds = dict(placed), {}
    for w in walks:
        worlds.setdefault(w.world, []).append(w)
    known, rest = [], []
    for group in worlds.values():
        at = next((placed[w.name] for w in group if w.name in placed), None)
        b = Body()
        for w in group:                                                    # one ARKit world has one frame: what places one of them places all
            b.add(w, placed.get(w.name) or at or places.Place(0, [0, 0, 0]))
        (rest if at is None else known).append(Unit(b, fixed=at is not None))
    if not known:
        rest.sort(key=lambda u: -len(u.body.p))
        first = rest.pop(0)
        first.turn, first.fixed = -np.radians(first.body.ways().argmax() / 2), True
        first.move = np.array([0, 0, -first.body.floors()[0]])
        known.append(first)
    say(f"begins with {one(known).name}")
    why = {}
    while rest:
        base, sure = one(known), []
        for u in rest:
            fits = best(base, u.body)
            why[u.body.name] = verdict(fits)
            if why[u.body.name] is None:
                sure.append((fits[0], u))
        n = len(known)
        for i, (f, u) in enumerate(sorted(sure, key=lambda x: -x[0].held)):
            base = one(known) if i else base
            u.turn, u.move = firm(base, u.body, f.turn, f.move)
            u.fit = Fit(base, u.body, u.turn, u.move)
            why[u.body.name] = verdict([u.fit])                            # those placed before it in this round have a say too
            if why[u.body.name] is None:
                known.append(u)
                rest.remove(u)
                say(f"placed {u.body.name}: {u.fit}")
        if len(known) == n:
            break
        settle(known)
    for u in list(known):                                                  # once more, now that all have come to rest: what was placed later can speak against it
        others = [v for v in known if v is not u]
        if others:
            u.fit = Fit(one(others), u.body, u.turn, u.move)
            if not u.fixed and (no := verdict([u.fit])):
                why[u.body.name] = "it was placed, but in the end " + no
                known.remove(u)
                rest.append(u)
    return known, [(u.body, why[u.body.name]) for u in rest]
