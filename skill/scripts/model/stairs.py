"""Stairs as they are built: treads with a nose, risers, boards along the walls, and an underside that climbs along, also where they turn."""
import numpy as np
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

import solids as S

RISER = .06  # feet thick


class Climb:
    """the steps of one stair. The slope is the one through the front edges of the treads: at the edge of step k it is k risers up."""

    def __init__(self, edges, outlines, z0, rise, free=None):
        """free: of each step, the line along which it stands free, and how far its tread goes out over the rest there"""
        self.edges = [tuple(np.array(c, float) for c in e) for e in edges]
        (a, b), (c, d) = self.edges[-2:]
        self.edges.append((c + (c + d - a - b) / 2, d + (c + d - a - b) / 2))  # where the upper floor would begin
        self.outlines, self.z0, self.rise, self.free = outlines, z0, rise, free or [None] * len(outlines)

    def __len__(self):
        return len(self.outlines)

    def region(self, k, front=0., back=0., nose=None):
        """the plan of step k (from 1), from its edge moved up the stairs by front to the next edge moved by back. What stands free is moved in as far; with nose, for what is under the tread, by as much less as it goes out less there"""
        g = self.outlines[k - 1].intersection(S.beyond(*self.edges[k - 1], front))
        if self.free[k - 1]:
            line, over = self.free[k - 1]
            by = front if nose is None or over is None else front - nose + over
            g = g.difference(LineString(line).buffer(by, cap_style="flat", join_style="mitre")) if by > 0 else g
        if k == len(self):
            return g
        ahead = S.beyond(*self.edges[k], back)
        if self.outlines[k] is not self.outlines[k - 1] and self.free[k - 1]:  # a wide step may go on beside the next flight
            ahead = ahead.intersection(self.outlines[k])
            if self.free[k] and self.free[k][1]:
                ahead = ahead.difference(LineString(self.free[k][0]).buffer(self.free[k][1], cap_style="flat", join_style="mitre"))
        return g.difference(ahead)

    def straight(self, k):
        """is its edge parallel to the next?"""
        a, b = (q - p for p, q in self.edges[k - 1:k + 1])
        return abs(a[0] * b[1] - a[1] * b[0]) < 1e-6 * np.linalg.norm(a) * np.linalg.norm(b)

    def count(self, k, x, y, shift=0.):
        """how many risers up the slope is at a place on step k; shift moves the slope that far up the stairs"""
        def off(e):
            d = (e[1] - e[0]) / np.linalg.norm(e[1] - e[0])
            return (x - e[0][0]) * d[1] - (y - e[0][1]) * d[0] - shift
        a, b = max(0., off(self.edges[k - 1])), max(0., -off(self.edges[k]))
        return k + (a / (a + b) if a + b > .02 else 0)  # where the edges meet in the turn it is lowest, so that the undersides close

    def height(self, x, y):
        k = min(range(1, len(self) + 1), key=lambda k: self.region(k).distance(Point(x, y)))
        return self.z0 + self.rise * self.count(k, x, y)


