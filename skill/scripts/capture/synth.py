"""Makes the capture of a walk through two rooms that do not exist, as a folder and as the zip the app would send: synth.py OUT/2030-01-01_100000-walk"""
import json, os, shutil, subprocess, sys, zipfile, zlib
import numpy as np
from PIL import Image

YAW = np.radians(25)                       # the room is not aligned with the world axes, as in life
A = np.array([np.cos(YAW), 0, np.sin(YAW)])
B = np.array([-np.sin(YAW), 0, np.cos(YAW)])
FLOOR = -1.42                              # ARKit's origin is where the phone started, not the floor
ORIGIN = -2.0 * A - 2.5 * B + FLOOR * np.array([0, 1, 0])
M = np.stack([A, [0, 1, 0], B], 1)         # room axes (a along one wall, up, b along the other) to world
ROOM = np.array([4.0, 2.5, 5.0])
BED = (np.array([0.10, 0.0, 1.5]), np.array([2.10, 0.55, 3.0]))        # head 10 cm off wall a=0; 2.0 long, 1.5 wide
TABLE = (np.array([0.02, 0.0, 3.3]), np.array([0.42, 0.60, 3.8]))
WINDOW = (1.4, 2.6, 0.9, 1.9)                                           # a0 a1 y0 y1 on wall b=0
WALL = 0.12                                                             # between the two rooms
DOOR = (0.6, 1.4, 2.03)                                                 # b0 b1 and height of the doorway in wall a=4


def world(p):
    return np.asarray(p, float) @ M.T + ORIGIN


def solids():
    """The house as boxes: room A (4 x 5 m) with a window, and through a doorway room B (3 x 5 m), with a closed part at its far end."""
    X, Y, Z = ROOM
    x2, x3, o = X + WALL, X + WALL + 3.0, 0.2
    d0, d1, high = DOOR
    a0, a1, y0, y1 = WINDOW
    wall, floor, ceiling = [200, 203, 196], [150, 110, 80], [245, 245, 245]
    rows = [((-o, -o, -o), (x3 + o, 0, Z + o), floor, 0), ((-o, Y, -o), (x3 + o, Y + o, Z + o), ceiling, 0),
            ((-o, 0, -o), (0, Y, Z + o), wall, 0), ((x3, 0, -o), (x3 + o, Y, Z + o), wall, 0), ((-o, 0, Z), (x3 + o, Y, Z + o), wall, 0),
            ((-o, 0, -o), (a0, Y, 0), wall, 0), ((a1, 0, -o), (x3 + o, Y, 0), wall, 0), ((a0, 0, -o), (a1, y0, 0), wall, 0), ((a0, y1, -o), (a1, Y, 0), wall, 0),
            ((a0, y0, -o), (a1, y1, 0), [120, 180, 240], 3),
            ((X, 0, 0), (x2, Y, d0), wall, 0), ((X, 0, d1), (x2, Y, Z), wall, 0), ((X, high, d0), (x2, Y, d1), wall, 0),
            (*BED, [200, 60, 70], 1), (*TABLE, [90, 160, 70], 2)]
    return [(np.array(a, float), np.array(b, float), c, k) for a, b, c, k in rows]


def trace(o, d, more=()):
    """Distance along each ray, and a colour. o and d are world. `more`: further boxes."""
    o, d = (o - ORIGIN) @ M, d @ M
    t, col, kind = np.full(len(d), 99.0), np.zeros((len(d), 3)), np.zeros(len(d), int)
    with np.errstate(divide="ignore", invalid="ignore"):
        for lo, hi, c, k in (*SOLIDS, *((a, b, [40, 40, 40], 4) for a, b in more)):
            a, b = (lo - o) / d, (hi - o) / d
            each = np.minimum(a, b)
            near, out = np.nanmax(each, 1), np.nanmin(np.maximum(a, b), 1)
            hit = (near < out) & (near > 0) & (near < t)
            t = np.where(hit, near, t)
            col[hit] = np.array(c) * np.array([0.9, 1.0, 0.8])[np.nanargmax(each[hit], 1)][:, None]
            kind = np.where(hit, k, kind)
    return t, col, kind


SOLIDS = solids()


