"""How far a phone lost its way during a long walk, second by second, and the walk put right by it. Used by
`missed.py align --drift` where there is a model or a placed walk; alone.py does it without.

ARKit's idea of where it is slides by an inch or two in a room, and by feet over some minutes outdoors or along glass. One place for the
whole walk is then right for no part of it. Here each few seconds of the recording get a small move of their own, so that their depth
comes to lie on known surfaces: the model of the house, or a walk that is placed. Neighbouring seconds may differ only a little, so
seconds that see nothing known go with those beside them.

A long wall says how far away it is, and nothing about where along it one stands. Where it is uneven, or drawn a few degrees askew here and
there, or has a tank's door before it, it seems to: hundreds of maps make much of such small slopes, and may pull the walk along by half a
foot. A wall that truly bends does the same and is right, and from here the two look alike. So the walk goes where the slopes ask it to, but
such a move is said to be not held: held is what enough upright surfaces hold that face at least 30 degrees off the wall that a map sees most of."""
import numpy as np

import fusion

EVERY = 3.0                                 # seconds between two moves; in between they blend
SLIDES = .25, .25, .08, np.radians(.7)      # what x, y, z (feet) and the turn usually change by from one to the next
MAPS, POINTS = 1.5, 400                     # maps a second, and points of each, that are laid on what is known
STARTS, GAIN = (.7, 1.5, 3.), .04           # feet: how far to look for what is known, and how much more has to lie on it before looking farther counts
REACH = 2., 1.5, 1., .7, .5, .4, .3, .3, .3, .3
ALIKE = np.radians(15)                      # surfaces that differ by less look one way
LEAST, ASKEW = .05, .5                      # a map is held in a direction of the plan if this share of its upright points look along it, to within 60 degrees: this is the cosine
LARGE = .3                                  # feet: a move to be looked at in a photo
THIN = 100                                  # points of each map are enough to find how far to look
WORTH, OFF = 25, .12                        # a map counts for as many free readings, each good to as many feet
MOST = 4800                                 # moves at most: four hours. A walk may come from anybody, and its seconds say anything


def looks(s, world, place, rate=MAPS):
    """Depth maps all along the walk, thinned, in house feet: second, eye, points and the way that each looks"""
    has = "frames.jsonl" in s.names and "depth.bin" in s.names
    maps = fusion.stream_maps(s, world, rate=rate) if has else fusion.still_maps(s, world)
    rng, out = np.random.default_rng(0), []
    for m in maps:
        p, n, w = m.points()
        if len(p) < 50:
            continue
        i = rng.choice(len(p), min(POINTS, len(p)), False)
        q, v = p[i] @ m.T[:3, :3].T + m.T[:3, 3], n[i] @ m.T[:3, :3].T
        out.append((m.t, place.points(m.T[:3, 3]), place.points(q), place.ways(v)))
    out.sort(key=lambda r: r[0])
    return out


def main_ways(N):
    """The way that each surface faces, or its opposite, as one of a few: the commonest first, and all within ALIKE of it are the same"""
    q = N * np.where(N @ [1, .0123, .00456] < 0, -1, 1)[:, None]
    _, cell, many = np.unique(np.round(np.nan_to_num(q) * 15).astype(int) @ [1024, 32, 1], return_inverse=True, return_counts=True)
    mean = np.stack([np.bincount(cell, q[:, i]) for i in range(3)], 1)
    mean /= np.maximum(np.linalg.norm(mean, axis=1), 1e-9)[:, None]
    of, ways = np.full(len(many), -1), []
    while (of < 0).any():
        first = np.where(of < 0, many, 0).argmax()
        w = mean[first]
        of[(of < 0) & (abs(mean @ w) > np.cos(ALIKE))] = len(ways)
        of[first] = len(ways)                                              # also where it has no direction, or this would never end
        ways.append(w)
    return np.array(ways), of[cell]


def held_only(v, way, m, stand, ways):
    """The ways v that the matched points look, without the part along a direction of the plan in which their map is not held. Each map is asked about
    the way that most of it faces, and about that across it. way: which of the main ways each has; m: its map; stand: how much that stands upright each map saw"""
    plan = ways[:, :2] / np.maximum(np.linalg.norm(ways[:, :2], axis=1), 1e-9)[:, None]
    level = np.hypot(v[:, 0], v[:, 1]) > ASKEW
    main = np.bincount(m[level] * len(ways) + way[level], minlength=len(stand) * len(ways)).reshape(len(stand), -1).argmax(1)
    out = v * [0, 0, 1]
    for d in (plan[main], plan[main][:, ::-1] * [-1, 1]):
        part = np.einsum("ij,ij->i", v[:, :2], d[m])
        holds = np.bincount(m, abs(part) > ASKEW, len(stand)) > LEAST * stand
        out[:, :2] += (part * holds[m])[:, None] * d[m]
    return out


