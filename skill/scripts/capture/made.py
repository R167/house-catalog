"""For the tests: a capture of a few files, held in memory. Nothing is written, and what a camera sees is a few boxes.

Metres, y up, as the phone counts them. A camera looks along its -z."""
import io
import json

import numpy as np
from PIL import Image

import roomcapture as rc
import synth

Session = rc.Session                                                       # also while a test puts something else in its place
LENS = [[300., 0, 199.5], [0, 300., 149.5], [0, 0, 1]]                    # of a picture of 400 x 300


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


def still(id="0001", T=np.eye(4), boxes=None, world="w-a", t=1., hold=0, K=LENS, size=(400, 300), grid=(128, 96), picture=None, **more):
    """The files of one photo. boxes: what its depth sees; picture: an array, where somebody opens it"""
    T = np.asarray(T, float).tolist()
    row = dict(id=id, kind="mark", t=t, world=world, placement_trusted=True, tracking=dict(state="normal"), turn_rps=.1, upright_cw_deg=hold,
               photo=dict(file=f"stills/{id}.jpg", width=size[0], height=size[1], source="highres", K=np.array(K, float).tolist(), T=T))
    files = {f"stills/{id}.jpg": b""}
    if picture is not None:
        to = io.BytesIO()
        Image.fromarray(np.asarray(picture, "u1")).save(to, "JPEG", quality=95)
        files[f"stills/{id}.jpg"] = to.getvalue()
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
