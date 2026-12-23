"""For the tests: a capture of a few files, held in memory. Nothing is written, and what a camera sees is a few boxes.

Metres, y up, as the phone counts them. A camera looks along its -z."""
import base64
import io
import json
import zlib

import numpy as np
from PIL import Image

import needs
import roomcapture as rc
import synth

Session = rc.Session                                                       # also while a test puts something else in its place
LENS = [[300., 0, 199.5], [0, 300., 149.5], [0, 0, 1]]                    # of a picture of 400 x 300

# An invented picture of 1024 x 768, red at the upper left, green at the upper right and blue below, that a Mac's own encoder wrote: like the phone's, a grid of tiles of 512 x 512
TILED = zlib.decompress(base64.b64decode(
    "eNrVUmtIU1Ec/9/XnNNtplYsetoUpSithUpF0ywyEKMQyoK0u80d2NzlOs0U8qqFUB8sKLPHB82I3iWWrQc0gtK0D4lJpoUzCit6LO0hldk5984e1se+dLjn/p/nf37/3/8AgNHm3ibYrYgHvJzIlpCB1ohOlGvLQKtSFT9d4r"
    "S6c0FZs+wWhxjQQUC8G8YtowXl27CcahGttoCPwju0UHTMDOg6AbmdcoTDeytSTijWRGxYaZKHM+1FfAL85qT/5mT+5mT/dMo35InIQtSZ6CfASAty5uEgK9/AkLNUJBJEAce6kcC7sIzgXQ4xn3cU4wwaVBLpiXc4ELSDmZRA"
    "BYJVqUYH9q8+XJHABAhGoksmLUxAxYgojFqtJmRitMsphlx5QT6S7YevI8PDACFMHcY12UyFUqOjJIEhGQz5sgVjPY5FpVLUuEAdS4O0vurKpKxEmlaBdBSnBadR3tyo1rR1hAATEpxjU+WAYivL6SqgFcEoglUEx5XTrGonwY"
    "wsuRg8RbFKMznI4eLJRNPkGmPDps9heVnhgNgMIeGScoTY7BQsr8qcKPZ92VYqUAFMhBPKKd8nk+rHv6ZY6vyOkBUn01PDCmo7kuuGPH0fM26EC10zxPf2kpLS5CSgUg6dOR11e+8uAMeIudpQuMGLRxXv8Uqt/dXdGAvTFMn1"
    "VM4nJN38wpjm3QVQVexhD8fuwZyUSaqjj3CInlMcnMWZgWv3aboMXpgeJIV2rpdgbX/YqekA/RejHy/7UlqZ1/DWpTdn4vGUxRpmnWgGWNemPTxXgqX6wBwS6zDsRhl21sm41bqC2nsJBPYA8+n59q7GmLOdG7/Z9m8WoFc6eO"
    "rlEkvzkkKT9MxaneB/12XYAkyQUXpt8ui9ACMNqrhjJtzL5FKf+on/OEGp26dpMfnw27xl5npT4gFKbwe9HMwB+mFt8O7rEoTUmEM92L2I0c9ZBcC3RT+OGDHF9GgWbji+0gv0Nb82OUWC+GlhQXgYwoIA6AryuJt/cD0h8siA"
    "DPqzt08YLNK2d9S/ePHqqQ849h9xbTCOftjUl5i/uOPAvakAmoEcrb7+jtzhc3V6pgSUNUnT1OsFTZxP2zIEMDta0j14g9/d5XB6E0CHJYC85j9G/h3meHah"))


def look(eye, target, hold=0):
    """The pose of a camera; hold: degrees clockwise that make its picture upright"""
    f = rc.unit(np.subtract(target, eye).astype(float))
    right = rc.unit(np.cross(f, rc.UP))
    up, r = np.cross(right, f), np.radians(hold)
    y = np.cos(r) * up + np.sin(r) * right
    T = np.eye(4)
    T[:3, 0], T[:3, 1], T[:3, 2], T[:3, 3] = np.cross(y, -f), y, -f, eye
    return T


def small(K, size, w, h):
    """The lens for the same view in w x h pixels"""
    K, (W, H) = np.array(K, float), size
    return np.array([[K[0, 0] * w / W, 0, (K[0, 2] + .5) * w / W - .5], [0, K[1, 1] * h / H, (K[1, 2] + .5) * h / H - .5], [0, 0, 1]])


