"""The module on an invented room of 4 x 2.5 x 5 m with a box in it, and its parts against the plainest way to say the same.

With HOUSE_CAPTURE_SCRIPTS set to the folder that has fusion.py, the cloud is also compared with the Python version."""
import os
import sys
import threading
import zlib

import house_capture as hc
import numpy as np
import pytest

W, H, TURN = 128, 96, 60
K = np.array([[100.0, 0, 63.5], [0, 100.0, 47.5], [0, 0, 1]])
LOW, HIGH = np.array([-2.0, -1.4, -2.5]), np.array([2.0, 1.1, 2.5])
BOX = np.array([0.8, -1.4, -2.0]), np.array([1.6, -0.7, -1.2])


def view(i):
    """millimetres, pose and picture of the phone as it turns once around"""
    turn = 2 * np.pi * i / TURN
    s, c, tilt = np.sin(turn), np.cos(turn), 0.5 * np.sin(3 * turn)
    st, ct = np.sin(tilt), np.cos(tilt)
    T = np.eye(4)
    T[:3] = [[c, s * st, s * ct, 0.3 * c], [0, ct, -st, 0], [-s, c * st, c * ct, 0.3 * s]]
    x, y = np.meshgrid(np.arange(W), np.arange(H))
    way = np.stack([(x - K[0, 2]) / K[0, 0], -(y - K[1, 2]) / K[1, 1], -np.ones((H, W))], -1) @ T[:3, :3].T
    with np.errstate(divide="ignore"):
        z = np.maximum((LOW - T[:3, 3]) / way, (HIGH - T[:3, 3]) / way).min(-1)
        a, b = (BOX[0] - T[:3, 3]) / way, (BOX[1] - T[:3, 3]) / way
    near, out = np.minimum(a, b).max(-1), np.maximum(a, b).min(-1)
    z = np.where((near < out) & (near > 0), np.minimum(z, near), z)
    z += np.random.default_rng(i).normal(0, 0.003, z.shape)
    rgb = np.stack([np.full((H, W), 200), 100 + x % 7, np.full((H, W), i)], -1).astype("u1")
    return (z * 1000 + 0.5).astype("u2"), T, rgb


VIEWS = [view(i) for i in range(TURN)]
MAPS = [(mm, K, T) for mm, T, _ in VIEWS]


def filled(**more):
    f = hc.Fusion(2 * TURN, 0.0, 12.0, **more)
    for i, (mm, T, rgb) in enumerate(VIEWS * 2):
        f.add(i / 10, mm, K, T, 1.0, (rgb, K, T) if i % 2 else None)
    return f


def cloud(**more):
    return filled(**more).finish()


def test_cloud():
    c = cloud()
    n = len(c["p"])
    assert n > 50_000
    assert [(c[k].dtype.str[1:], c[k].shape) for k in ("p", "n", "c", "maps")] == [("f8", (n, 3)), ("f4", (n, 3)), ("u1", (n, 3)), ("u2", (n,))]
    assert c["drawn"] == n + c["seen_through"] + c["alone"] + c["seen_once"]
    assert (c["p"] > LOW - 0.02).all() and (c["p"] < HIGH + 0.02).all()
    walls = np.minimum(abs(c["p"] - LOW), abs(c["p"] - HIGH)).min(1)
    assert (walls < 0.01).mean() > 0.85                                 # the rest is the box
    assert abs(np.linalg.norm(c["n"], axis=1) - 1).max() < 1e-5


