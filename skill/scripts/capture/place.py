"""Where a walk lies in the house: from metres, y up, as the phone counts them, to house feet, z up, and back.

A place comes from a file: the walk.npz of `missed.py align` or walls.py, or JSON of the catalog's record of the capture, whose
frame_x, frame_y, frame_z (feet) and frame_rotation (degrees, a compass on the plan) say the same. frame_moves is the phone's drift."""
import json
import os
import zipfile

import numpy as np

FT = 1 / .3048
FIELDS = "frame_x", "frame_y", "frame_z", "frame_rotation"
MOVES, ROW, MOST = "frame_moves", ("second", "x", "y", "z", "turn"), 50     # the turn is a compass too; the catalog takes 50 rows


class Place:
    """turn: radians to the left, seen from above. move: feet. held: the axes along which something fixed it in the house.
    drift: what the phone lost on its way, from drift.py: rows of second, x, y, z in feet of the house, and turn in radians about where the camera was."""

    def __init__(self, turn, move, held="xyz", world=None, drift=None):
        self.turn, self.move, self.held, self.world, self.drift = float(turn), np.asarray(move, float), held, world, drift
        c, s = np.cos(self.turn), np.sin(self.turn)
        self.R = np.array([[c, 0, s], [s, 0, -c], [0, 1, 0]])                # x right, y up, z back, to x, y on the plan and z up; and turned

    def points(self, p):
        return np.asarray(p, float) @ self.R.T * FT + self.move

    def ways(self, n):
        return np.asarray(n, float) @ self.R.T

    def back(self, q):
        return (np.asarray(q, float) - self.move) / FT @ self.R

    def back_ways(self, n):
        return np.asarray(n, float) @ self.R

    def bent(self, T, t):
        """What takes the camera T of second t, in the capture's axes, to where it was: 4 x 4, from the left"""
        x, y, z, turn = (np.interp(t, self.drift[:, 0], self.drift[:, i]) for i in range(1, 5))
        c, s, D, o = np.cos(turn), np.sin(turn), np.eye(4), np.asarray(T, float)[:3, 3]
        D[:3, :3] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
        D[:3, 3] = o + self.back_ways([x, y, z]) / FT - D[:3, :3] @ o
        return D

    def slid(self):
        """The drift in the capture's own axes, the same wherever the walk lies in a house. Rounded, as a turn there and back leaves other last digits"""
        return (np.round(np.c_[self.drift[:, 0], self.back_ways(self.drift[:, 1:4]), self.drift[:, 4]], 6) + 0.).tolist()

    def moved(self, turn, move, held):
        """The same walk at another place: what the phone lost on its way goes with it"""
        c, s, d = np.cos(turn - self.turn), np.sin(turn - self.turn), self.drift
        return Place(turn, move, held, self.world, None if d is None else np.c_[d[:, 0], d[:, 1] * c - d[:, 2] * s, d[:, 1] * s + d[:, 2] * c, d[:, 3:]])

    def units(self):
        return "feet, in the house's frame, z up" if {"x", "y"} <= set(self.held) else "feet, z up, in the walk's own frame along its walls: x and y are NOT those of the house"

    def fields(self):
        """As the catalog has it. The compass turns the other way, and the walk's -Z is up the plan where it is not turned."""
        out = dict(zip(FIELDS, [*(round(float(v), 3) for v in self.move), round(float(-np.degrees(self.turn)) % 360, 3) % 360]))
        if self.drift is not None:
            out[MOVES] = [dict(zip(ROW, (round(float(v), k) + 0. for v, k in zip(r, (1, 2, 2, 2, 1))))) for r in thinned(self.drift * [1, 1, 1, 1, -180 / np.pi])]
            out[MOVES][0][ROW[0]] = max(0., out[MOVES][0][ROW[0]])         # the first picture can be from just before the walk began
        return out