def pose(eye, target, hold, tilt=0.0):
    """hold: clockwise degrees the stored image must be turned to be upright (90 = portrait)."""
    eye, target = world(eye), world(target)
    f = (target - eye) / np.linalg.norm(target - eye)
    right = np.cross(f, [0, 1, 0]); right /= np.linalg.norm(right)
    up = np.cross(right, f)
    # Scene-up as seen in the stored image: 0 up, 90 left, 180 down, 270 right.
    r = np.radians(hold + tilt)
    cam_y = np.cos(r) * up + np.sin(r) * right
    cam_x = np.cross(cam_y, -f)
    T = np.eye(4)
    T[:3, 0], T[:3, 1], T[:3, 2], T[:3, 3] = cam_x, cam_y, -f, eye
    return T


def render(K, T, w, h, more=()):
    xs, ys = np.meshgrid(np.arange(w), np.arange(h))
    c = np.stack([(xs - K[0, 2]) / K[0, 0], -(ys - K[1, 2]) / K[1, 1], -np.ones_like(xs, float)], -1).reshape(-1, 3)
    d = c @ T[:3, :3].T                    # axial length 1, so the ray parameter is the depth
    t, col, kind = trace(T[:3, 3], d, more)
    return t.reshape(h, w), col.reshape(h, w, 3), kind.reshape(h, w)


SHOTS = [                                  # id, what, hold, tilt, eye, target (room axes)
    ("0001", "bed", 90, 0, (3.4, 1.45, 4.5), (1.1, 0.3, 2.3)),
    ("0002", "bed", 0, 0, (3.5, 1.45, 4.4), (1.1, 0.3, 2.2)),
    ("0003", "window", 90, 0, (2.6, 1.4, 2.6), (2.0, 1.4, 0)),
    ("0004", "window", 180, 0, (2.0, 1.4, 2.4), (2.0, 1.4, 0)),
    ("0005", "bed", 270, 11, (3.5, 1.5, 4.2), (1.1, 0.3, 2.2)),
    ("0006", "table", 90, -8, (2.4, 1.4, 4.3), (0.25, 0.35, 3.5)),
    ("0007", "bed", 0, 0, (3.5, 1.45, 4.4), (1.1, 0.3, 2.2)),       # taken after the world was lost
]
SAYS = {"0001": "so this here is the bed in the back room", "0003": "and this is the window that faces the yard", "0006": "small table next to it"}


def mesh():
    """Coarse triangles of the visible surfaces with ARKit classes."""
    V, F, S = [], [], []

    def quad(o, u, v, cls):
        n, m = [max(1, int(np.linalg.norm(x) / 0.25)) for x in (u, v)]
        base = len(V)
        for j in range(m + 1):
            for i in range(n + 1):
                V.append(world(np.array(o, float) + np.array(u, float) * i / n + np.array(v, float) * j / m))
        for j in range(m):
            for i in range(n):
                a = base + j * (n + 1) + i
                F.extend([(a, a + 1, a + n + 2), (a, a + n + 2, a + n + 1)]); S.extend([cls, cls])
    X, Y, Z = ROOM
    quad((0, 0, 0), (X, 0, 0), (0, 0, Z), 2); quad((0, Y, 0), (X, 0, 0), (0, 0, Z), 3)
    quad((0, 0, 0), (0, Y, 0), (0, 0, Z), 1); quad((X, 0, 0), (0, Y, 0), (0, 0, DOOR[0]), 1); quad((X, 0, DOOR[1]), (0, Y, 0), (0, 0, Z - DOOR[1]), 1)
    quad((0, 0, 0), (X, 0, 0), (0, Y, 0), 1); quad((0, 0, Z), (X, 0, 0), (0, Y, 0), 1)
    for lo, hi in (BED, TABLE):
        d = hi - lo
        quad((lo[0], hi[1], lo[2]), (d[0], 0, 0), (0, 0, d[2]), 4)
        quad((hi[0], 0, lo[2]), (0, d[1], 0), (0, 0, d[2]), 0); quad((lo[0], 0, hi[2]), (d[0], 0, 0), (0, d[1], 0), 0)
    return np.array(V, "<f4"), np.array(F, "<i4"), np.array(S, "u1")


def visitor(t):
    """Somebody who crosses the room at the start of the recording and is gone when the camera comes round again."""
    x = 0.6 + 0.35 * (t - 16) if t < 18.5 else 50
    return np.array([x, 0, 3.6]), np.array([x + 0.35, 1.6, 3.95])