def seen(K, T, w, h, boxes):
    """How far away, along the axis, a camera sees the nearest of the boxes (one corner, the opposite one); nan where there is none"""
    cam = rc.Camera(K, T, w, h)
    d = cam.unproject(*np.meshgrid(np.arange(w), np.arange(h)), 1.) - cam.origin
    z = np.full((h, w), np.inf)
    with np.errstate(divide="ignore", invalid="ignore"):
        for low, high in boxes:
            a, b = (np.array(low) - cam.origin) / d, (np.array(high) - cam.origin) / d
            near, far = np.nanmax(np.minimum(a, b), -1), np.nanmin(np.maximum(a, b), -1)
            z = np.where((near < far) & (near > 0), np.minimum(z, near), z)
    return np.where(np.isfinite(z), z, np.nan)


def still(id="0001", T=np.eye(4), boxes=None, world="w-a", t=1., hold=0, K=LENS, size=(400, 300), grid=(128, 96), picture=None, form="JPEG", **more):
    """The files of one photo. boxes: what its depth sees; picture: an array, or the bytes of a file, where somebody opens it; form: JPEG or HEIF"""
    T = np.asarray(T, float).tolist()
    name = f"stills/{id}.{'jpg' if form == 'JPEG' else 'heic'}"
    row = dict(id=id, kind="mark", t=t, world=world, placement_trusted=True, tracking=dict(state="normal"), turn_rps=.1, upright_cw_deg=hold,
               photo=dict(file=name, width=size[0], height=size[1], source="highres", K=np.array(K, float).tolist(), T=T))
    files = {name: picture if isinstance(picture, bytes) else b""}
    if picture is not None and not files[name]:
        if form == "HEIF":
            needs.heic()
        to = io.BytesIO()
        Image.fromarray(np.asarray(picture, "u1")).save(to, form, quality=95)
        files[name] = to.getvalue()
    if boxes is not None:
        k = small(K, size, *grid)
        z = seen(k, T, *grid, boxes)
        jump = lambda ax: abs(np.roll(z, 1, ax) + np.roll(z, -1, ax) - 2 * z) > .08
        row["depth"] = dict(file=f"stills/{id}.depth", confidence=f"stills/{id}.conf", shape=[*z.shape], K=k.tolist(), T=T)
        files |= {f"stills/{id}.depth": z.astype("<f4").tobytes(), f"stills/{id}.conf": np.where(jump(0) | jump(1) | ~(z < 6), 0, 2).astype("u1").tobytes()}
    return {**files, f"stills/{id}.json": {**row, **more}}


def level(id, y, x0, z0, x1, z1, surface="floor", world="w-a"):
    """A level surface of planes.json"""
    return dict(id=id, world=world, surface=surface, center=[x0, y, z0], normal=[0, 1, 0], boundary=[[x0, y, z0], [x1, y, z0], [x1, y, z1], [x0, y, z1]])


def upright(id, a, b, normal, y0=0., y1=2.5, surface="wall", world="w-a"):
    """A wall of planes.json, from a to b on the plan (x, z)"""
    return dict(id=id, world=world, surface=surface, center=[a[0], y0, a[1]], normal=normal, boundary=[[a[0], y0, a[1]], [b[0], y0, b[1]], [b[0], y1, b[1]], [a[0], y1, a[1]]])


def frames(*rows, K=LENS, size=(400, 300), grid=(64, 48), video=False):
    """frames.jsonl and depth.bin of a recording. rows: (second, pose, what it sees), or None for the last where there is no depth map"""
    out, blocks = [], b""
    for t, T, boxes in rows:
        row = dict(t=t, world="w-a", T=np.asarray(T).tolist(), tracking="normal", **({} if out else dict(K=np.array(K).tolist(), size=size)), **(dict(video=0, pts=int(t * 1e6)) if video else {}))
        if boxes is not None:
            z = seen(small(K, size, *grid), T, *grid, boxes)
            block = synth.pack(z, np.where(np.isfinite(z), 2, 0).astype("u1"))
            row["depth"] = dict(at=len(blocks), bytes=len(block))
            blocks += block
        out.append(row)
    return {"frames.jsonl": out, "depth.bin": blocks}