def thinned(rows, off=.02):
    """The rows that say the same to a quarter of an inch and a tenth of a degree, going straight from one to the next; to more where that is too many"""
    unit = np.array([1, 1, 1, .2])
    keep, todo = {0, len(rows) - 1}, [(0, len(rows) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        r = rows[a + 1:b]
        share = ((r[:, 0] - rows[a, 0]) / (rows[b, 0] - rows[a, 0]))[:, None]
        far = (abs(r[:, 1:] - rows[a, 1:] * (1 - share) - rows[b, 1:] * share) * unit).max(1)
        if far.max() > off:
            i = a + 1 + int(far.argmax())
            keep.add(i)
            todo += [(a, i), (i, b)]
    return rows[sorted(keep)] if len(keep) <= MOST else thinned(rows, off * 1.3)


def _drift_in(v, path):
    """frame_moves of a record as Place takes it. A number that a row leaves out is 0, as in the catalog."""
    if v.get(MOVES) is None:
        return None
    try:
        return np.array([[float(r["second"]), *(float(r.get(k) or 0) for k in ROW[1:])] for r in v[MOVES]]) * [1, 1, 1, 1, -np.pi / 180]
    except (TypeError, KeyError, AttributeError):
        raise SystemExit(f"{path} has a {MOVES} that is no table of seconds")


def record(place, fit, others=()):
    """Lines that say how to keep the place in the catalog, for the 3D view and for the next one who needs it. Nothing where it is no place in the house."""
    if not {"x", "y"} <= set(place.held):
        return []
    return ["Its place for the catalog: catalog_apply to the capture, with dry_run first. Then the 3D view shows its photos, and nobody has to align it again:",
            "  " + json.dumps({"attrs": place.fields()}), f"  how well it fits: {fit}"] + [f"  not true of the photos {', '.join(others)}: they are in another world of the walk"] * bool(others)


def elsewhere(s, world):
    return [t.id for t in s.stills.values() if t.world != world]


def _fields_in(v):
    """the first thing in some JSON that has the four numbers"""
    todo = [v]
    while todo:
        v = todo.pop(0)
        if isinstance(v, dict):
            if any(k in v for k in FIELDS):
                return v
            todo += v.values()
        elif isinstance(v, list):
            todo += v
    return {}


def load(path, s=None, world=None):
    """The place in a file. With a capture it has to be that of the same one, and of the world that is asked about."""
    import share
    share.check(path)
    try:
        with open(path, "rb") as f:
            start = f.read(2)
        if start == b"PK":
            with np.load(path) as z:
                word = lambda k: str(z[k]) if k in z else None
                turn, move, held, of, world_ = float(z["th"]), np.array(z["t"], float), word("held"), word("capture"), word("world")
                drift = np.array(z["drift"], float) if "drift" in z else None
        else:
            with open(path, encoding="utf-8") as f:
                v = _fields_in(json.load(f))
            if lacks := [k for k in FIELDS if not isinstance(v.get(k), (int, float)) or isinstance(v.get(k), bool)]:
                raise SystemExit(f"{path} lacks {', '.join(lacks)}: the capture has no place in the catalog yet. Make one with missed.py align")
            turn, move, held, of, world_ = -np.radians(v["frame_rotation"]), np.array([v[k] for k in FIELDS[:3]], float), None, None, None
            drift = _drift_in(v, path)
    except (ValueError, KeyError, zipfile.BadZipFile):
        raise SystemExit(f"{path} is no place of a walk: give the walk.npz of missed.py align or of walls.py, or the capture's record from catalog_get as JSON")
    if move.shape != (3,) or not np.isfinite([turn, *move]).all():
        raise SystemExit(f"{path} has a place that is no numbers")
    if drift is not None and not (drift.ndim == 2 and drift.shape[1] == 5 and 0 < len(drift) < 10_000 and np.isfinite(drift).all() and (np.diff(drift[:, 0]) > 0).all()):
        raise SystemExit(f"{path} has a drift that is no table of seconds")
    if s is not None:
        if of and of != s.info["id"]:
            raise SystemExit(f"{path} is the place of another capture, {of}: this one is {s.info['id']}")
        world_ = world_ or s.main_world()
        if world and world != world_:
            raise SystemExit(f"{path} holds for world {world_} of the walk, and this is in world {world}: the two are not joined")
    p = Place(turn, move, "xyz" if held is None else held, world_, drift)
    if s is not None and drift is not None:
        s.bend(p)
    return p


def save(path, place, s, p, n, c):
    """walk.npz, as missed.py reads it: the place, and the cloud in it"""
    np.savez(path, th=place.turn, t=place.move, P=place.points(p).astype("f4"), N=place.ways(n).astype("f4"), src=np.zeros(len(p), "u1"), held=place.held, capture=s.info["id"], world=place.world, **({} if place.drift is None else {"drift": place.drift}), **({} if c is None else {"C": c}))
