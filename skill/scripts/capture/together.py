"""Several walks in one frame, by what they saw of the same rooms. Used by `missed.py join`; `missed.py align` takes from it what one walk says of another's place.

Two walks fit where the surfaces of both lie on each other. That alone is not enough: a closet fits a corner of any room. So each place is also asked
whether the cameras of one walk look straight through what the other saw, whether another place fits about as well, and whether the two walks saw enough of the
same surfaces to hold it both ways. What fails one of these is not placed: a walk in a wrong place spoils all that is laid on it.

What passes only fits. Two bedrooms of one shape cannot be told apart by their walls, so each place comes with two photos that would show the same wall. Somebody
looks at them, and says so: `same` ties two walks together at a place, `never` rules a place out.

Feet, z up. A walk's own frame has 0 where the phone began; place.Place takes it into the common one."""
import functools
import time
from types import SimpleNamespace

import numpy as np

import fusion
import place as places
import sights

FT = 1 / .3048
MAPS, CAMERAS = 400, 120                    # depth maps of a walk whose points count, and whose cameras are asked; more say little new
FINE = .2                                   # feet: one point is kept in each cube of this size
CELL, BLUR, ROUND = .15, 1.5, 7             # feet, a cell of the picture of the walls; how far that is blurred, and how far apart two places are at least, in cells
BANDS = .5, 2.7, 4.9, 7.1                   # feet over the floor: low, middle, high. What stands at one height is not in what is empty at another
AIR = 1.                                    # what a foot of wall in the empty takes away, beside a foot of wall that lies on a wall
KEEP = 1e9                                  # bytes of such pictures that are held at a time
TRIES = 24                                  # places from the picture that are looked into
WIDE = 1.2, .8, .6, .4, .25, .2             # feet: how far a surface may be from its partner, from round to round
SETTLE = (.4,) * 10 + (.25,) * 5 + (.2,)    # and then until it stands still, or its place depends on where it began
# What makes a walk fit. Of 435 pairs of real walks in three buildings, the walls alone fitted some wrong places too, with 2 to 5 % looked through and up to 41 square feet: a closet in
# another storey, a room of the same shape. Every right place that they fitted so well also had 4 spots or more that look alike in the photos, and no wrong one had more than one.
THROUGH = .03                               # the most of what walks say of each other that may be looking through walls: doors and things that were moved
HELD = 36.                                  # square feet, a piece of wall 3 ft wide and as high as a room, that hold a walk in the direction that has least
NEAR = .5                                   # feet between two spots that look alike, for them to be one
SEEN, SURE, PIN = 4, 12, 20                 # separate spots: fewer can be chance; so many never were; how many points of a wall one holds as much as
OPEN = {SEEN: .1, SURE: .15}                # with so many spots, a place holds by itself, and may look through that much: things were moved, and lidar goes through glass.
                                            # Of the wrong places with 4 spots or more, those that 10 square feet of wall held looked through 16 % at least; with less wall one had 2 %
PATCH, BROAD = 10., 6.                      # square feet of wall, below which the spots alone hold a place: then two pairs of photos have to show them, and they lie so many feet apart
                                            # on the plan. That wrong one had its 4 spots on the head of one window, 2 feet apart, in one pair of photos. Two places outdoors with 23 and 26
                                            # spots, 4.5 and 4.9 feet across, were near the right one, but turned by 5 degrees and 4 feet off: NEAR over so little is as much as that
MANY = 300                                  # what a walk has of them, at least, where its photos would show what both saw. A closet has thousands
TOLD, NAMED = 3., 1.                        # feet: how far apart two spots that somebody named have to be to say how a walk is turned; how far each may be off its fellow
ALONE = 300                                 # seen points, below which there is nothing to judge
RIVAL = .5                                  # another place with this share of the points of the best makes both doubtful
SHARED = 15                                 # points at the edges of things, that two photos have to share to be worth a comparison
NOT = 1.5, 10.                              # feet and degrees around a place that was ruled out
CLASH = 1., 3.                              # feet and degrees between two ways to a walk, along what was confirmed, that are too much for a photo or a drift
MET = .1, .5                                # feet and degrees between two that go on to the same place
STILL = 5e-4, 5e-5                          # feet and radians
OVER = "The time was up"


class Late(Exception):
    """The time is up"""


class Watch:
    """Says what is being done, with the seconds since the start, and raises Late instead when the time is up. minutes: None for no limit"""

    def __init__(self, minutes=None, say=functools.partial(print, flush=True), clock=time.monotonic):
        self.minutes, self.say, self.clock, self.began = minutes, say, clock, clock()

    def over(self):
        return self.minutes is not None and self.clock() - self.began >= self.minutes * 60

    def __call__(self, what):
        if self.over():
            raise Late(what)
        self.say(f"{self.clock() - self.began:5.0f} s  {what}")


def rot(p, turn):
    c, s = np.cos(turn), np.sin(turn)
    return np.c_[p[:, 0] * c - p[:, 1] * s, p[:, 0] * s + p[:, 1] * c, p[:, 2]]


def one_each(p, size):
    """The first point in each cube"""
    return np.sort(np.unique(fusion.keys(p, size), return_index=True)[1]) if len(p) else np.zeros(0, int)