def find(maps, V, N):
    """V, N: points on what is known, and the way they look. Gives the moves as Place takes them (second, x, y, z, turn); the share of what each
    map saw of upright surfaces that lies on what is known, before and after (nan where it saw none: a floor fits anywhere); and how strongly each move was held by what it saw, as 4 x 4 for x, y, z and turn: along a direction with under 1 it goes by its neighbours.

    Looking far for the known surfaces finds a slide of feet, but also the wrong wall, and where the walk saw rooms that nobody knows, any wall. So it
    looks near by first, and farther only as long as clearly more of the walk comes to lie on what is known."""
    from scipy.linalg import solveh_banded
    from scipy.spatial import cKDTree
    good = np.isfinite(V).all(1) & (abs(np.linalg.norm(N, axis=1) - 1) < .01)      # a triangle without a surface looks nowhere
    V, N = V[good], N[good]
    if not len(V):
        raise SystemExit("nothing that is known has a surface: no drift can be followed on it")
    T = np.array([m[0] for m in maps])
    if not all(np.isfinite(v).all() for m in maps for v in m[1:]):
        raise SystemExit("the depth maps hold points that are no numbers: no drift can be followed through that")
    if not np.ptp(T):
        raise SystemExit("all depth maps are of one second: there is no walk to follow a drift through")
    if not (np.isfinite(T).all() and np.ptp(T) <= (MOST - 1) * EVERY):
        raise SystemExit(f"the seconds of the depth maps are no numbers, or lie more than {(MOST - 1) * EVERY / 3600:.0f} hours apart: no drift can be followed through that")

    def points(most):
        """The map of each point, its eye, the point, the way it looks, and how many the map has; about so many of a map at most"""
        every = [max(1, len(m[2]) // most) for m in maps]
        many = np.array([len(m[2][::e]) for m, e in zip(maps, every)])
        of = np.repeat(np.arange(len(maps)), many)
        return of, np.array([m[1] for m in maps])[of], np.concatenate([m[2][::e] for m, e in zip(maps, every)]), np.concatenate([m[3][::e] for m, e in zip(maps, every)]), many
    at = np.linspace(T[0], T[-1], max(2, int(np.ceil((T[-1] - T[0]) / EVERY)) + 1))
    n = len(at)
    i = np.clip(np.searchsorted(at, T, "right") - 1, 0, n - 2)
    b = (T - at[i]) / (at[i + 1] - at[i])
    tree, x = cKDTree(np.c_[V, N * 1.5]), np.zeros((n, 4))
    ways, way = main_ways(N)
    slides = np.array(SLIDES) * np.sqrt((at[1] - at[0]) / EVERY)

    def moved(x, seen):
        of, eye, P, W, _ = seen
        m = ((1 - b)[:, None] * x[i] + b[:, None] * x[i + 1])[of]
        c, s, d = np.cos(m[:, 3]), np.sin(m[:, 3]), P - eye
        turn = lambda v: np.c_[v[:, 0] * c - v[:, 1] * s, v[:, 0] * s + v[:, 1] * c, v[:, 2]]
        return turn(d) + eye + m[:, :3], turn(W)

    def near(x, r, seen):
        p, w = moved(x, seen)
        d, j = tree.query(np.c_[p, w * 1.5], distance_upper_bound=r * 1.4, workers=-1)
        ok = np.flatnonzero(np.isfinite(d))
        j = j[ok]
        e = np.einsum("ij,ij->i", V[j] - p[ok], N[j])
        k = (np.einsum("ij,ij->i", w[ok], N[j]) > .93) & (abs(e) < r)
        return ok[k], j[k], e[k], p

    def laid(x, far, seen, reach):
        for r in reach:
            for _ in range(3 if r > .5 else 2):
                x = step(x, r, far, seen)
        return x

    def asks(x, r, seen, held=False):
        """What the maps ask of the moves: blocks on the diagonal, beside it, and the right side. held: only by what holds"""
        of, eye, _, W, many = seen
        D, E, g = np.zeros((n, 4, 4)), np.zeros((n - 1, 4, 4)), np.zeros((n, 4))
        k, j, e, p = near(x, r, seen)
        u, v, m = p[k] - eye[k], N[j], of[k]
        if held:
            v = held_only(v, way[j], m, np.bincount(of, np.hypot(W[:, 0], W[:, 1]) > ASKEW, len(maps)), ways)
        J = np.c_[v, u[:, 0] * N[j, 1] - u[:, 1] * N[j, 0]]
        w = 1 / (1 + (e / max(r / 3, OFF)) ** 2) * (WORTH / many[m]) / max(OFF, r / 4) ** 2
        JJ = np.zeros((len(maps), 4, 4))
        np.add.at(JJ, m, J[:, :, None] * J[:, None, :] * w[:, None, None])
        Je = np.stack([np.bincount(m, J[:, c] * w * e, len(maps)) for c in range(4)], 1)
        for a, wa in ((i, 1 - b), (i + 1, b)):
            np.add.at(g, a, Je * wa[:, None])
            np.add.at(D, a, JJ * (wa * wa)[:, None, None])
        np.add.at(E, i, JJ * ((1 - b) * b)[:, None, None])
        return D, E, g

    def step(x, r, far, seen):
        D, E, g = asks(x, r, seen)
        stiff, zero = np.diag(1 / slides ** 2), .1 / np.array([far, far, far, np.radians(5)]) ** 2      # weakly: no move where nothing asks for one
        D[:-1] += stiff; D[1:] += stiff; E -= stiff
        D += np.diag(zero)
        for q in range(n - 1):
            g[q] -= stiff @ (x[q] - x[q + 1]); g[q + 1] -= stiff @ (x[q + 1] - x[q])
        band = np.zeros((8, 4 * n))         # a move is tied to its two neighbours only: the upper diagonals, as solveh_banded takes them
        for r in range(4):
            for c in range(4):
                band[3 + r - c, 4 + c::4] = E[:, r, c]
                if c >= r:
                    band[7 + r - c, c::4] = D[:, r, c]
        return x + solveh_banded(band, (g - zero * x).ravel()).reshape(n, 4)

    def lies(x, seen):
        of, _, _, W, many = seen
        walls = abs(W[:, 2]) < .7
        saw = np.bincount(of, walls, len(maps))
        k, _, e, _ = near(x, .5, seen)
        with np.errstate(invalid="ignore"):
            return np.where(saw * 20 >= many, np.bincount(of[k], walls[k] & (abs(e) < .15), len(maps)) / saw, np.nan), saw

    def whole(x, seen):
        share, saw = lies(x, seen)
        return float(np.nansum(share * saw) / max(saw[~np.isnan(share)].sum(), 1))
    few, best = points(THIN), None
    for far in STARTS:
        y = laid(x, far, few, [far, *(r for r in REACH[:-4] if r < far)])
        lie = whole(laid(y, far, few, REACH[-4:]), few)
        if best is None or lie > best[0] + GAIN:
            best = lie, y, far
    every = points(POINTS)
    y = laid(best[1], best[2], every, REACH[-4:])       # from before the last rounds: each one more lets the walk creep on along a wall
    held = asks(y, REACH[-1], every, held=True)[0]
    return np.c_[at, y], T, lies(x, every)[0], lies(y, every)[0], held * slides[:, None] * slides


def loose(held):
    """What nothing in view held of a move: x, y, a direction of the plan that is neither, z, turn"""
    strong, ways = np.linalg.eigh(held[:2, :2])
    angle = np.degrees(np.arctan2(ways[1, 0], ways[0, 0])) % 180
    plan = [] if strong[0] >= 1 else ["x", "y"] if strong[1] < 1 else ["x"] if min(angle, 180 - angle) < 10 else ["y"] if abs(angle - 90) < 10 else [f"along {angle:.0f} degrees"]
    return plan + [a for a, i in (("z", 2), ("turn", 3)) if held[i, i] < 1]


def say(moves, T, before, after, held, photos=(), alone=False):
    """alone: the walk was laid on itself, not on what is known. photos: (number, second). Beside each large move stands the one to look at, held or not: what is known can be wrong too"""
    print(f"  second       x       y       z    turn   walls {'that agree' if alone else 'on it'}: before  after   (feet, degrees; a move not held goes by its neighbours, or by small slopes of a wall, and may be wrong. Along 30 degrees: from x toward y)")
    half, free = (moves[1, 0] - moves[0, 0]) / 2, 0
    for (at, x, y, z, turn), strong in zip(moves, held):
        k = (abs(T - at) <= half) & ~np.isnan(before)
        what = loose(strong)
        free += any(w not in ("z", "turn") for w in what)
        print(f"{at:8.0f} {x:+7.2f} {y:+7.2f} {z:+7.2f} {np.degrees(turn):+7.2f}" + (f"{100 * before[k].mean():18.0f}% {100 * after[k].mean():5.0f}%" if k.any() else f"{'no wall seen again' if alone else 'no wall seen':>25}") + (f"   not held: {', '.join(what)}" if what else "") + (f"   LOOK AT photo {min(photos, key=lambda p: abs(p[1] - at))[0]}" if photos and (any(w not in ("z", "turn") for w in what) if alone else np.linalg.norm([x, y, z]) > LARGE) else ""))
    if photos and alone and free:
        print("Moves that are not held have the nearest photo beside them. Measure a corner or a door edge in it with point, with this walk.npz, and again in a photo of the same thing from another time: both have to give one place")
    if photos and not alone and (np.linalg.norm(moves[:, 1:4], axis=1) > LARGE).any():
        print(f"Moves of over {LARGE} ft have the nearest photo beside them. Lay the model over it, with this walk.npz and with the place as it was, and keep what fits a corner or a door better: roomcapture.py over")
    if free:
        print(f"{free} of {len(moves)} moves were not held in every direction of the plan, as beside one long wall: along that they are a guess, from the moves around them or from small slopes of the wall, and may be off by half a foot and more. Check such a stretch with a photo that shows a corner or a door")


# ---- one height, or two: a jump of the phone, or a step or ramp of the floor

CELL, JUMP, STEP = .2, .07, .45             # metres: a piece of floor, the least that counts, and the most between two floors that may be one


def level_looks(s, world):
    """Second, and the floor that each depth map shows: level points well below the phone, in metres of the capture. None without a recording."""
    if not {"frames.jsonl", "depth.bin"} <= set(s.names):
        return None
    out = []
    for m in fusion.stream_maps(s, world, rate=2):
        p, n, _ = m.points()
        p, up = p @ m.T[:3, :3].T + m.T[:3, 3], n @ m.T[1, :3]
        p = p[(up > .97) & (p[:, 1] < m.T[1, 3] - .7) & (np.linalg.norm(p - m.T[:3, 3], axis=1) < 4)]
        if len(p) >= 100:
            out.append((m.t, p))
    return out


def jumped(looks):
    """(second, metres) where the same floor lies at another height afterwards, or None. The floor before is only that of the last two minutes."""
    if not looks:
        return None
    rows = []
    for t, p in looks:
        c, i = np.unique(np.floor(p[:, [0, 2]] / CELL).astype(int), axis=0, return_inverse=True)
        n = np.bincount(i.ravel())
        rows.append(np.c_[np.full(len(c), t), c, np.bincount(i.ravel(), p[:, 1]) / n][n >= 4])
    R = np.concatenate(rows)
    _, of = np.unique(R[:, 1:3], axis=0, return_inverse=True)
    of, best = of.ravel(), None
    for t in np.unique(R[:, 0])[1:]:
        was, now = (R[:, 0] < t) & (R[:, 0] > t - 120), (R[:, 0] >= t) & (R[:, 0] < t + 120)
        with np.errstate(invalid="ignore"):
            a, b = (np.bincount(of[k], R[k, 3], of.max() + 1) / np.bincount(of[k], minlength=of.max() + 1) for k in (was, now))
        d = (b - a)[np.isfinite(b - a)]
        d = d[abs(d) < STEP]
        # Most of what is seen again has to agree, or it is what lies on the floor.
        if len(d) >= 20 and abs(np.median(d)) > JUMP and np.mean(abs(d - np.median(d)) < JUMP / 2) > .7 and (best is None or abs(np.median(d)) > abs(best[1])):
            best = float(t), float(np.median(d))
    return best


def both(looks, low, high):
    """Seconds at which one depth map shows the floor at both heights. It is taken at once, so no jump of the phone can be in it."""
    third = (high - low) / 3
    return [t for t, p in looks if min((abs(p[:, 1] - low) < third).sum(), (abs(p[:, 1] - high) < third).sum()) >= 100]


def say_heights(s, world, heights):
    """heights: of the floors that were found, in metres of the capture"""
    looks, ft = level_looks(s, world), 1 / .3048
    if not looks:
        return
    if j := jumped(looks):
        marks = [t.id for t in s.stills.values() if t.world == world and t.kind != "context"], [t.id for t in s.stills.values() if t.world == world and t.kind != "context" and t.t >= j[0]]
        first = marks[1][0] if marks[1] else "none"
        print(f"  THE PHONE'S HEIGHT JUMPED by {j[1] * ft:+.2f} ft at about second {j[0]:.0f}: the same floor lies that much {'higher' if j[1] > 0 else 'lower'} afterwards. The first mark after it: {first}. "
              "One height is not right for the whole walk: missed.py align --drift lays each part on the model")
    for low, high in zip(heights, heights[1:]):
        if not .08 < high - low < STEP or j and abs(abs(j[1]) - (high - low)) < .04:
            continue
        seen = both(looks, low, high)
        print(f"  the floors at y={low:.3f} and y={high:.3f}, {(high - low) * ft:.2f} ft apart: " + (
            f"a real step or ramp, as {len(seen)} depth maps show both at once, the first at second {seen[0]:.1f}" if len(seen) > 1 else
            "NOT KNOWN whether that is a step or the phone's height jumped: no depth map shows both at once, and no floor was seen again at the other height. Look at the video where one goes over into the other"))
