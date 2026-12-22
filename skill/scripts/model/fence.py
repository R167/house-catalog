"""A fence: posts, boards, a rail and a cap on top of them, and its gates."""
import numpy as np
from shapely.geometry import Polygon

import solids as S
from limits import within

POSTS = dict(wide=.33, into=.8, up=0.)
BOARDS = dict(wide=.46, gap=.04, thick=.07)
CAP = dict(wide=.46, thick=.12, over=.1, gap=0.)
RAIL = dict(high=.15, deep=.3)
STRINGERS = dict(high=.3, thick=.12, over=.5)
LOOSE = .04  # feet between a gate and each of its posts
PROUD = .02  # a post stands this far out over the boards
HANGS, BURIED = .6, .3  # feet between the boards and the ground that are worth a word


class Bay:
    """from one post to the next; heights are functions of the feet along it"""

    def __init__(self, h, p, q, b, side):
        self.p, self.q, self.gate = np.array(p), np.array(q), b.get("kind") == "gate"
        self.hinge = b.get("hinge", "start")
        self.long = float(np.linalg.norm(self.q - self.p))
        self.d = (self.q - self.p) / self.long
        self.side = np.array([-self.d[1], self.d[0]]) * (1 if side == "left" else -1)
        self.top, self.bottom = (self.line([h.number(v) for v in (b[k] if isinstance(b[k], list) else [b[k]] * 2)]) for k in ("top", "bottom"))

    def line(self, ends):
        return lambda s: float(ends[0] + (ends[1] - ends[0]) * s / self.long)

    def piece(self, s0, s1, t0, t1, low, high):
        """a board from s0 to s1 along the bay and from t0 to t1 to its side, between two heights that run along it"""
        at = lambda f: lambda x, y: f((np.array([x, y]) - self.p) @ self.d)
        return S.prism(Polygon([self.p + self.d * s + self.side * t for s, t in ((s0, t0), (s1, t0), (s1, t1), (s0, t1))]), at(low), at(high))


class Fence:
    def __init__(self, h, f):
        given = lambda key, default: {k: h.number(v) for k, v in (default | f.get(key, {})).items()}
        self.posts, self.boards, self.stringers = given("posts", POSTS), given("boards", BOARDS), given("stringers", STRINGERS)
        self.cap = given("cap", CAP) if "cap" in f else None
        self.rail = given("rail", RAIL) if "rail" in f else None
        self.half = self.posts["wide"] / 2
        self.face = self.half - PROUD  # of the boards
        self.back = self.face - self.boards["thick"]
        self.inner = self.back - self.stringers["thick"]
        self.points = h.points([f["from"], *(b["to"] for b in f["bays"])])
        self.bays = [None if b.get("kind") == "gap" else Bay(h, p, q, b, f.get("side", "left")) for p, q, b in zip(self.points, self.points[1:], f["bays"])]

    def stand(self, b, s0, s1, low, high):
        """boards side by side, as near to their width as fits"""
        gap = self.boards["gap"]
        count = max(1, round(within("copies", (s1 - s0 + gap) / max(self.boards["wide"] + gap, 1e-9), "the boards of one bay of a fence")))
        pitch = (s1 - s0 + gap) / count
        return [b.piece(s0 + pitch * k, s0 + pitch * (k + 1) - gap, self.back, self.face, low, high) for k in range(count)]

    def across(self, b, s0, s1, top):
        """the two boards behind that hold the others"""
        high, over = self.stringers["high"], self.stringers["over"]
        return [b.piece(s0, s1, self.inner, self.back + .01, z, lambda s, z=z: z(s) + high) for z in (lambda s: b.bottom(s) + over, lambda s: top(s) - high - .02)]

    def gate(self, b):
        high = self.stringers["high"]
        s0, s1 = self.half + LOOSE, b.long - self.half - LOOSE
        a, c = (s0, s1) if b.hinge == "start" else (s1, s0)  # the brace climbs from the hinges
        low, up, wide = b.bottom(a) + self.stringers["over"] + high, b.top(c) - high, high * np.sign(c - a)
        brace = S.plate(b.p, b.d, b.side, [(a, low - .02), (a + wide, low - .02), (c, up), (c - wide, up)], self.inner, self.back + .01)
        return S.union([*self.stand(b, s0, s1, b.bottom, b.top), *self.across(b, s0, s1, b.top), brace])

    def bay(self, k):
        b, half, cap, rail = self.bays[k], self.half, self.cap, self.rail
        s0, s1, out, top = half - .01, b.long - half + .01, [], b.top
        if cap:
            def ends(other, there, here):
                """does this cap end at the post, as the next one is higher and lies on it?"""
                return other is not None and not other.gate and other.top(there) > b.top(here) + 1e-6
            before, after = self.bays[k - 1] if k else None, self.bays[k + 1] if k + 1 < len(self.bays) else None
            c0 = s0 if ends(before, before.long if before else 0, 0) else -half - cap["over"]
            c1 = s1 if ends(after, 0, b.long) else b.long + half + cap["over"]
            under = lambda s: b.top(s) - cap["thick"]
            out.append(b.piece(c0, c1, -cap["wide"] / 2, cap["wide"] / 2, under, b.top))
            top = lambda s: under(s) - (cap["gap"] or -.01)
            if cap["gap"] and b.long > 4:  # open under the cap, with a block in the middle of a long one
                mid = b.long / 2
                out.append(b.piece(mid - half, mid + half, -half, half, lambda s: top(s) - .01, lambda s: under(s) + .01))
        boards = top
        if rail:
            out.append(b.piece(s0, s1, half - rail["deep"], half, lambda s: top(s) - rail["high"], top))
            boards = lambda s: top(s) - rail["high"] + .01
        gap = self.boards["gap"]
        return out + self.stand(b, s0 + gap, s1 - gap, b.bottom, boards) + self.across(b, s0, s1, boards)

    def post(self, k):
        """from under the ground up to the cap, or as far over the top as said"""
        beside = [(self.bays[j], s) for j, s in ((k - 1, 1), (k, 0)) if 0 <= j < len(self.bays) and self.bays[j]]
        if not beside:
            return S.EMPTY
        p, d = np.array(self.points[k]), beside[0][0].d * self.half
        lows, tops = [], []
        for b, end in beside:
            lows.append(b.bottom(end * b.long) - self.posts["into"])
            tops.append(b.top(end * b.long) + (self.posts["up"] if b.gate or not self.cap else .01 - self.cap["thick"]))
        return S.bar(p - d, p + d, self.posts["wide"], min(lows), max(tops))