class Walk:
    """maps: depth maps in the capture's axes. p, n: points of them in feet, z up, and the way each looks. floors: the heights of those it saw. photos: (file, second, depth map) of each"""

    def __init__(self, name, id, world, maps, floors=(), photos=(), look=None):
        self.name, self.id, self.world, self.photos, self.look, self.alike = name, id, world, list(photos), look, {}
        self.maps = maps[::max(1, -(-len(maps) // CAMERAS))]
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

    @property
    def sights(self):
        """What can be known again in its photos: made when it is first asked for"""
        if callable(self.look):
            self.look = self.look()
        return self.look or sights.Sights()


def cloud(name, p, n):
    """A walk of which only the points are there, placed already: it can be looked at, but says nothing itself"""
    w = Walk(name, name, name, [])
    k = one_each(p, FINE)
    w.p, w.n = np.asarray(p[k], float), np.asarray(n[k], float)
    return w


def walk(s, name, rate=1.7, tell=lambda what: None):
    """The walk of a capture. rate: depth maps a second, of the recording if there is one. tell: is told what is being done, when the spots in its photos are looked for"""
    world, maps, photos, look = s.main_world(), [], [], None
    film = "frames.jsonl" in s.names and "depth.bin" in s.names
    if s.stills:
        maps += fusion.still_maps(s, world)
        stills, own = [t for t in s.usable(world) if t.row.get("depth")], list(maps)
        photos = [(t.row["photo"]["file"], t.t, m) for t, m in zip(stills, own)]
        look = lambda: sights.kept(s, world, lambda: sights.of(stills, own, sights.frames(s, world) if film else (), lambda what: tell(f"{name}: looks for spots to know again, {what}")))
    if film:
        maps += fusion.stream_maps(s, world, rate=rate)
    return Walk(name, str(s.info["id"]), str(world), sorted(maps, key=lambda m: m.t), [f.y * FT for f in s.floors(world)], photos, look)


def on(p, q):
    """Place q, as it is in the frame of p, in the frame that p is in"""
    drift = None if q.drift is None else np.c_[q.drift[:, :1], rot(q.drift[:, 1:4], p.turn), q.drift[:, 4:]]
    return places.Place(p.turn + q.turn, rot(q.move[None], p.turn)[0] + p.move, drift=drift)


def off(p, q):
    """Place q as it is seen from p: on(p, off(p, q)) is q"""
    return places.Place(q.turn - p.turn, rot((q.move - p.move)[None], -p.turn)[0])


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
        sides = count(np.round(np.arctan2(n[:, 1], n[:, 0]) / (np.pi / 4)).astype(int) % 8, 8, p[:, :2], z, .3)
        sides = np.minimum(np.divide(sides, 10, out=sides), 1, out=sides)
        sides[1::2] *= 3                                               # a slanted wall says more than one of the many that run along the axes
        solid = count(band, 3, p[:, :2], z, .3) >= 3
        z = q[:, 2] - floor
        k = (z > BANDS[0]) & (z < BANDS[-1])
        free = count(np.searchsorted(BANDS, z[k]) - 1, 3, q[k, :2], z[k], .3) >= 2
        x, y = (slice(max(0, i.min() - 3), i.max() + 4) if len(i) else slice(0, 1) for i in np.nonzero((free | solid).any(0)))
        free[:, x, y] = scipy.ndimage.binary_closing(free[:, x, y], np.ones((1, 3, 3))) & ~scipy.ndimage.binary_dilation(solid[:, x, y], np.ones((1, 5, 5)))
        half, wave = size // 4, np.exp(-2 * (np.pi * BLUR * scipy.fft.fftfreq(size)) ** 2)      # the blur leaves nothing of the finer waves
        few = np.r_[:half, size - half:size]

        def spectra(h):                                                # one after the other: all at once take four times the memory
            blur = (wave[few][:, None] * wave[None, :half + 1]).astype("f4")
            return np.stack([scipy.fft.fft(scipy.fft.rfft(one_.astype("f4"), axis=1)[:, :half + 1], axis=0)[few] * blur for one_ in h])
        return spectra(sides), spectra(solid), spectra(free), mid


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


def tries(a, b, most=TRIES, tell=lambda what: None):
    """Places for body b where, on the plan, its walls lie best on those of a and least in what the other saw to be empty: (goodness, turn, move), the best first"""
    import scipy.fft
    need = sum(np.linalg.norm(np.ptp(q.p[:, :2], axis=0)) for q in (a, b)) / CELL
    size, out = 1 << int(np.ceil(np.log2(max(need, 64)))), []
    half = size // 4
    ups, own_way = heights(a, b), np.radians(a.ways().argmax() / 2)        # the plan is drawn with most walls of a along its edges: only a slanted one counts as such
    held = {}

    def plan(u):
        """The picture of a over one of its floors. A walk outdoors can have a dozen floors, and hundreds of megabytes for each: what is over KEEP is made anew each time"""
        if u in held:
            return held[u]
        out = a.picture(-own_way, size, u)
        if sum(v.nbytes for of in (*held.values(), out) for v in of) <= KEEP:
            held[u] = out
        return out

    drawn = [(v, t + q * np.pi / 2) for v in dict.fromkeys(v for *_, v in ups) for t in turns(a, b) for q in range(4)]
    for i, (v, turn) in enumerate(drawn):
        if i % 12 == 0:                                                    # two long walks outdoors can take two minutes
            tell(f"lays the plans on each other, {i + 1} of {len(drawn)}")
        B, Bs, Bf, own = b.picture(turn - own_way, size, v)
        for up, u in ((up, u) for up, u, w in ups if w == v):
            A, As, Af, mid = plan(u)
            f = np.zeros((size, half + 1), "c8")
            f[np.r_[:half, size - half:size]] = 5 * np.einsum("dij,dij->ij", A, np.conj(B)) - AIR * (np.einsum("dij,dij->ij", As, np.conj(Bf)) + np.einsum("dij,dij->ij", Af, np.conj(Bs)))
            c = scipy.fft.irfft(scipy.fft.ifft(f, axis=0), n=size, axis=1)
            for _ in range(8):
                top = np.unravel_index(np.argmax(c), c.shape)
                x, y = ((np.array(top) + size // 2) % size - size // 2) * CELL + mid - own
                out.append((float(c[top]), turn, rot(np.array([[x, y, up]]), own_way)[0]))
                c[np.ix_(*(np.arange(j - ROUND, j + ROUND + 1) % size for j in top))] = -np.inf
    return sorted(out, key=lambda r: -r[0])[:most]


class Pins:
    """The spots of two bodies that look alike in their photos. p, n: in the frame of the first, where and which way each looks; q, m: the same of the second.
    who: which walk and photo of each shows it. told: spots that somebody named in a photo of each"""

    def __init__(self, a, b, told=()):
        rows, named = [np.zeros((0, 16))], [np.zeros((0, 6))]
        for i, (v, at) in enumerate(zip(a.walks, a.at)):
            for j, (w, here) in enumerate(zip(b.walks, b.at)):
                if w.name not in v.alike:
                    v.alike[w.name] = sights.matches(v.sights, w.sights)
                (x, y), s, t = v.alike[w.name], v.sights, w.sights
                rows.append(np.c_[rot(s.p[x], at.turn) + at.move, rot(s.n[x], at.turn), rot(t.p[y], here.turn) + here.move, rot(t.n[y], here.turn), np.full(len(x), i), s.photo[x], np.full(len(x), j), t.photo[y]])
        r = np.concatenate(rows)
        self.could = all(sum(len(w.sights.p) for w in body.walks) >= MANY for body in (a, b))
        at, here = dict(zip([w.name for w in a.walks], a.at)), dict(zip([w.name for w in b.walks], b.at))
        for one_, two, p, q in told:
            if one_ in here and two in at:
                one_, two, p, q = two, one_, q, p
            if one_ in at and two in here:
                named.append(np.r_[at[one_].points(p[None])[0], here[two].points(q[None])[0]][None])
        self.told = np.concatenate(named)
        self.p, self.n, self.q, self.m, self.who = r[:, :3], r[:, 3:6], r[:, 6:9], r[:, 9:12], r[:, 12:].astype(int)

    def on(self, turn, move):
        """Which of them come to lie on each other there"""
        return (np.linalg.norm(rot(self.q, turn) + move - self.p, axis=1) < NEAR) & (np.einsum("ij,ij->i", rot(self.m, turn), self.n) > .8)

    def separate(self, k):
        """How many separate spots, a foot apart, these are in the walk that has fewer"""
        return min(len(np.unique(np.floor(v[k]), axis=0)) for v in (self.p, self.q))

    def spread(self, k):
        """Whether these are more than one small patch: two pairs of photos show them, and they lie BROAD feet apart on the plan in both walks. Those above each other say little of how a walk is turned"""
        across = lambda p: np.linalg.norm(p[:, None] - p[None], axis=2).max(initial=0)
        return len(np.unique(self.who[k], axis=0)) > 1 and min(across(v[k][:, :2]) for v in (self.p, self.q)) >= BROAD

    def hold(self, turn, move):
        """Which spots hold the second body at the first there: (where, where, how many points of a wall each is worth)"""
        k = self.on(turn, move)
        worth = PIN * self.separate(k) / max(1, k.sum())
        return np.r_[self.p[k], self.told[:, :3]], np.r_[self.q[k], self.told[:, 3:]], np.r_[np.full(k.sum(), worth), np.full(len(self.told), PIN)]

    def off(self, turn, move):
        """How far the spots that somebody named lie from each other there, at most"""
        return float(np.linalg.norm(rot(self.told[:, 3:], turn) + move - self.told[:, :3], axis=1).max()) if len(self.told) else 0.

    def sure(self):
        """Whether the named spots alone say how it is turned: two of them, 3 feet apart on the plan"""
        d = self.told[:, None, :2] - self.told[None, :, :2]
        return len(d) > 1 and np.linalg.norm(d, axis=2).max() > TOLD

    def tries(self, turns, most=3):
        """The places that bring most of them onto each other: (turn, move)"""
        from scipy.spatial import cKDTree
        out = []
        if len(self.told):                                                 # where somebody named some, only a place that brings those together
            p, q = self.told[:, :3], self.told[:, 3:]
            if self.sure():
                u, v = p[:, :2] - p[:, :2].mean(0), q[:, :2] - q[:, :2].mean(0)
                turns = [np.arctan2((v[:, 0] * u[:, 1] - v[:, 1] * u[:, 0]).sum(), (u * v).sum())]
            return [(t, (p - rot(q, t)).mean(0)) for t in turns]
        for turn in turns:
            k = np.flatnonzero(np.einsum("ij,ij->i", rot(self.m, turn), self.n) > .8)
            if len(k) < SEEN:
                continue
            move = self.p[k] - rot(self.q[k], turn)
            near = cKDTree(move).query_ball_point(move, NEAR)
            for i in sorted(range(len(k)), key=lambda i: -len(near[i]))[:50]:
                if (n := self.separate(k[near[i]])) >= SEEN:
                    out.append((n, turn, np.median(move[near[i]], axis=0)))
        found = []
        for _, turn, move in sorted(out, key=lambda r: -r[0]):
            if len(found) < most and all(np.linalg.norm(move - v) > 2 * NEAR or abs(turn - t) > .1 for t, v in found):
                found.append((turn, move))
        return found


def lay(a, p, n, turn, move, rounds, most=1, pins=None):
    """Moves points onto the surfaces of body a, by a turn on the plan and a move; at the last distance until they stand still, `most` times at most.
    pins: Pins that hold it too, where they lie on each other. Gives turn, move, and how many points lie on it, those that are a little off as a part"""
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
        lies = float(w.sum())
        if pins is not None and len((held := pins.hold(turn, move))[0]):  # each holds it all three ways
            to, q, u = held[0], rot(held[1], turn) + move, held[2]
            u = u / (1 + (np.linalg.norm(q - to, axis=1) / NEAR) ** 2) ** 2
            for axis, side in enumerate(np.eye(3)):
                J = np.r_[J, np.c_[side[1] * (q[:, 0] - mid[0]) - side[0] * (q[:, 1] - mid[1]), np.tile(side, (len(q), 1))]]
                e, w = np.r_[e, (q - to)[:, axis]], np.r_[w, u]
        x = -np.linalg.solve((J.T * w) @ J + np.eye(4) * 1e-6 * len(k), (J.T * w) @ e)
        turn, move = turn + x[0], rot((move - mid)[None], x[0])[0] + mid + x[1:]
        if i >= len(rounds) and np.linalg.norm(x[1:]) < STILL[0] and abs(x[0]) < STILL[1]:
            break
    return turn, move, lies


def firm(a, b, turn, move, pins=None):
    """The place near this one where most of body b lies on a. It is tried from a few degrees to both sides, as a walk can come to rest a little turned, on a part of its walls"""
    some, mid = max(1, len(b.p) // 8000), b.p.mean(0)[None]
    at = rot(mid, turn) + move
    return max((lay(a, b.p[::some], b.n[::some], turn + d, (at - rot(mid, turn + d))[0], SETTLE, 60, pins) for d in np.radians([0, -5, -2.5, 2.5, 5])), key=lambda r: r[2])[:2]


def looked(walks, p):
    """Of points in the common frame, walk by walk: which of them its cameras saw at their place, and which they looked through, two cameras at least and none that saw it.
    walks: (Walk, Place) each. Each walk speaks for itself: one that saw a door shut must not hide that another looks through a wall"""
    for w, place in walks:
        if not w.maps:                                                     # only its points are there: it saw what lies on them, and looks through nothing
            from scipy.spatial import cKDTree
            near = cKDTree(w.p).query(rot(p - place.move, -place.turn), distance_upper_bound=FINE)[0] if len(w.p) else np.full(len(p), np.inf)
            yield np.isfinite(near), np.zeros(len(p), bool)
            continue
        yes, no = fusion.seen_through(place.back(p), w.maps)
        yield yes > 0, (no >= min(2, len(w.maps))) & (yes == 0)


class Fit:
    """What speaks for a place of body b, and against it. some: which of the points of both are asked. seen: how many separate spots look alike in the photos of both there.
    named: 1 where somebody named spots in the photos, 2 where those alone say how it is turned"""
    seen = named = 0
    spread = False                                                         # whether these spots are more than one small patch
    could = False                                                          # whether the photos of both show enough that some of it would look alike there

    def __init__(self, a, b, turn, move, some=1, pins=None):
        self.could = pins is not None and pins.could
        self.named = 0 if pins is None or not len(pins.told) else 2 if pins.sure() else 1
        self.turn, self.move = turn, np.array(move, float)
        here = [(w, on(places.Place(turn, move), p)) for w, p in zip(b.walks, b.at)]
        self.at = [p for _, p in here]
        q, n = rot(b.p[::some], turn) + move, rot(b.n[::some], turn)
        p = a.p[::some]
        p = p[((p > q.min(0) - 3) & (p < q.max(0) + 3)).all(1)]
        self.agree = self.through = 0
        both, self.by = np.zeros(len(q), bool), {}                         # by: how many points of b each walk of a saw
        for points, walks in ((q, list(zip(a.walks, a.at))), (p, here)):
            for (w, _), (at, through) in zip(walks, looked(walks, points)):
                self.agree += int(at.sum()) * some
                self.through += int(through.sum()) * some
                if points is q:
                    both |= at
                    self.by[w.name] = int(at.sum())
        self.mid = q.mean(0)
        m = n[both, :2]
        self.held = float(np.linalg.eigvalsh(m.T @ m)[0]) * some * FINE ** 2                             # square feet of wall seen by both that hold it, in the direction that has least
        if pins:
            alike = pins.on(turn, move)
            self.seen, self.spread = pins.separate(alike), pins.spread(alike)
        self.good = self.agree / (self.agree + 20 * self.through + 800) + self.seen / SURE

    def __str__(self):
        return f"{self.agree} points seen where the others say, {self.share:.1%} looked through, {self.held:.0f} square feet of wall hold it" + f", {self.seen} separate spots look alike in photos" * bool(self.seen)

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


def best(a, b, least=0, told=(), tell=lambda what: None):
    """The places of body b on a that are worth a look, the best first; a part of the points finds them. least: points that have to lie on a, for the place to be of use.
    told: spots that somebody named in photos of both, (name, name, point, point); a place has to bring them within a foot of each other.
    tell: is told how far it is, as this can take a minute and more for long walks, and may raise to end it"""
    some = max(1, len(b.p) // 3000)
    out, met, pins = [], [], Pins(a, b, told)
    todo = [(True, *t) for t in pins.tries([t + q * np.pi / 2 for t in turns(a, b) for q in range(4)])] + [(False, *t[1:]) for t in tries(a, b, tell=tell)]
    for i, (sure, turn, move) in enumerate(todo):
        if i % 8 == 0:
            tell(f"looks closer at place {i + 1} of {len(todo)} that are possible")
        turn, move, on = lay(a, b.p[::some], b.n[::some], turn, move, SETTLE if sure else WIDE, 1, pins if sure else None)
        if on * some <= least or any(same(turn, move, m, b, *MET) for m in met):      # one that came to where another was goes on as that one did
            continue
        met.append(SimpleNamespace(turn=turn, move=move))
        turn, move, on = lay(a, b.p[::some], b.n[::some], turn, move, SETTLE, 20, pins)
        if on and pins.off(turn, move) <= NAMED and not any(same(turn, move, f, b) for f in out):
            out.append(Fit(a, b, turn, move, 3, pins))
    return sorted(out, key=lambda f: -f.good)


def same(turn, move, f, b, near=.5, askew=3.):
    """whether two places are one: what is in the middle of the body lies within `near` feet, and it is turned the same way to `askew` degrees"""
    mid = b.p.mean(0)[None]
    return abs((turn - f.turn + np.pi) % (2 * np.pi) - np.pi) < np.radians(askew) and np.linalg.norm(rot(mid, turn) + move - rot(mid, f.turn) - f.move) < near


def allowed(f):
    """How much of what walks say of each other may be looking through walls, in a place that has so much for it"""
    return max([THROUGH] + [most for seen, most in OPEN.items() if f.seen >= seen] + [max(OPEN.values())] * (f.named > 1))


def verdict(fits, patch=False):
    """Whether a body fits in the first of the places that were found, and in no other: None, or why not. patch: whether one small patch of spots is enough where little wall
    holds it. It is not for a walk to be placed there, but it is to doubt another place"""
    f = fits[0] if fits else None
    if f is None or f.agree < ALONE and f.seen < SURE and f.named < 2:
        return "the placed walks saw next to nothing of what it saw"
    if f.share > allowed(f):
        return f"where it fits best, {f.share:.1%} of what one walk can say of the other is that it looks through its walls, and {allowed(f):.0%} is the most"
    need = HELD / 2 if f.named else HELD                                   # a spot that somebody named holds it too
    if f.held < need and f.seen < SEEN and f.named < 2:
        return f"only {f.held:.0f} square feet of wall that both saw hold it in one direction, {need:.0f} are needed: it could lie further along"
    if f.held < PATCH and f.named < 2 and not (f.spread or patch):
        return f"only {f.held:.0f} square feet of wall hold it in one direction, and what looks alike in the photos is one small patch: {BROAD:.0f} ft from side to side, in two photos of a walk, would be enough"
    if f.could and f.seen < SEEN and not f.named:
        return "its walls fit there, but nothing looks alike in the photos of both, and walls alone also fit a wrong room"
    if r := next(iter(rivals(fits)), None):
        turned, far = abs((np.degrees(r.turn - f.turn) + 180) % 360 - 180), np.linalg.norm(r.mid - f.mid)
        return f"it fits another place too, {far:.0f} ft away" + f" and turned by {turned:.0f} degrees" * bool(turned > 3)
    return None


def rivals(fits):
    """The other places that a body fits: they pass by themselves, or say nearly as much as the first. Where photos show the first, only one that they show about as well"""
    f = fits[0]
    return [r for r in fits[1:] if (f.seen < SEEN or r.seen >= f.seen * RIVAL) and (verdict([r], patch=True) is None or r.share <= 2 * THROUGH and r.agree >= f.agree * RIVAL)]


class Unit:
    """A body and where it is in the common frame. fixed: that is known, or was confirmed. fit: what spoke for it when it was last looked at. ask: what would confirm it"""

    def __init__(self, body, turn=0., move=(0., 0., 0.), fixed=False):
        self.body, self.turn, self.move, self.fixed, self.fit, self.ask, self.parts = body, float(turn), np.array(move, float), fixed, None, None, ()

    def places(self):
        return [(w, on(places.Place(self.turn, self.move), p)) for w, p in zip(self.body.walks, self.body.at)]


def one(units):
    out = Body()
    for u in units:
        for w, p in u.places():
            out.add(w, p)
    return out


def settle(units, rounds=12, told=(), watch=Watch(say=lambda _: None)):
    """Lays each on all the others until none moves, or the time is up: where it ends does not depend on who came first"""
    for i in range(rounds):
        most = 0.
        if i:
            watch.say(f"settles them, round {i + 1} of {rounds} at most")
        for u in units:
            if u.fixed or len(units) < 2 or watch.over():
                continue
            mid = u.body.p.mean(0)[None]
            others = one([v for v in units if v is not u])
            turn, move = firm(others, u.body, u.turn, u.move, Pins(others, u.body, told))
            most = max(most, float(np.linalg.norm(rot(mid, turn) + move - rot(mid, u.turn) - u.move)))
            u.turn, u.move = turn, move
        if most < .01:
            break


class Clash(ValueError):
    """Answers that cannot all be right: a line for each reason"""


def answer(a, b, p):
    """What was confirmed or ruled out, as it is told and printed"""
    return f"{a} {b} {np.degrees(p.turn) % 360:.2f} {' '.join(f'{v:.2f}' for v in p.move)}"


def apart(w, p, q):
    """How far the middle of walk w at place p is from where it is at q, and how far it is turned: feet, degrees"""
    mid = rot_back(w.p.mean(0)[None] if len(w.p) else np.zeros((1, 3)))
    return float(np.linalg.norm(p.points(mid) - q.points(mid))), float(abs((np.degrees(p.turn - q.turn) + 180) % 360 - 180))


def tied(walks, placed, same, never=()):
    """Units of the walks that keep their places to each other: those of one ARKit world, those that were confirmed. One with a walk whose place is given is fixed.
    Clash where what was confirmed contradicts itself, what was ruled out, a given place, or what the walks saw"""
    told = [f"--same {answer(*s)}" for s in same]
    links = [(a.name, b.name, places.Place(0, [0, 0, 0]), None) for a in walks for b in walks if a is not b and a.world == b.world]
    links += [(*s, t) for s, t in zip(same, told)] + [(b, a, off(p, places.Place(0, [0, 0, 0])), t) for (a, b, p), t in zip(same, told)]
    out, left, by = [], {w.name: w for w in walks}, {}                     # by: the answers that put each walk where it is
    for name in [n for n in left if n in placed] + [n for n in left if n not in placed]:
        if name not in left:
            continue
        body, todo = Body(), [(name, placed.get(name) or places.Place(0, [0, 0, 0]), ())]
        while todo:
            n, at, way = todo.pop(0)
            if n in left:
                by[n] = () if n in placed else way
                body.add(left.pop(n), placed.get(n) or at)
                todo += [(b, on(placed.get(n) or at, p), (*by[n], *[t] * (t is not None))) for a, b, p, t in links if a == n]
        out.append(Unit(body, fixed=name in placed))
    held = [[(w, p) for u in out if u.fixed for w, p in u.places()], *([*u.places()] for u in out if not u.fixed)]      # what lies in one frame: all with a given place, and each other unit
    if wrong := [line for h in held for line in against(h, by, same, told, never)]:
        raise Clash("\n".join(dict.fromkeys(wrong)))
    return out


def against(held, by, same, told, never):
    """What speaks against the answers that put walks where they are. held: (walk, Place) of those in one frame. by: the answers that put each there"""
    at, walk, out = {w.name: p for w, p in held}, {w.name: w for w, _ in held}, []
    between = lambda a, b: " and ".join(t for t in dict.fromkeys(by[a] + by[b]) if (t in by[a]) != (t in by[b])) or "the places that were given, or one ARKit world"
    for (a, b, p), t in zip(same, told):
        if a in at:
            feet, turned = apart(walk[b], on(at[a], p), at[b])
            if feet > CLASH[0] or turned > CLASH[1]:
                out.append(f"{t} contradicts {between(a, b)}: {b} would lie in two places, {feet:.1f} ft apart and turned by {turned:.0f} degrees")
    for a, b, p in never:
        if a in at and b in at and near(walk[b], on(at[a], p), at[b]):
            out.append(f"--not {answer(a, b, p)} contradicts {between(a, b)}: it rules out the place where that puts {b}")
    for i, (a, _) in enumerate(held):
        for b, _ in held[:i]:
            if len(a.p) and len(b.p) and set(by[a.name]) != set(by[b.name]):                         # else no answer is between the two
                f = Fit(alone(b, at[b.name]), alone(a, at[a.name]), 0, [0, 0, 0])
                if f.agree + f.through >= ALONE and f.share > max(OPEN.values()):      # as much as two named spots allow: somebody looked at the photos, and a door may have moved
                    out.append(f"{between(a.name, b.name)}: {b.name} and {a.name} then look through each other's walls, {f.share:.0%} of what one can say of the other. {max(OPEN.values()):.0%} is the most")
    return out


def near(w, p, q):
    """Whether two places of a walk are the same to those who looked at the photos"""
    feet, turned = apart(w, p, q)
    return feet < NOT[0] and turned < NOT[1]


def ruled_out(a, b, fit, never):
    """Whether a place of body b on a puts two walks where somebody said that they are not"""
    at = dict(zip([w.name for w in a.walks], a.at)) | dict(zip([w.name for w in b.walks], fit.at))
    walk = {w.name: w for w in a.walks + b.walks}
    return any(one_ in at and two in at and near(walk[two], on(at[one_], p), at[two]) for one_, two, p in never)


def standing(w):
    """Which points of a walk are at the edge of something that stands or hangs in the room: a foot of space there has a top, half a foot or more off every floor. Walls, their corners
    and doors have none, and they look alike in rooms of one shape"""
    n, cube = w.n, np.unique(fusion.keys(w.p, 1.), return_inverse=True)[1].ravel()
    flat = np.linalg.norm([np.bincount(cube, n[:, i]) for i in range(3)], axis=0) / np.bincount(cube)
    top = (n[:, 2] > .9) & (abs(w.p[:, 2:] - np.array(w.floors)).min(1) > .5)
    return (flat[cube] < .9) & (np.bincount(cube, top)[cube] >= 2), cube


def question(a, b, fit, pins=None):
    """What would confirm a place of body b on a: (walk of a, walk of b, the place of the second in the frame of the first, the photos). The photos are the two that show most of
    the same things: ((file, second, point), (file, second, point)), or None where no two do. The point is one spot on a thing, as each capture has it: metres, y up.
    Where spots were known again in photos, these are the two photos that share most of them. A picture of the video has no file, None"""
    k = np.flatnonzero(pins.on(fit.turn, fit.move)) if pins else []
    if len(k):
        kinds, of = np.unique(pins.who[k], axis=0, return_inverse=True)
        k = k[of.ravel() == max(range(len(kinds)), key=lambda i: pins.separate(k[of.ravel() == i]))]
        i, x, j, y = pins.who[k[0]]
        p = pins.p[k]
        k = k[np.linalg.norm(p - p.mean(0), axis=1).argmin()]
        shown = lambda w, x: w.photos[x][:2] if x < len(w.photos) else (None, w.sights.film[x - len(w.photos)])
        photos = (*shown(a.walks[i], x), a.at[i].back(pins.p[k][None])[0]), (*shown(b.walks[j], y), b.at[j].back(pins.q[k][None])[0])
        return a.walks[i].name, b.walks[j].name, off(a.at[i], fit.at[j]), photos
    order = sorted(range(len(a.walks)), key=lambda i: -fit.by.get(a.walks[i].name, 0))
    best_, top = None, SHARED - 1
    for j, w in enumerate(b.walks):
        p = fit.at[j].points(rot_back(w.p))
        thing, cube = standing(w)
        views = lambda walk, place: np.array([fusion.seen_through(place.back(p), [m])[0] > 0 for *_, m in walk.photos], float).reshape(len(walk.photos), len(p))
        own = views(w, fit.at[j])
        for i in order:
            other = views(a.walks[i], a.at[i])
            score = (other * thing) @ own.T
            if score.size and score.max() > top:
                top, (x, y) = score.max(), np.unravel_index(score.argmax(), score.shape)
                k = np.flatnonzero((other[x] * own[y] > 0) & thing)
                k = k[cube[k] == np.bincount(cube[k]).argmax()]
                k = k[np.linalg.norm(p[k] - p[k].mean(0), axis=1).argmin()]
                best_ = i, j, tuple((*v.photos[z][:2], at.back(p[k][None])[0]) for v, at, z in ((a.walks[i], a.at[i], x), (w, fit.at[j], y)))
    i, j, photos = best_ or (order[0], 0, None)
    return a.walks[i].name, b.walks[j].name, off(a.at[i], fit.at[j]), photos


def rot_back(p):
    """Points of a walk in its own frame, feet with z up, as the phone counts them"""
    return np.c_[p[:, 0], p[:, 2], -p[:, 1]] / FT


def helps(a, fits):
    """What would place a body that is left out. The walk that it fits best, though not well enough, is only perhaps near"""
    f = fits[0] if fits else None
    near = f", perhaps of {max(f.by, key=f.by.get)}," if f and f.by and f.agree >= ALONE and f.share <= 2 * THROUGH else ""
    if f and f.named == 1:
        return f". What would help: one more spot that both show, {TOLD:.0f} ft or more to the side of the first, not above it: that says how the walk is turned"
    if f and f.named:
        return ". With the spots that you named it does not fit either: look at them again, whether they are one thing, and not two that are alike"
    return (f". What would help: two spots, {TOLD:.0f} ft or more apart sideways, that a photo of it and one of a placed walk{near} both show, such as an outlet and a corner of the frame of the door between them: --spot. "
            "Is there none, a walk from that room into this one through the door, that looks back at the door from both sides")


def group(units):
    """One unit of several, which keeps them as its parts"""
    u = Unit(one(units))
    u.parts = list(units)
    return u


def apart_again(u):
    """The parts of a unit, each where the unit has it now"""
    p = places.Place(u.turn, u.move)
    for v in u.parts:
        at = on(p, places.Place(v.turn, v.move))
        v.turn, v.move, v.fixed = at.turn, at.move, False
    return u.parts


def join(walks, placed=(), same=(), never=(), told=(), watch=None):
    """walks: Walks. placed: {name: Place} of those whose place is known; without one, the largest body stays where it is, turned so that its walls run along the axes.
    same, never: (name, name, Place of the second in the frame of the first) of what was confirmed and ruled out. Clash where they cannot all be right.
    told: (name, name, point, point) of spots that somebody named in photos of both, as each capture has them: metres, y up.
    What does not fit the placed walks is laid beside each other, and tried again together: two walks hold more than one.
    watch: a Watch. When its time is up, what was placed and looked at again beside all others stays, and the rest is left out, with a word on what was not done.
    Gives the placed Units, and [(body, why not, questions about the places that it may have)] of the rest"""
    watch = watch or Watch()
    for i, (a, b, p, q) in enumerate(told):
        for c, d, u, v in told[:i]:
            here, there = (np.linalg.norm(np.subtract(*x)) * FT for x in (((p, u), (q, v)) if (a, b) == (c, d) else ((p, v), (q, u)) if (a, b) == (d, c) else ((p, p), (p, p))))
            if abs(here - there) > NAMED:
                raise Clash(f"two of the spots that you named are {here:.1f} ft from each other in {a} and {there:.1f} ft in {b}: one is not the same thing in both photos, or its depth is wrong")
    rest, asked = tied(walks, dict(placed), same, never), {}
    known = [u for u in rest if u.fixed]
    if not known:
        rest.sort(key=lambda u: -len(u.body.p))
        first = rest[0]
        first.turn, first.fixed = -np.radians(first.body.ways().argmax() / 2), True
        first.move = np.array([0, 0, -first.body.floors()[0]])
        known.append(first)
    rest = [u for u in rest if not u.fixed]
    watch.say(f"begins with {one(known).name}")
    known, out = grow(known, rest, never, told, watch, asked)
    while len(out) > 1 and not watch.over():
        left, groups = sorted((u for u, *_ in out), key=lambda u: -len(u.body.p)), []
        while left:
            base = left.pop(0)
            begin = Unit(base.body, fixed=True)
            begin.parts = base.parts
            some, others = grow([begin], left, never, told, watch, asked)
            left = sorted((u for u, *_ in others), key=lambda u: -len(u.body.p))
            groups.append(group([v for u in some for v in (apart_again(u) if u.parts else [u])]) if len(some) > 1 else base)
        if watch.over():
            out = [(u, f"{why}. {OVER} before it was tried together with the others that are left out", asks) for u, why, asks in out]
            break
        if len(groups) == len(out):
            break
        for u in groups:
            if len(u.body.walks) > 1:
                watch.say(f"beside each other: {u.body.name}")
        known, out = grow(known, groups, never, told, watch, asked)
        known = [v for u in known for v in (apart_again(u) if u.parts else [u])]
        settle(known, told=told, watch=watch)
    for u in known:
        if not u.fixed:
            base = one([v for v in known if v is not u])
            pins = Pins(base, u.body, told)
            u.fit = Fit(base, u.body, u.turn, u.move, pins=pins)
            u.ask = question(base, u.body, u.fit, pins)
    left = []
    for u, why, asks in out:
        found = [question(base, u.body, f, Pins(base, u.body, told)) for base, f in asks]
        left.append((u.body, why, found if len(found) > 1 or found and verdict([asks[0][1]]) is None else [q for q in found if q[3]]))      # one that is only a guess is not worth a question that no photo answers
    return known, left


def grow(known, rest, never, told, watch, looks):
    """Places what fits on what is known, until nothing more does or the time is up. looks: what was found for the same bodies before is not looked for again.
    Gives the placed Units, and [(unit, why not, the places that it may have: (body, Fit))]"""
    known, rest, why, asks, out, made, pairs = list(known), list(rest), {}, {}, set(), {}, {}

    def body(units):
        key = tuple((u.body, u.turn, *u.move) for u in units)
        if key not in made:
            made[key] = one(units)
        return key, made[key]

    def find(units, u):
        key, base = body(units)
        if (key, u.body) not in looks:
            watch(f"looks for the place of {u.body.name} on {base.name}")
            looks[key, u.body] = [f for f in best(base, u.body, told=told, tell=watch) if not ruled_out(base, u.body, f, never)]
        fits = looks[key, u.body]
        no = verdict(fits)
        why[u], asks[u] = no, []
        if no and verdict(fits[:1]) is None:                               # it fits more than one: each is a question
            asks[u] = [(base, f) for f in [fits[0], *rivals(fits)][:3]]
        elif no:
            why[u] += helps(base, fits)
            if fits and fits[0].agree >= ALONE and fits[0].share <= 2 * THROUGH:        # too little for it, and nothing against it: two photos may tell
                asks[u] = [(base, fits[0])]
        return fits[0] if no is None else None

    def several(v, u):
        """Whether u fits more than one place in what v saw, wherever the two are"""
        if (v, u) not in pairs:
            watch(f"looks whether {u.body.name} fits more than one place in {v.body.name}")
            pairs[v, u] = len([f for f in best(v.body, u.body, HELD / FINE ** 2 / 4, told, watch) if verdict([f], patch=True) is None and not ruled_out(v.body, u.body, f, never)]) > 1
        return pairs[v, u]

    def round_():
        """One round: whether another one could bring something"""
        sure = [(f, u) for u in list(rest) if u not in out and (f := find(known, u))]
        n = len(known)
        for f, u in sorted(sure, key=lambda x: (-x[0].seen, -x[0].held)):
            base = body(known)[1]
            watch(f"lays {u.body.name} down on {base.name}")
            pins = Pins(base, u.body, told)
            u.turn, u.move = firm(base, u.body, f.turn, f.move, pins)
            u.fit = Fit(base, u.body, u.turn, u.move, pins=pins)
            no = verdict([u.fit])                                          # those placed before it in this round have a say too
            why[u] = no and no + helps(base, [u.fit])
            if no is None:
                known.append(u)
                rest.remove(u)
                watch.say(f"{u.body.name} fits on {base.name}: {u.fit}")
        if len(known) > n:
            watch(f"settles {', '.join(u.body.name for u in known)}")
            settle(known, told=told, watch=watch)
        gone = 0
        for u in [u for u in known if not u.fixed]:                        # all once more: what came later can speak against it, or show a second place for it
            others = [v for v in known if v is not u]
            if two := next((v for v in rest if several(v, u)), None):
                base = body(others)[1]
                why[u] = f"it fits here, but {two.body.name} went through more than one place that it fits. Settle first where {two.body.name} lies"
                asks[u] = [(base, Fit(base, u.body, u.turn, u.move))]
            elif find(others, u):
                continue
            known.remove(u)
            rest.append(u)
            out.add(u)                                                     # it does not come back in this run, or the two could go on for ever
            gone += 1
        if not gone:
            good[:] = [(u, u.turn, u.move, u.fit) for u in known]
        return rest and (len(known) > n or gone)

    good = [(u, u.turn, u.move, u.fit) for u in known]                     # as they were when each had last been looked at beside all others
    try:
        while round_():
            pass
    except Late as e:
        stays = [v for v in good if v[0] not in out]                       # what later spoke against one still does
        rest = [u for u in known + rest if all(u is not v[0] for v in stays)]
        known = [v[0] for v in stays]
        for u, turn, move, fit in stays:
            u.turn, u.move, u.fit = turn, move, fit
        for u in rest:
            asks.setdefault(u, [])
            why[u] = f"{why[u]}. {OVER} before it was looked at again" if why.get(u) else f"not done: {OVER.lower()}, at the step: {e}"
    return known, [(u, why[u], asks[u]) for u in rest]