def files(*stills, **more):
    """All files of a capture as they were before they became text: what is JSON is still a value"""
    out = {"session.json": dict(format=1, id="made-up", mode="walk", device="none", os="0", worlds=[dict(id="w-a", index=0, t=0, reason="app_start")], files=[])}
    for one in stills:
        out |= one
    return out | {k.replace("_", "."): v for k, v in more.items()}


def session(files):
    """A Session of these files. A list is a file of lines if its name says so"""
    raw = {n: v if isinstance(v, bytes) else ("\n".join(map(json.dumps, v)) if n.endswith(".jsonl") else json.dumps(v)).encode() for n, v in files.items()}
    s = object.__new__(Session)
    s.path, s.problems, s._start, s._size, s._read = "made-up", [], {}, {n: len(v) for n, v in raw.items()}, raw.__getitem__
    s.part = lambda name, at, size: raw[name][at:at + size]
    s._take()
    return s


def capture(*stills, **more):
    return session(files(*stills, **more))


# ---- a room that is known, in round feet of a house, z up. Its numbers stand in the tests as they are here: nothing of the skill computes them.
#
# x 10 to 24, y 28 to 42, its floor at 1 and its ceiling at 9. The phone began at 20, 35, 5, and what it calls ahead (-z) is -x in the house: it has the
# wall x = 10 ten feet before it. A chest of 2 x 3 x 2.5 ft stands a foot from that wall. Photos are 4032 x 3024, so that their views are smaller, 1600 long,
# and a point u to the right, v up and d ahead (feet) is at the pixel 799.5 + 800 u/d, 599.5 - 800 v/d of an upright view that is wide; one that is high has its middle at 599.5, 799.5.

RECORD = dict(frame_x=20, frame_y=35, frame_z=5, frame_rotation=270)      # as the catalog has it: a compass
LARGE = dict(size=(4032, 3024), K=[[2016., 0, 2015.5], [0, 2016., 1511.5], [0, 0, 1]], grid=(256, 192))


def at(p, left=90):
    """Points of the house, in feet, as the phone counts them; left: by how much the walk is turned, in degrees"""
    x, y, z = np.moveaxis((np.asarray(p, float) - [20, 35, 5]) * .3048, -1, 0)
    c, s = np.cos(np.radians(left)), np.sin(np.radians(left))
    return np.stack([c * x + s * y, z, s * x - c * y], -1)


CHEST = [11, 34, 1], [13, 37, 3.5]
HOUSE = [tuple(at(corner).tolist() for corner in box) for box in (
    ([0, 0, -9], [40, 90, 1]), ([0, 0, 9], [40, 90, 19]), ([0, 0, -9], [10, 90, 19]), ([24, 0, -9], [40, 90, 19]), ([0, 0, -9], [40, 28, 19]), ([0, 42, -9], [40, 90, 19]), CHEST)]


def in_the_room(id="0001", eye=(20, 35, 5), target=(10, 35, 5), hold=0, **more):
    """A photo from one place of the room to another"""
    return still(id, look(at(eye), at(target), hold), HOUSE, hold=hold, **{**LARGE, **more})


def planes():
    """What the phone knew of it: the floor, one 3 ft lower in a place far off, and the walls x = 10 and y = 42"""
    flat = lambda id, z, x0, y0, x1, y1: dict(id=id, world="w-a", surface="floor", center=at([x0, y0, z]).tolist(), normal=[0, 1, 0], boundary=at([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]]).tolist())
    wall = lambda id, x0, y0, x1, y1, normal: dict(id=id, world="w-a", surface="wall", center=at([x0, y0, 1]).tolist(), normal=normal, boundary=at([[x0, y0, 1], [x1, y1, 1], [x1, y1, 9], [x0, y0, 9]]).tolist())
    return [flat("floor", 1, 10, 28, 24, 42), flat("lower", -2, 10, 60, 24, 70), wall("ahead", 10, 28, 10, 42, [0, 0, 1]), wall("right", 10, 42, 24, 42, [-1, 0, 0])]


def room(*photos, **more):
    return capture(*(photos or [in_the_room()]), planes_json=planes(), **more)