def pack(z, conf):
    """A block of depth.bin."""
    mm = np.nan_to_num(np.rint(z * 1000)).astype("<u2")
    d = np.diff(np.diff(mm, axis=0, prepend=np.zeros((1, mm.shape[1]), "<u2")), axis=1, prepend=np.zeros((mm.shape[0], 1), "<u2")).astype("<i2")
    g = ((d.astype(int) << 1) ^ (d.astype(int) >> 15)).astype("<u2")
    body = zlib.compress(conf.tobytes() + (g & 255).astype("u1").tobytes() + (g >> 8).astype("u1").tobytes())
    return b"RCD1" + np.array([mm.shape[1], mm.shape[0]], "<u2").tobytes() + np.array([len(body)], "<u4").tobytes() + body


def path(t):
    """Where the phone is and where it looks, t seconds into the walk: once round room A, through the doorway, once round room B."""
    if t < 14:
        a = np.radians(250 + 400 * t / 14)
        eye = np.array([2.2 + .5 * np.cos(a), 1.4, 2.6 + .5 * np.sin(a)])
    elif t < 20:
        k = (t - 14) / 6
        eye = np.array([2.2 + 3.4 * k, 1.4, 2.6 - 1.6 * np.sin(np.pi * k)])
        a = np.radians(290 - 110 * k) if k < .5 else np.radians(235 - 110 * (k - .5))
    else:
        a = np.radians(180 + 400 * (t - 20) / 14)
        eye = np.array([5.6 + .3 * np.cos(a), 1.4, 2.6 + .6 * np.sin(a)])
    return eye, eye + [-np.cos(a), .45 * np.sin(3 * a) - .1, -np.sin(a)]


