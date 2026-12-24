"""What may stand in the JSON files of a capture. A capture may come from anybody, so every value has a type, a range and a limit.

`read(shape, value, where)` gives back only what the shape names: a field that is used anywhere has to be named here first. What does not fit is refused and
not repaired. Files that are no JSON are checked where they are read: zip members, mesh.ply, depth and photos in roomcapture.py, depth.bin and video in fusion.py."""
import json
import math
import re

import numpy as np

WHOLE, TEXT = 1 << 28, 1 << 24                          # most bytes read at once, and of a JSON file that is one value
ROWS, FILES = 1_000_000, 20_000                         # rows of a file, files of a capture
SIDE, PIXELS = 20_000, 640 * 480                        # side of a picture, pixels of a depth map (the phone's has 256 x 192)
PHOTO = 50_000_000                                      # pixels of a photo: the phone's largest have 48 million
STRIP = 4                                               # how many times as long as wide a picture may be
FAR_AWAY, EXTENT = 1000, 200                            # metres from where the phone began, and from one end of the place to the other


class Broken(SystemExit):
    """Something in the capture that the app does not write."""


class NoCamera(Broken):
    """A photo whose camera or aim is no number. The phone writes that now and then, so such a photo is left out and the walk goes on."""


def refuse(where, v, why="is not what the app writes"):
    raise Broken(f"{where} {why}: {str(v)[:60]!r}")


# ---- shapes: each a function of a value and where it stands, that gives the value back or refuses it
def number(low, high):
    def f(v, where):
        return v if type(v) in (int, float) and low <= v <= high else refuse(where, v)          # nan is never within bounds
    return f


def whole(low, high):
    def f(v, where):
        return v if type(v) is int and low <= v <= high else refuse(where, v)
    return f


def match(pattern):
    def f(v, where):
        return v if isinstance(v, str) and re.fullmatch(pattern, v) else refuse(where, v)
    return f


def text(most):
    """Free text for people to read. It stays what somebody wrote: never a path, a command or an instruction. Control signs and those that turn the writing around become spaces."""
    def f(v, where):
        return "".join(c if c.isprintable() else " " for c in v[:most]) if isinstance(v, str) else refuse(where, v)
    return f


def yes_or_no(v, where):
    return v if isinstance(v, bool) else refuse(where, v)


def maybe(shape):
    """May be absent or null."""
    def f(v, where):
        return None if v is None else read(shape, v, where)
    return f


def many(shape, most, least=0):
    def f(v, where):
        if not isinstance(v, list) or not least <= len(v) <= most:
            refuse(where, v)
        return [read(shape, x, where) for x in v]
    return f


def frame(shape, *sides):
    """The same shape, for a picture that is not too large: no camera of a phone writes one that is a mere strip. `sides`: the fields that are its width and height, where it has names."""
    def f(v, where):
        v = read(shape, v, where)
        a, b = [v[k] for k in sides] if sides else v
        if a * b > PHOTO:
            refuse(where, v, f"is a picture of more than {PHOTO // 10 ** 6} million pixels")
        return v if max(a, b) <= STRIP * min(a, b) else refuse(where, v, f"is a picture more than {STRIP} times as long as wide")
    return f


def path(v, where):
    """A name that can only mean something inside the capture: no absolute path, no `..`, no hidden file, nothing that reads as an option."""
    if not isinstance(v, str) or len(v) > 200 or ".." in v or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*", v):
        refuse(where, v)
    return v


def pose(v, where):
    """A turn and a place, as a 4 x 4 matrix."""
    v = many(many(number(-FAR_AWAY, FAR_AWAY), 4, 4), 4, 4)(v, where)
    m = np.array(v, float)
    if abs(m[3] - [0, 0, 0, 1]).max() > 1e-6 or abs(m[:3, :3] @ m[:3, :3].T - np.eye(3)).max() > .01 or np.linalg.det(m[:3, :3]) < 0:
        refuse(where, v, "is no turn and place")
    return v


def lens(v, where):
    v = many(many(number(-1e5, 1e5), 3, 3), 3, 3)(v, where)
    if min(v[0][0], v[1][1]) < 10 or any(v[a][b] for a, b in ((0, 1), (1, 0), (2, 0), (2, 1))) or v[2][2] != 1:
        refuse(where, v, "is no lens")
    return v


def direction(v, where):
    v = point(v, where)
    return v if abs(math.hypot(*v) - 1) < .01 else refuse(where, v, "is no direction")


def aim(shape):
    """What is no use of leaves out this one photo, and not the whole walk."""
    def f(v, where):
        try:
            return read(shape, v, where)
        except Broken as e:
            raise NoCamera(str(e))
    return f