def build(h, f):
    fence, node = Fence(h, f), f"feature_fence-{f['name']}"
    closed = [k for k, b in enumerate(fence.bays) if b and not b.gate]
    gates = [b for b in fence.bays if b and b.gate]
    solid = S.union([*(m for k in closed for m in fence.bay(k)), *map(fence.post, range(len(fence.points)))])
    material = f.get("material", "wood")
    h.add(node, "site", solid.simplify(.002), material, conf=f["conf"])
    for k, b in enumerate(gates):
        h.add(f"{node}-gate" + (f"-{k + 1}" if len(gates) > 1 else ""), node, fence.gate(b).simplify(.002), f.get("gate_material", material), conf=f["conf"])
    h.fences.append((f["name"], [(b.p + b.d * s, b.bottom(s)) for b in fence.bays if b for s in np.linspace(fence.half, b.long - fence.half, 5)]))


def on_the_ground(h):
    """where the boards hang over the ground or are in it, as lines to read"""
    tops = []
    for name, node in h.nodes.items():
        if node["solid"] is not None and (name.startswith("terrain_") or name.startswith("floor_") and h.nodes[node["parent"]]["parent"] == "site"):
            points, tris = S.to_mesh(node["solid"])
            t = points[tris]
            tops.append(t[np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])[:, 2] > 1e-6])
    if not tops:
        return
    t = np.concatenate(tops)
    a, u, v = t[:, 0], t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
    det = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
    for name, lows in h.fences:
        for (x, y), low in lows:
            w = np.array([x, y]) - a[:, :2]
            p, q = (w[:, 0] * v[:, 1] - w[:, 1] * v[:, 0]) / det, (u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]) / det
            z = (a[:, 2] + p * u[:, 2] + q * v[:, 2])[(p >= -1e-6) & (q >= -1e-6) & (p + q <= 1 + 1e-6)]
            z = z[z < low + 4]  # not a deck over it
            if not len(z):
                yield f"fence {name}: there is no ground under it at {x:.1f}, {y:.1f}"
            elif z.max() > low + BURIED:
                yield f"fence {name}: its boards are {z.max() - low:.2f} ft in the ground at {x:.1f}, {y:.1f}"
            elif z.max() < low - HANGS:
                yield f"fence {name}: its boards hang {low - z.max():.2f} ft over the ground at {x:.1f}, {y:.1f}"
