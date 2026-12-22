"""Where a walk lies in the house: from metres, y up, as the phone counts them, to house feet, z up, and back.

A place comes from a file: the walk.npz of `missed.py align` or walls.py, or JSON of the catalog's record of the capture, whose
frame_x, frame_y, frame_z (feet) and frame_rotation (degrees, a compass on the plan) say the same."""
import json
import os
import zipfile

import numpy as np

FT = 1 / .3048
FIELDS = "frame_x", "frame_y", "frame_z", "frame_rotation"


class Place:
    """turn: radians to the left, seen from above. move: feet. held: the axes along which something fixed it in the house."""

    def __init__(self, turn, move, held="xyz", world=None):
        self.turn, self.move, self.held, self.world = float(turn), np.asarray(move, float), held, world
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

    def units(self):
        return "feet, in the house's frame, z up" if {"x", "y"} <= set(self.held) else "feet, z up, in the walk's own frame along its walls: x and y are NOT those of the house"

    def fields(self):
        """As the catalog has it. The compass turns the other way, and the walk's -Z is up the plan where it is not turned."""
        return dict(zip(FIELDS, [*(round(float(v), 3) for v in self.move), round(float(-np.degrees(self.turn)) % 360, 3) % 360]))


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
    try:
        with open(path, "rb") as f:
            start = f.read(2)
        if start == b"PK":
            with np.load(path) as z:
                word = lambda k: str(z[k]) if k in z else None
                turn, move, held, of, world_ = float(z["th"]), np.array(z["t"], float), word("held"), word("capture"), word("world")
        else:
            with open(path, encoding="utf-8") as f:
                v = _fields_in(json.load(f))
            if lacks := [k for k in FIELDS if not isinstance(v.get(k), (int, float)) or isinstance(v.get(k), bool)]:
                raise SystemExit(f"{path} lacks {', '.join(lacks)}: the capture has no place in the catalog yet. Make one with missed.py align")
            turn, move, held, of, world_ = -np.radians(v["frame_rotation"]), np.array([v[k] for k in FIELDS[:3]], float), None, None, None
    except (ValueError, KeyError, zipfile.BadZipFile):
        raise SystemExit(f"{path} is no place of a walk: give the walk.npz of missed.py align or of walls.py, or the capture's record from catalog_get as JSON")
    if move.shape != (3,) or not np.isfinite([turn, *move]).all():
        raise SystemExit(f"{path} has a place that is no numbers")
    if s is not None:
        if of and of != s.info["id"]:
            raise SystemExit(f"{path} is the place of another capture, {of}: this one is {s.info['id']}")
        world_ = world_ or s.main_world()
        if world and world != world_:
            raise SystemExit(f"{path} holds for world {world_} of the walk, and this is in world {world}: the two are not joined")
    return Place(turn, move, "xyz" if held is None else held, world_)


def save(path, place, s, p, n, c):
    """walk.npz, as missed.py reads it: the place, and the cloud in it"""
    np.savez(path, th=place.turn, t=place.move, P=place.points(p).astype("f4"), N=place.ways(n).astype("f4"), C=c, src=np.zeros(len(p), "u1"), held=place.held, capture=s.info["id"], world=place.world)