def test_what_a_stranger_may_send():
    mm, T, rgb = VIEWS[0]
    f = hc.Fusion(5, 0.0, 1.0)
    crooked, lost = T.copy(), T.copy()
    crooked[0, 0] += 1
    lost[0, 3] = np.nan
    for a in [(9e9, mm, K, T), (0, mm, K, crooked), (0, mm, K, lost), (0, mm, K * 0, T), (0, mm, K[:2], T), (0, mm, K, T, -1.0),
              (0, mm, K, T, 1.0, (rgb[..., :2], K, T)), (0, mm[:0], K, T), (0, np.zeros((5000, 5000), "u2"), K, T)]:
        with pytest.raises(ValueError):
            f.add(*a)
    with pytest.raises(TypeError):
        f.add(0, mm.astype(float), K, T)
    f.add(0, mm[::2, ::2], K, T)                                        # not one piece of memory
    f.finish()
    for again in (f.finish, lambda: f.add(0, mm, K, T)):
        with pytest.raises(ValueError):
            again()
    with pytest.raises(ValueError, match="more surface than a house"):
        cloud(most_cells=1000)


def block(raw, w=4, h=3):
    body = zlib.compress(raw)
    return b"RCD1" + np.array([w, h], "<u2").tobytes() + np.array([len(body)], "<u4").tobytes() + body


def test_depth_block():
    mm = np.array([[2000, 2100, 150, 65000], [1990, 0, 2500, 3000], [2500, 2400, 2300, 2200]], "<u2")
    d = np.diff(np.diff(mm, axis=0, prepend=np.zeros((1, 4), "<u2")), axis=1, prepend=np.zeros((3, 1), "<u2")).astype("<i2").astype(int)
    z = ((d << 1) ^ (d >> 15)).astype("<u2")
    conf = np.full((3, 4), 2, "u1")
    conf[2, 0] = 1
    raw = conf.tobytes() + (z & 255).astype("u1").tobytes() + (z >> 8).astype("u1").tobytes()
    assert hc.sure_depth(block(raw)).tolist() == [[2000, 2100, 0, 0], [1990, 0, 2500, 3000], [0, 2400, 2300, 2200]]
    good = block(raw)
    for bad in [b"", good[:-3], good[:11], b"XXXX" + good[4:], block(raw + b"0"), block(raw[1:]), block(raw, 65535, 65535), block(bytes(100_000_000))]:
        with pytest.raises(ValueError):
            hc.sure_depth(bad)


def test_sharpness():
    assert hc.sharpness(np.full((90, 120, 3), 7, "u1")) == 0
    PIL = pytest.importorskip("PIL.Image")
    rng = np.random.default_rng(1)
    for h, w in ((360, 480), (480, 640), (768, 1024), (33, 700), (1, 1)):
        rgb = rng.integers(0, 256, (h, w, 3), "u1")
        g = np.asarray(PIL.fromarray(rgb).convert("L").resize((640, 480)), float)
        want = np.var(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:])
        assert hc.sharpness(rgb) == pytest.approx(want, rel=1e-12)


def places(n=3000):
    rng = np.random.default_rng(2)
    p, d = rng.uniform(-0.3, 0.3, (n, 3)), rng.normal(size=(n, 3))
    return p, d / np.linalg.norm(d, axis=1, keepdims=True), rng.uniform(0.1, 3, n)


def test_cells():
    p, n, w = places()
    cells = hc.Cells(0.04)
    for part in np.array_split(np.arange(len(p)), 4):
        cells.add(p[part], n[part], w[part])
    side = abs(n).argmax(1)
    key = np.c_[np.floor(p / 0.04), side, n[np.arange(len(n)), side] > 0]
    _, back = np.unique(key, axis=0, return_inverse=True)
    total = np.bincount(back, w)
    mean = lambda v: np.stack([np.bincount(back, v[:, i] * w) for i in range(3)], 1)
    P, N, WW, times = cells.means()
    assert np.allclose(P, mean(p) / total[:, None], atol=1e-8) and np.allclose(WW, total, rtol=1e-6)
    assert np.allclose(N, mean(n) / np.linalg.norm(mean(n), axis=1, keepdims=True), atol=1e-5)
    part = np.searchsorted(np.cumsum([len(a) for a in np.array_split(p, 4)]), np.arange(len(p)), "right")
    assert (times == np.bincount(np.unique(np.c_[back, part], axis=0)[:, 0])).all()
    for bad in (np.nan, np.inf, 1e9):
        with pytest.raises(ValueError):
            cells.add([[bad, 0, 0]], [[1, 0, 0]], [1])
    with pytest.raises(ValueError):
        cells.add(p, n, w[1:])