def walk(out):
    """frames.jsonl, depth.bin and, where there is ffmpeg, the video: 30 rows, 10 pictures and 10 depth maps a second, between photos 0002 and 0003."""
    rng, rows, blocks, at = np.random.default_rng(3), [], [], 0
    W, H, w, h = 320, 240, 256, 192
    K = np.array([[235.0, 0, 161.0], [0, 235.0, 118.0], [0, 0, 1]])
    k = np.array([[K[0, 0] * w / W, 0, (K[0, 2] + .5) * w / W - .5], [0, K[1, 1] * h / H, (K[1, 2] + .5) * h / H - .5], [0, 0, 1]])
    live, film = np.linalg.inv(DRIFT), None
    if shutil.which("ffmpeg"):
        os.makedirs(os.path.join(out, "video"))
        film = subprocess.Popen(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "10", "-i", "-", "-pix_fmt", "yuv420p", "-video_track_timescale", "1000000", os.path.join(out, "video/000.mov")], stdin=subprocess.PIPE)
    for i in range(34 * 30):
        t = i / 30
        T = pose(*path(t), 90)
        row = {"t": 16 + t, "world": "w-a", "T": (live @ T).tolist(), "tracking": "normal", "exposure_s": .01}
        if i == 0:
            row.update(K=K.tolist(), size=[W, H])
        if i % 3 == 0:
            who = [visitor(16 + t)]
            z, _, kind = render(k, T, w, h, who)
            bend = lambda ax: abs(np.roll(z, 1, ax) + np.roll(z, -1, ax) - 2 * z) > .08
            conf = np.where(bend(0) | bend(1) | (z > 5), 0, 2).astype("u1")
            conf[kind == 3] = 1
            z = z * (1 + rng.normal(0, .003, z.shape)) + rng.normal(0, .002, z.shape)
            z[0, 0] = np.nan
            blocks.append(pack(z, conf))
            row["depth"] = {"at": at, "bytes": len(blocks[-1])}
            at += len(blocks[-1])
            if film:
                film.stdin.write(np.clip(render(K, T, W, H, who)[1], 0, 255).astype("u1").tobytes())
                row.update(video=0, pts=i // 3 * 100000)
        rows.append(row)
    if film:
        film.stdin.close()
        film.wait(60)
    open(os.path.join(out, "depth.bin"), "wb").write(b"".join(blocks))
    open(os.path.join(out, "frames.jsonl"), "w").write("".join(json.dumps(r) + "\n" for r in rows))


DRIFT = np.array([[np.cos(.02), 0, np.sin(.02), .06], [0, 1, 0, 0], [-np.sin(.02), 0, np.cos(.02), -.04], [0, 0, 0, 1]])     # what the phone's map is off by after the first photo


def main(out):
    name = os.path.basename(out)
    os.makedirs(os.path.join(out, "stills"), exist_ok=True)
    rng = np.random.default_rng(7)
    W, H, w, h = 2016, 1512, 256, 192
    K = np.array([[1480.0, 0, 1021.0], [0, 1480.0, 747.0], [0, 0, 1]])
    sx = w / W
    k = np.array([[K[0, 0] * sx, 0, (K[0, 2] + 0.5) * sx - 0.5], [0, K[1, 1] * sx, (K[1, 2] + 0.5) * sx - 0.5], [0, 0, 1]])
    dump = lambda o, n: open(os.path.join(out, n), "w").write(json.dumps(o, indent=1))
    ev, po, tr = [{"t": 0.0, "type": "world_begin", "world": "w-a", "detail": "app_start"}], [], []
    truth = {}
    for i, (id, what, hold, tilt, eye, target) in enumerate(SHOTS):
        t, wid = 5.0 + 10 * i + (40 if i > 1 else 0), "w-b" if id == "0007" else "w-a"
        if id == "0007":
            ev += [{"t": t - 3, "type": "interrupted", "world": "w-a"}, {"t": t - 1, "type": "world_begin", "world": wid, "detail": "relocalization_failed"}]
        T = pose(eye, target, hold, tilt)
        Td = pose(np.array(eye) + [0.02, -0.015, 0.01], np.array(target) + [0.03, 0.02, 0], hold, tilt + 1)
        # What was tracked live is off by a drift the map corrected later, except in the first still.
        drift = np.eye(4) if i == 0 else DRIFT
        live = np.linalg.inv(drift)
        _, col, _ = render(K, T, W, H)
        Image.fromarray(np.clip(col + rng.normal(0, 3, col.shape), 0, 255).astype("u1")).save(os.path.join(out, f"stills/{id}.jpg"), quality=90)
        z, _, kind = render(k, Td, w, h)
        conf = np.full(z.shape, 2, "u1")
        bend = lambda ax: abs(np.roll(z, 1, ax) + np.roll(z, -1, ax) - 2 * z) > .08      # steps, not slopes
        edge = bend(0) | bend(1)
        conf[edge] = 0
        conf[z > 5] = 0
        z = z * (1 + rng.normal(0, 0.003, z.shape)) + rng.normal(0, 0.002, z.shape)
        glass = kind == 3
        z[glass] *= rng.uniform(1.0, 1.4, glass.sum())      # LiDAR sees through and off glass
        conf[glass] = rng.integers(0, 2, glass.sum())
        z.astype("<f4").tofile(os.path.join(out, f"stills/{id}.depth"))
        conf.tofile(os.path.join(out, f"stills/{id}.conf"))
        up = T[:3, :3].T @ [0, 1, 0]
        c = np.array([(W - 1) / 2, (H - 1) / 2])
        ray = T[:3, :3] @ [(c[0] - K[0, 2]) / K[0, 0], -(c[1] - K[1, 2]) / K[1, 1], -1]
        dist, _, _ = trace(T[:3, 3], ray[None])
        p = T[:3, 3] + ray * dist[0]
        ok = wid == "w-a"
        hit = {"source": "depth", "position": (live @ np.append(p, 1))[:3].tolist(), "distance": float(np.linalg.norm(ray) * dist[0]),
               "normal": (live[:3, :3] @ -ray / np.linalg.norm(ray)).tolist()}
        dump({"id": id, "kind": "mark", "trigger": "press", "t": t + .2, "world": wid, "placement_trusted": ok,
              "tracking": {"state": "normal"} if ok else {"state": "limited", "reason": "initializing"}, "upright_cw_deg": hold,
              "up_camera": up.tolist(), "hit": hit, "hits": [hit], "speed_mps": .1, "turn_rps": .1,
              "photo": {"file": f"stills/{id}.jpg", "width": W, "height": H, "source": "highres", "t": t + .2, "K": K.tolist(),
                        "T": (live @ T).tolist(), "T_refined": T.tolist(), "exposure_s": .01},
              "depth": {"file": f"stills/{id}.depth", "type": "float32_le", "confidence": f"stills/{id}.conf", "confidence_type": "uint8",
                        "shape": [h, w], "same_frame": False, "t": t + .25, "K": k.tolist(), "T": (live @ Td).tolist()}}, f"stills/{id}.json")
        ev += [{"t": t, "type": "press", "world": wid, "still": id, "hit": hit}, {"t": t + .2, "type": "still", "world": wid, "still": id}]
        if id in SAYS:
            ws = SAYS[id].split()
            words = [{"t0": t - 1 + .35 * j, "t1": t - .7 + .35 * j, "w": x, "conf": .9} for j, x in enumerate(ws)]
            tr.append({"t0": words[0]["t0"], "t1": words[-1]["t1"], "text": SAYS[id], "words": words})
        for j in range(100):
            po.append({"t": t - 5 + j / 10, "world": wid, "T": T.tolist(), "tracking": "normal"})
        # What a person would draw around it: the true corners, with a little slack for furniture.
        if what == "window":
            a0, a1, y0, y1 = WINDOW
            q = world([(a0, y1, 0), (a1, y1, 0), (a1, y0, 0), (a0, y0, 0)])   # clockwise from top left, facing the wall
        else:
            lo, hi = BED if what == "bed" else TABLE
            q = world([(x, y, z_) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z_ in (lo[2], hi[2])])
        cc = (q - T[:3, 3]) @ T[:3, :3]
        px, py = K[0, 0] * cc[:, 0] / -cc[:, 2] + K[0, 2], -K[1, 1] * cc[:, 1] / -cc[:, 2] + K[1, 2]
        truth[id] = {"what": what, "px": np.stack([px, py], 1).tolist(), "hold": hold, "center_hit": p.tolist()}
    V, F, S = mesh()
    with open(os.path.join(out, "mesh.ply"), "wb") as f:
        f.write((f"ply\nformat binary_little_endian 1.0\nelement vertex {len(V)}\nproperty float x\nproperty float y\nproperty float z\nproperty uchar world\n"
                 f"element face {len(F)}\nproperty list uchar int vertex_indices\nproperty uchar surface\nend_header\n").encode())
        v = np.zeros(len(V), [("p", "<f4", 3), ("w", "u1")]); v["p"] = V; f.write(v.tobytes())
        g = np.zeros(len(F), [("n", "u1"), ("i", "<i4", 3), ("s", "u1")]); g["n"], g["i"], g["s"] = 3, F, S; f.write(g.tobytes())
    X, Y, Z = ROOM
    planes = []
    for pid, surf, n, pts in (("p1", "floor", (0, 1, 0), [(0, 0, 0), (X, 0, 0), (X, 0, Z), (0, 0, Z)]),
                              ("p2", "wall", (1, 0, 0), [(0, 0, 0), (0, Y, 0), (0, Y, Z), (0, 0, Z)]),
                              ("p3", "wall", (0, 0, 1), [(0, 0, 0), (X, 0, 0), (X, Y, 0), (0, Y, 0)])):
        q = world(pts)
        T = np.eye(4); T[:3, 3] = q.mean(0)
        planes.append({"world": "w-a", "id": pid, "alignment": "horizontal" if surf == "floor" else "vertical", "surface": surf,
                       "center": q.mean(0).tolist(), "normal": (M @ n).tolist(), "width": 1, "height": 1, "T": T.tolist(), "boundary": q.tolist()})
    dump(planes, "planes.json")
    for n, rows in (("events", ev), ("poses", po), ("transcript", tr)):
        open(os.path.join(out, n + ".jsonl"), "w").write("".join(json.dumps(r) + "\n" for r in rows))
    walk(out)
    files = [{"name": os.path.relpath(os.path.join(d, f), out), "bytes": os.path.getsize(os.path.join(d, f))} for d, _, fs in os.walk(out) for f in fs if f != "session.json"]
    dump({"format": 1, "format_minor": 2, "id": name, "mode": "walk", "started_utc": "2030-01-01T10:00:00.000Z", "ended_t": 115.0, "ended_cleanly": True,
          "device": "synthetic", "os": "0", "lidar": True, "clock": {"unit": "s", "zero": "started_utc", "started_uptime": 1000.0, "note": ""},
          "conventions": {k: "" for k in ("length", "world", "camera", "matrices", "pixels", "depth", "images")},
          "worlds": [{"index": 0, "id": "w-a", "t": 0, "reason": "app_start"}, {"index": 1, "id": "w-b", "t": 104, "reason": "relocalization_failed"}],
          "files": files}, "session.json")
    with zipfile.ZipFile(out + ".zip", "w") as z:      # not packed, as the app does it
        for f in [*files, {"name": "session.json"}]:
            z.write(os.path.join(out, f["name"]), f"{name}/{f['name']}")
    return truth


if __name__ == "__main__":
    main(sys.argv[1].rstrip("/"))