def lost(shape):
    """The same for what a row can do without, such as what the photo of a tap says once more: the row stays without it."""
    def f(v, where):
        try:
            return read(shape, v, where)
        except Broken:
            return None
    return f


def read(shape, v, where):
    if not isinstance(shape, dict):
        return shape(v, where)
    if not isinstance(v, dict):
        refuse(where, v)
    out = {k: read(s, v.get(k), f"{where}: {k}") for k, s in shape.items()}
    return {k: x for k, x in out.items() if x is not None}


point = many(number(-FAR_AWAY, FAR_AWAY), 3, 3)
time = number(-1e3, 1e6)                                # seconds since the session started
world = match(r"[A-Za-z0-9_-]{1,40}")
word = match(r"[A-Za-z0-9_ .,+@-]{0,60}")               # names that the app has for its own things
surface = maybe(word)
state = {"state": word}
HIT = {"position": maybe(point), "distance": maybe(number(0, FAR_AWAY)), "surface": surface}

share = maybe(number(-1, 1))
count = maybe(whole(0, 10 ** 7))
FEEDBACK = {"battery_start": share, "battery_end": share, "plugged_in": maybe(yes_or_no), "heat_start": maybe(word), "heat_end": maybe(word), "looks": count, "left_out": count,
            "look_ms_median": maybe(number(0, 1e6)), "look_ms_most": maybe(number(0, 1e6)), "off_s": maybe(number(0, 1e6)), "dots": count, "bright": count,
            "light_median": maybe(number(0, 1e6)), "light_least": maybe(number(0, 1e6)), "hints": count, "map": maybe(yes_or_no), "answer": maybe(word)}
SESSION = {"format": whole(1, 1), "id": match(r"[A-Za-z0-9_-]{1,80}"), "mode": word, "device": word, "os": word, "app": maybe({"version": word, "build": word}), "ended_t": maybe(time), "ended_cleanly": maybe(yes_or_no), "feedback": maybe(FEEDBACK), "note": maybe(text(2000)),
           "worlds": maybe(many({"id": world, "index": whole(0, 255), "t": time, "reason": word}, 256)), "files": maybe(many({"name": path}, FILES))}
EVENT = {"t": time, "type": word, "detail": maybe(text(500)), "world": maybe(world), "still": maybe(match(r"[A-Za-z0-9_-]{1,40}")), "hit": lost(maybe(HIT))}
POSE = {"t": time, "world": lost(world), "T": lost(pose)}
PHRASE = {"t0": time, "t1": time, "text": text(5000), "words": maybe(many({"t0": time, "t1": time, "w": text(200)}, 5000))}
PIN = {"t": time, "world": world, "T": pose, "T_refined": maybe(pose)}
PLANE = {"id": match(r"[A-Za-z0-9_-]{1,80}"), "world": world, "surface": surface, "center": point, "normal": direction, "boundary": many(point, 5000)}
FRAME = {"t": time, "world": world, "T": pose, "tracking": word, "K": maybe(lens), "size": maybe(frame(many(whole(16, 8192), 2, 2))), "video": maybe(whole(0, 999)), "pts": maybe(whole(0, 10 ** 12)),
         "exposure_s": maybe(number(0, 10)), "depth": maybe({"at": whole(0, 1 << 40), "bytes": whole(1, 8 * PIXELS)})}
STILL = {"id": match(r"[A-Za-z0-9_-]{1,40}"), "kind": word, "t": time, "world": world, "placement_trusted": yes_or_no, "tracking": state, "turn_rps": number(0, 1000), "upright_cw_deg": whole(0, 270), "hit": aim(maybe(HIT)),
         "photo": frame({"file": path, "width": whole(16, SIDE), "height": whole(16, SIDE), "source": word, "K": aim(lens), "T": aim(pose), "T_refined": aim(maybe(pose)), "exposure_s": maybe(number(0, 10))}, "width", "height"),
         "depth": maybe({"file": path, "confidence": maybe(path), "shape": frame(many(whole(8, PIXELS), 2, 2)), "K": aim(lens), "T": aim(pose)}),
         "check": aim(maybe({"world": point, "arkit_px": many(number(-1e6, 1e6), 2, 2)}))}


def parse(raw, where):
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as e:
        raise Broken(f"{where} cannot be read: {type(e).__name__}")


def place(p, what="the capture"):
    """Points in metres, if they can be a house: each a number, and not farther apart than the largest one."""
    if len(p) and not (np.isfinite(p).all() and np.ptp(p, axis=0).max() < EXTENT):
        raise Broken(f"{what} reaches over more than {EXTENT} m, or has points that are no numbers")
    return p


def pixels(wide, high, scale, most=40_000_000):
    """Pixels for one unit of length: `scale`, or fewer where the picture would get too large."""
    return min(scale, math.sqrt(most / max(wide * high, 1e-9)))