def test_crowd():
    p, _, _ = places(800)
    count = np.arange(len(p)) % 5
    i = np.floor(p / 0.05)
    assert (hc.crowd(p, count) == ((abs(i[:, None] - i[None]) <= 1).all(-1) * count).sum(1)).all()


def test_seen_through():
    p = np.random.default_rng(3).uniform(LOW - 0.5, HIGH + 0.5, (2000, 3))
    yes, no = np.zeros(len(p), int), np.zeros(len(p), int)
    for mm, _, T in MAPS:
        d = np.where(mm > 0, mm / 1000, np.nan)
        for j, q in enumerate((p - T[:3, 3]) @ T[:3, :3]):
            z = -q[2]
            if not 0.2 < z < 5:
                continue
            x, y = int(np.rint(K[0, 0] * q[0] / z + K[0, 2])), int(np.rint(-K[1, 1] * q[1] / z + K[1, 2]))
            if 2 <= x < W - 2 and 2 <= y < H - 2:
                around, band = np.array([d[y, x], d[y - 2, x], d[y + 2, x], d[y, x - 2], d[y, x + 2]]), 0.05 + 0.02 * z
                yes[j] += abs(around[0] - z) < band
                no[j] += (around > z + 1.6 * band).all()
    got = hc.seen_through(p, MAPS)
    assert yes.sum() > 1000 and no.sum() > 1000
    assert (got[0] == yes).all() and (got[1] == no).all()


def test_look_through():
    up = np.eye(4)
    up[:3, :3] = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]                       # to z up
    maps = [(mm, k, up @ T) for mm, k, T in MAPS]
    faces = [(0, -1, 1.5, -2.5, (100, 60)), (1, 1, -2.5, -2.0, (80, 50)), (0, 1, 1.9, -2.5, (9, 9))]
    for (axis, sign, at, low, (nx, nz)), got in zip(faces, hc.look_through(maps, faces)):
        want = np.zeros((3, nx, nz), int)
        for mm, _, T in maps:
            if (T[axis, 3] - at) * sign < 0.25:
                continue
            x, y = (a.ravel() for a in np.meshgrid(np.arange(2, W - 2, 2), np.arange(2, H - 2, 2)))
            ray = np.stack([(x - K[0, 2]) / K[0, 0], -(y - K[1, 2]) / K[1, 1], -np.ones(len(x))], 1) @ T[:3, :3].T
            t, z = (at - T[axis, 3]) / ray[:, axis], mm[y, x] / 1000
            i, j = np.floor((T[1 - axis, 3] + t * ray[:, 1 - axis] - low) / 0.05), np.floor((T[2, 3] + t * ray[:, 2]) / 0.05)
            ok = (t > 0.2) & (t < 4) & (abs(ray[:, axis]) > 0.45 * np.linalg.norm(ray, axis=1)) & (i >= 0) & (j >= 0) & (i < nx) & (j < nz)
            for a, k in zip(want, (z > t + 0.12 + 0.03 * t, z == 0, ok)):
                np.add.at(a, (i[ok & k].astype(int), j[ok & k].astype(int)), 1)
        assert all((a == b).all() for a, b in zip(got, want))
    assert hc.look_through(maps, faces)[0][0].sum() > 100
    with pytest.raises(ValueError):
        hc.look_through(maps, [(0, 1, 0.0, 0.0, (1 << 40, 1 << 40))])


@pytest.mark.parametrize("shape, kind", [((40, 50, 3), "u1"), ((40, 50), "u1"), ((40, 50), "f8")])
def test_splat(shape, kind):
    rng = np.random.default_rng(4)
    x, y = rng.integers(-5, 56, 900), rng.integers(-5, 46, 900)
    colour = rng.uniform(0, 255, (900, *shape[2:]))
    got, want = np.zeros(shape, kind), np.zeros(shape, kind)
    hc.splat(got, x, y, colour, 2)
    for a in range(-2, 3):
        for b in range(-2, 3):
            for i in range(900):
                if 0 <= x[i] + a < 50 and 0 <= y[i] + b < 40:
                    want[y[i] + b, x[i] + a] = colour[i]
    assert (got == want).all()
    with pytest.raises(ValueError):
        hc.splat(got, x, y, colour[1:], 2)