def build(h, s, climb, node):
    n, z0, rise = h.number, climb.z0, climb.rise
    thick, nose, drop = n(s["tread"]["thick"]), n(s["tread"]["nose"]), n(s.get("under", 1))
    if drop < rise + thick:
        raise ValueError(f"under is the thickness of the stairs, measured down from the edges of the treads: at least {rise + thick:.2f}")
    soft, molding = n(s["tread"].get("round", 0)), s["tread"].get("molding")
    treads, risers, body = [], [], []
    for k in range(1, len(climb) + 1):
        top, back = z0 + rise * k, nose + .02
        treads.append(S.prism(climb.region(k, soft, back), top - thick, top))
        if soft:
            treads.append(S.prism(climb.region(k, 0, back), top - thick + soft, top - soft))
        if molding:
            treads.append(S.prism(climb.region(k, n(molding["back"]), back), top - thick - n(molding["high"]), top - thick))
        risers.append(S.prism(climb.region(k, nose, nose, nose).difference(climb.region(k, nose + RISER, nose, nose)), top - rise - (.02 if k > 1 else 0), top - thick + .01))
        behind = nose + RISER / 2  # the underside begins in the riser
        under = lambda x, y: min(top - thick - .05, max(z0, z0 + rise * climb.count(k, x, y, behind) - drop))
        plan = climb.region(k, behind, behind, nose)
        body.append(S.prism(plan if climb.straight(k) else plan.segmentize(.3), under, top - thick + .01))  # in a turn it is no plane: short sides keep it near its riser
    extras = dict(conf=s["conf"])
    h.add(f"{node}-treads", node, S.union(treads), s.get("material", "stair"), **extras)
    h.add(f"{node}-risers", node, S.union(risers) - S.union(treads), s["tread"].get("risers", "white"), **extras)
    h.add(f"{node}-underside", node, S.union(body) - S.union(treads) - S.union(risers), "wall", **extras)


def build_boards(h, s, climb, node):
    """the boards along the walls; a line is the two ends of a wall, or one whose board is given point by point"""
    n, b, boards = h.number, s["boards"], []
    bead = [*map(n, b["bead"])] if "bead" in b else None  # along its upper edge: how high it is, and how far it stands out from the board

    def plates(p, d, side, top, low):
        yield S.plate(p, d, side, top + low[::-1], -.03, thick)
        if bead:
            yield S.plate(p, d, side, top + [(t, z - bead[0]) for t, z in top[::-1]], -.03, thick + bead[1])
    high, thick, deep = n(b["high"]), n(b.get("thick", .07)), n(b.get("deep", climb.rise * 1.2))
    for line in b["lines"]:
        if isinstance(line, dict):
            p, q = map(np.array, h.points(line["line"]))
            d = (q - p) / np.linalg.norm(q - p)
            side = np.array([-d[1], d[0]]) * (1 if line["side"] == "left" else -1)
            at = [[*map(n, a)] for a in line["at"]]  # feet along, risers up, and how high over that where it is not `high`
            slope = [(a[0], climb.z0 + climb.rise * a[1]) for a in at]
            top = [(t, z + (a[2] if len(a) > 2 else high)) for (t, z), a in zip(slope, at)]
            boards += plates(p, d, side, top, [(t, max(climb.z0, z - deep)) for t, z in slope])
        else:
            boards += plates(*board(climb, *h.points(line), high, deep, n(s["to"])))
    at = b.get("node", {})
    h.add(at.get("name", f"{node}-boards"), at.get("parent", node), S.union(boards).simplify(.001), b.get("material", "white"), conf=b.get("conf", s["conf"]))


def board(climb, p, q, high, deep, most):
    """where a board on the wall from p to q stands, its upper edge high over the slope through the edges of the treads, and its lower one hidden in the steps"""
    p, q = np.array(p), np.array(q)
    long = np.linalg.norm(q - p)
    d, wall = (q - p) / long, LineString([p, q])
    side = np.array([-d[1], d[0]])
    if not unary_union(climb.outlines).buffer(.01).contains(Point(p + d * long / 2 + side * .1)):
        side = -side
    at = {0., long}
    for a, b in climb.edges[:len(climb)]:  # the slope bends where the edge of a tread meets the wall
        c = wall.intersection(LineString([a - (b - a) * .02, b + (b - a) * .02]))
        if isinstance(c, Point) and not c.is_empty:
            at.add(float((np.array(c.coords[0]) - p) @ d))
    line = [(t, climb.height(*(p + d * min(max(t, .001), long - .001) + side * .01))) for t in sorted(at)]
    return p, d, side, [(t, min(z + high, most)) for t, z in line], [(t, max(climb.z0, min(z, most) - deep)) for t, z in line]