def test_others_run_while_it_works():
    """Python is not held up: another thread gets on during one long call. It takes a thread to see that."""
    ticks, done = [0], threading.Event()

    def tick():
        while not done.is_set():
            ticks[0] += 1
            done.wait(0.0005)
    f = filled()
    t = threading.Thread(target=tick, daemon=True)
    t.start()
    try:
        before = ticks[0]
        f.finish()
        during = ticks[0] - before
    finally:
        done.set()
        t.join(5)
    assert not t.is_alive(), "the other thread did not end"
    assert during > 5


SCRIPTS = os.environ.get("HOUSE_CAPTURE_SCRIPTS")


@pytest.mark.skipif(not SCRIPTS, reason="HOUSE_CAPTURE_SCRIPTS is not set")
def test_same_as_the_python_version():
    """The same maps through both, with something in the air that some of them show and others see through."""
    sys.path.insert(0, SCRIPTS)
    import fusion
    from roomcapture import Camera
    fusion.house_capture = None  # else it would use this very module
    maps = []
    for i, (mm, T, rgb) in enumerate(VIEWS):
        mm, cam = mm.copy(), Camera(K, T, W, H)
        if i in (10, 11, 12):
            mm[30:60, 40:80] //= 2
        shown = (rgb, cam) if i % 2 else None
        maps.append(fusion.Map(i / 10, cam, fusion.sure(mm / 1000, np.full(mm.shape, 2)), lambda shown=shown: shown, 1.0 if i % 3 else 0.4))
    f = hc.Fusion(len(maps), maps[0].t, maps[-1].t)
    for m, (_, T, rgb) in zip(maps, VIEWS):
        f.add(m.t, m.mm, K, T, m.strong, m.picture() and (rgb, K, T))
    got, want = f.finish(), fusion.put_together(maps, fusion.VOXEL, True)
    for n in ("cells", "drawn", "seen_through", "alone", "seen_once"):
        assert got[n] == want[n] > 0
    assert len(got["p"]) == len(want["p"]) > 100_000
    assert abs(got["p"] - want["p"]).max() < 1e-6 and abs(got["n"] - want["n"]).max() < 1e-5
    assert abs(got["c"].astype(int) - want["c"]).max() <= 1 and (got["maps"] == want["maps"]).all()


def test_around():
    """The phone turned to the left, 6 degrees from one map to the next, and nodded. The photo is as wide as a map, 65 degrees"""
    maps = [(mm, K, T) for mm, T, _ in VIEWS[:11]]
    best, moved = hc.around((W, H, K, VIEWS[5][1]), maps, [0.0] * 11, 5, 2)
    assert sorted(i for i, *_ in best) == [0, 10] and moved == []
    assert {i: x > 0 for i, _, x, _ in best} == {0: True, 10: False}
    # Before map 3 something 0.5 m closer stood in the way of everything.
    near = [(mm - np.uint16(500), *more) if i < 3 else (mm, *more) for i, (mm, *more) in enumerate(maps)]
    best, moved = hc.around((W, H, K, VIEWS[5][1]), near, [0.0] * 11, 5, 2)
    assert moved == [0, 1, 2] and min(i for i, *_ in best) >= 3
    with pytest.raises(ValueError, match="more maps"):
        hc.around((W, H, K, VIEWS[5][1]), maps[:1] * 201, [0.0] * 201, 0)
    for smear, now in (([0.0], 5), ([0.0] * 11, 11), ([-1.0] * 11, 5)):
        with pytest.raises(ValueError):
            hc.around((W, H, K, VIEWS[5][1]), maps, smear, now)
