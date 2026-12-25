"""One clean point cloud out of every depth map of a session, and pictures out of its video. Used by roomcapture.py fuse and frames.

How a cloud is made:
  1. Each depth map gives points with a direction. Unsure, far, edge-on and edge pixels are left out.
  2. Points are averaged in small cells, a near and square view counting for more than a far and slanted one.
  3. What later or earlier maps look straight through was not really there, or moved: it goes. So does what stands alone.
"""
import collections, contextlib, fcntl, hashlib, os, shutil, stat, sys, tempfile, time, zipfile, zlib
import numpy as np
from PIL import Image

import checked
import needs
import video
from checked import PIXELS, Broken
from roomcapture import Camera

try:
    import house_capture                    # does the heavy parts, compiled and on all processors. Without it the rest of this file does the same, on one
    house_capture.look_through              # what 0.1 did not have
except (ImportError, AttributeError):
    house_capture = None

FAR, NEAR = 5.0, 0.2                        # metres; the LiDAR is not made for more
GRAZING = 0.26                              # cosine: 75 degrees off square
VOXEL = 0.01
TILE = 3.6                                  # metres: the place is put together by squares of this, seen from above. A whole number of every cell's size
SURFACE = 60_000_000                         # cells of one walk: more is more surface than a house has
WRITTEN = 4 * SURFACE                        # rows that may go to disk, as a cell that is seen again later is written again
HELD = 1_000_000                            # cells held before they are written out, so that memory does not grow with the walk; fewer where they would take half of what is free
STRETCH, ROW, POINT = 550, 350, 160         # bytes of memory, as measured: for each cell held, for each row of a part while it is worked on, and for each point that is done
HERE = os.path.dirname(os.path.abspath(__file__))
CODE = "fusion.py", "roomcapture.py", "place.py", "checked.py", "video.py"      # what a cloud goes through: the maps and cameras, where a drift moves them, which rows count, the pictures
WAIT = 1800                                 # seconds that a command waits for others to be done
KEPT = "cloud-", "sights-", "floors-", "walk-", "left-", "note-"      # how the names begin of what the shared folder holds: nothing else in it is touched
OLD, MOST, FREE = 7 * 86400, 5e9, 4         # what nobody used for so many seconds goes; and what was used longest ago, where all is more than so many bytes or than a part of the free disk, 1/4
HOUR, DAY = 3600, 86400
TURNING = 1.5                               # rad/s: faster than this, map and pose no longer fit


# ---- the recording of every frame

def unpack_depth(block):
    """A block of depth.bin: metres (nan where there is none) and confidence."""
    if block[:4] != b"RCD1":
        raise ValueError("not a depth block")
    w, h = np.frombuffer(block, "<u2", 2, 4)
    w, h, n = int(w), int(h), int(w) * int(h)
    if not 0 < n <= PIXELS:
        raise ValueError("a depth block of an impossible size")
    d = zlib.decompressobj()
    raw = np.frombuffer(d.decompress(block[12:], 3 * n + 1), "u1")            # never unpacks more than it should hold
    if len(raw) != 3 * n or not d.eof:
        raise ValueError("a depth block of the wrong size")
    z = (raw[n:2 * n].astype("<u2") | raw[2 * n:].astype("<u2") << 8)
    d = ((z >> 1) ^ (0 - (z & 1)).astype("<u2")).reshape(h, w)                 # zigzag: small numbers of either sign
    mm = np.cumsum(np.cumsum(d, 0, dtype="<u2"), 1, dtype="<u2")                 # undoes value - left - above + above left
    return np.where(mm > 0, mm / 1000.0, np.nan), raw[:n].reshape(h, w)


class Stream:
    """frames.jsonl, depth.bin and video/. Rows keep their order; K is filled in where the file leaves it out.
    span: first and last second that are wanted, for one who may not wait for the check of every row. Two photos more to each side come along, as `fix` goes by them"""

    def __init__(self, s, span=None):
        self.s, self.rows, K, size = s, [], None, None
        if span:
            ts = sorted(x.t for x in s.stills.values())
            before, after = [t for t in ts if t < span[0]], [t for t in ts if t > span[1]]
            a, b = (before[-2] if len(before) > 1 else -np.inf) - 1, (after[1] if len(after) > 1 else np.inf) + 1
            rows = s.rows("frames.jsonl", checked.FRAME, lambda r: not (isinstance(r.get("t"), (int, float)) and (r["t"] < a or r["t"] > b)))
        if not span or rows and not {"K", "size"} <= set(rows[0]):
            rows = s.rows("frames.jsonl", checked.FRAME)
        for r in rows:
            K, size = r.get("K", K), r.get("size", size)
            if K is not None and size is not None:
                self.rows.append({**r, "K": K, "size": size})
        self._fix, self._steps, self._times, self._t = {}, {}, {}, np.array([r["t"] for r in self.rows])

    def fix(self, r):
        """What ARKit corrected later, taken from the photos and pins before and after. A jump in between belongs to one side only."""
        w = r["world"]
        if w not in self._fix:
            st = sorted((x for x in self.s.stills.values() if x.world == w and x.row["photo"].get("T_refined")), key=lambda x: x.t)
            at = [(x.t, x.phone) for x in st]
            if "pins.json" in self.s.names:
                at += [(p["t"], np.array(p["T_refined"], float) @ np.linalg.inv(np.array(p["T"], float))) for p in self.s.json("pins.json", checked.many(checked.PIN, checked.FILES)) if p["world"] == w and p.get("T_refined")]
            at.sort(key=lambda x: x[0])
            self._fix[w] = [x[0] for x in at], [x[1] for x in at], [e["t"] for e in self.s.events if e["type"] == "pose_jump" and e.get("world") == w]
        ts, fs, jumps = self._fix[w]
        if not ts:
            return np.eye(4)
        i = int(np.searchsorted(ts, r["t"]))
        if i == 0 or i == len(ts):
            return fs[min(i, len(ts) - 1)]
        step = self.step(w, i, ts, fs, jumps)
        if step is not None:
            return fs[i - 1] if r["t"] < step else fs[i]
        # Small corrections: blending the matrices and squaring them up again is exact enough.
        k = (r["t"] - ts[i - 1]) / (ts[i] - ts[i - 1])
        m = (1 - k) * fs[i - 1] + k * fs[i]
        u, _, v = np.linalg.svd(m[:3, :3])
        m[:3, :3] = u @ v
        return m

    def step(self, w, i, ts, fs, jumps):
        """When between two photos the correction came in, if it came in one step. ARKit moves the pose by some centimetres from one frame to the next then."""
        if (w, i) not in self._steps:
            at = next((j for j in jumps if ts[i - 1] < j <= ts[i]), None)
            apart = np.linalg.norm((fs[i] @ np.linalg.inv(fs[i - 1]) - np.eye(4)) @ np.append(np.array(self.s_pose(ts[i]))[:3, 3], 1))
            if at is None and apart > 0.02:
                rs = [r for r in self.rows[self._at(ts[i - 1]) - 2: self._at(ts[i]) + 2] if r["world"] == w]
                x = np.array([np.array(r["T"])[:3, 3] for r in rs])
                if len(x) > 4:
                    off = np.linalg.norm(x[3:] - 3 * x[2:-1] + 3 * x[1:-2] - x[:-3], axis=1)        # what is left of an even motion
                    k = int(np.argmax(off))
                    if off[k] > 0.5 * apart:
                        d = np.linalg.norm(np.diff(x, axis=0), axis=1)[k: k + 3]
                        at = rs[k + 1 + int(np.argmax(d))]["t"]
            self._steps[w, i] = at
        return self._steps[w, i]

    def _at(self, t):
        return max(2, int(np.searchsorted(self._t, t)))

    def s_pose(self, t):
        return self.rows[min(self._at(t), len(self.rows) - 1)]["T"]

    def camera(self, r, w=None, h=None):
        W, H = r["size"]
        w, h = w or W, h or H
        K = np.array(r["K"], float)
        K[0, 0] *= w / W; K[1, 1] *= h / H
        K[0, 2] = (K[0, 2] + 0.5) * w / W - 0.5; K[1, 2] = (K[1, 2] + 0.5) * h / H - 0.5
        T = self.fix(r) @ np.array(r["T"], float)
        if (d := self.s.drift) is not None and r["world"] == d.world:
            T = d.bent(T, r["t"]) @ T
        return Camera(K, T, w, h)

    def _read(self, r, unpack):
        d = r.get("depth")
        if not d or "depth.bin" not in self.s.names:
            return None
        try:
            return unpack(self.s.part("depth.bin", d["at"], d["bytes"]))
        except (ValueError, zlib.error):
            if (said := f"the depth at t={r['t']:.2f} is cut off or broken") not in self.s.problems:
                self.s.problems.append(said)

    def depth(self, r):
        return self._read(r, unpack_depth)

    def maps(self, rows, picture=None):
        """The maps of these rows, in order, without those that have no depth or a broken one"""
        read = house_capture.sure_depth if house_capture else lambda block: sure(*unpack_depth(block))
        for r in rows:
            if (mm := self._read(r, read)) is not None:
                yield Map(r["t"], self.camera(r, mm.shape[1], mm.shape[0]), mm, picture and (lambda r=r: picture(r)), 1.0 if r.get("turn", 0) < 0.7 else 0.4, lambda r=r: self._read(r, read))

    # ---- video
    def video_file(self, n):
        return f"video/{checked.whole(0, 999)(n, 'the number of a video'):03d}.mov"

    def pictures(self, rows, width=None, rated=False):
        """(row, RGB array), and with `rated` how much detail it has, for each of the given rows that has a picture in the video. In order; one at a time in memory."""
        by = {}
        for r in rows:
            if r.get("video") is not None:
                by.setdefault(r["video"], []).append(r)
        for n, rs in sorted(by.items()):
            name = self.video_file(n)
            if name not in self.s.names:
                self.s.problems.append(f"missing {name}")
                continue
            yield from self._decode(name, rs, width, rated)

    def _decode(self, name, rs, width, rated):
        W, H = rs[0]["size"]
        w = W if width is None else min(W, width) // 2 * 2
        h = round(H * w / W / 2) * 2
        path, want = self.s.url(name), {}
        try:
            if name not in self._times:
                self._times[name] = video.times(path)
            at = self._times[name]
            for r in rs:
                i = int(np.searchsorted(at, r.get("pts", -9) - 1))      # to the microsecond that the two may be rounded apart
                if i < len(at) and at[i] <= r.get("pts", -9) + 1:
                    want[i] = r
            for i, *shown in video.pictures(path, at, sorted(want), w, h, self.s.problems, rated):
                yield want[i], *shown
        except Broken as e:                                             # what needs no pictures goes on
            self.s.problems.append(f"no more pictures from {name}: {e}")


def sharpness(rgb):
    """Share of fine detail in a picture, for choosing between neighbours that show the same."""
    return video.detail(Image.fromarray(rgb).convert("L").resize(video.SMALL))


def turned(cam):
    """Degrees clockwise that make the picture of a camera upright"""
    up = cam.T[1, :3]
    return (0 if up[1] >= 0 else 180) if abs(up[1]) >= abs(up[0]) else 90 if up[0] < 0 else 270


NEAR_VIDEO, NEAR_PHOTO = 1.0, 2.0                                       # seconds: a picture of the video, or a photo, farther from the time asked for shows another moment. Photos without video are 2 to 3 s apart
HOLE = 3.0                                                               # seconds without a picture of the video that are worth saying


def stretches(ts):
    """(first, last) second of each stretch of video, of the seconds of its pictures"""
    ts = np.sort(np.asarray(ts, float))
    cut = np.flatnonzero(np.diff(ts) > HOLE) + 1
    return [(float(p[0]), float(p[-1])) for p in np.split(ts, cut) if len(p)]


def said_stretches(spans):
    return " and ".join(f"{a:.1f} to {b:.1f} s" for a, b in spans)


def video_note(s):
    """A line for a walk whose video does not cover it, such as of a phone that got too hot; else None"""
    if s.info.get("mode") != "walk" or "frames.jsonl" not in s.names:
        return None
    spans = stretches([r["t"] for r in s.rows("frames.jsonl", {"t": checked.time}, lambda r: r.get("video") is not None)])
    end = max([s.info.get("ended_t") or 0, *(t.t for t in s.stills.values()), *(r["t"] for r in s.poses[-1:])])
    if spans and len(spans) == 1 and spans[0][0] <= HOLE and spans[0][1] >= end - HOLE:
        return None
    return (f"VIDEO from {said_stretches(spans)} only, of {end:.0f} s" if spans else f"NO VIDEO in {end:.0f} s") + ": photos only for the rest, and `frames` gives the nearest photo there"


def save_frames(s, out, times, window=0.25, upright=True, stream=None, photos=True):
    """For each time the sharpest picture of the video within `window` seconds, or the nearest within NEAR_VIDEO. Where there is none, the nearest photo
    within NEAR_PHOTO, unless `photos` is false, and else nothing. Returns what was written."""
    st, made = stream or Stream(s), []
    have = [r for r in st.rows if r.get("video") is not None]
    photos = sorted(s.stills.values(), key=lambda p: p.t) if photos else []
    if not have and not photos:
        raise SystemExit("this session has no video (walks have one since format 1.1) and no photo")
    os.makedirs(out, exist_ok=True)
    t = np.array([r["t"] for r in have])
    asked, best = {}, {}                                            # the pictures near each time asked for; the best so far
    for k, want in enumerate(times):
        off = abs(t - want)
        near = np.flatnonzero(off <= window)
        if not len(near) and len(off) and off.min() <= NEAR_VIDEO:
            near = [np.argmin(off)]
        for i in near:
            asked.setdefault(int(i), []).append(k)
    last, place = {k: i for i in sorted(asked) for k in asked[i]}, {id(have[i]): i for i in asked}

    def save(name, im, turn):
        if upright and turn:
            im = im.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}[turn])
        im.save(name, quality=93)

    def photo(k):
        """The photo of the walk nearest to a time that has no picture of the video, under its own name"""
        p = min(photos, key=lambda p: abs(p.t - times[k]), default=None)
        if p is None or abs(p.t - times[k]) > NEAR_PHOTO:
            spans = stretches(t)
            print(f"t={times[k]:.2f}: no picture: no video and no photo near; " + (f"video from {said_stretches(spans)}" if spans else "this walk has no video"), file=sys.stderr)
            return
        name = os.path.join(out, f"t{p.t:08.3f}-photo.jpg")
        if name not in shot:
            save(name, p.photo(), p.rot)
            shot.add(name)
        made.append((k, {"file": name, "t": p.t, "asked": times[k], "world": p.world, "K": p.cam.K.tolist(), "T": p.cam.T.tolist(), "size": [p.cam.w, p.cam.h], "turned_cw_deg": p.rot if upright else 0,
                         "exposure_s": p.row["photo"].get("exposure_s"), "photo": p.id}))

    shot = set()

    def write(k):
        if k not in best:
            photo(k)
            return
        _, r, rgb = best.pop(k)
        im, cam = Image.fromarray(rgb), st.camera(r)
        turn = turned(cam)
        name = os.path.join(out, f"t{r['t']:08.3f}.jpg")
        save(name, im, turn)
        made.append((k, {"file": name, "t": r["t"], "asked": times[k], "world": r["world"], "K": r["K"], "T": cam.T.tolist(), "size": r["size"], "turned_cw_deg": turn if upright else 0,
                         "exposure_s": r.get("exposure_s")}))
    # All times are read at once, and each is written as soon as its last picture has come, so that few are held.
    left = collections.deque(sorted(last, key=last.get))
    for r, rgb, sharp in st.pictures([have[i] for i in sorted(asked)], rated=True):
        while left and last[left[0]] < place[id(r)]:
            write(left.popleft())
        for k in asked[place[id(r)]]:
            if k not in best or sharp > best[k][0]:
                best[k] = sharp, r, rgb
    for k in [*left, *(k for k in range(len(times)) if k not in last)]:
        write(k)
    return [m for _, m in sorted(made, key=lambda m: m[0])]


# ---- maps

def sure(z, conf):
    """Millimetres, 0 where the phone was not sure"""
    with np.errstate(invalid="ignore"):
        return np.where((conf >= 2) & (z > NEAR) & (z < 60), np.nan_to_num(z) * 1000 + 0.5, 0).astype("<u2")


class Map:
    """One depth map with its camera. Kept small, there can be thousands: sure depth in millimetres, 0 for the rest. With `again`, which reads the depth once more, it need not be held."""

    def __init__(self, t, cam, mm, picture, strong=1.0, again=None):
        self.t, self.cam, self.held, self.picture, self.strong, self.again, self.T = t, cam, mm, picture, strong, again, cam.T.copy()

    @property
    def mm(self):
        return self.again() if self.held is None else self.held

    def hold(self, yes=True):
        self.held = self.mm if yes else self.held if self.again is None else None

    @property
    def z(self):
        return np.where(self.mm > 0, self.mm / 1000.0, np.nan)

    def points(self):
        """In camera axes: position, direction, weight, and which pixels they are."""
        z = self.z
        z = np.where(z < FAR, z, np.nan)
        h, w = z.shape
        K = self.cam.K
        xs, ys = np.meshgrid(np.arange(w), np.arange(h))
        p = np.stack([(xs - K[0, 2]) / K[0, 0] * z, -(ys - K[1, 2]) / K[1, 1] * z, -z], -1)
        q, step = smooth(p), 2
        dx, dy = np.full_like(p, np.nan), np.full_like(p, np.nan)
        dx[:, step:-step] = q[:, 2 * step:] - q[:, :-2 * step]
        dy[step:-step] = q[2 * step:] - q[:-2 * step]
        n = np.cross(dy, dx)
        with np.errstate(all="ignore"):
            # A step in depth that no slant explains is the edge of something; the sensor puts points in the air there.
            jump = np.maximum(abs(np.diff(z, axis=1, prepend=np.nan)), abs(np.diff(z, axis=0, prepend=np.nan)))
            edge = spread(jump > 0.03 + 0.03 * z)
            n /= np.linalg.norm(n, axis=-1, keepdims=True)
            cos = -np.einsum("ijk,ijk->ij", n, p) / np.linalg.norm(p, axis=-1)
            ok = (cos > GRAZING) & ~edge & np.isfinite(cos)
        z, cos = z[ok], cos[ok]
        weight = self.strong * cos / (0.004 + 0.002 * z * z) ** 2 * 1e-4
        return p[ok].astype('f4'), n[ok].astype('f4'), weight.astype('f4')


def smooth(p):
    """Mean of 3x3, nan where any is missing."""
    out = np.full_like(p, np.nan)
    out[1:-1, 1:-1] = sum(p[1 + a:p.shape[0] - 1 + a, 1 + b:p.shape[1] - 1 + b] for a in (-1, 0, 1) for b in (-1, 0, 1)) / 9
    return out


def spread(m):
    out = m.copy()
    out[1:] |= m[:-1]; out[:-1] |= m[1:]; out[:, 1:] |= m[:, :-1]; out[:, :-1] |= m[:, 1:]
    return out


def still_maps(s, world):
    def picture(st):
        im = st.photo(small=(1024, 768))
        small = Camera(st.cam.K.copy(), st.cam.T, im.width, im.height)
        k = im.width / st.cam.w
        small.K[:2] *= k; small.K[:2, 2] += 0.5 * k - 0.5
        return np.asarray(im), small
    for st in s.usable(world):
        d = st.row.get("depth")
        if d:
            z, conf = st.depth()
            cam = Camera(d["K"], st.fix @ np.array(d["T"], float), z.shape[1], z.shape[0])
            yield Map(st.t, cam, sure(z, conf), lambda st=st: picture(st), 1.0 if st.row["turn_rps"] < TURNING else 0.1, lambda st=st: sure(*st.depth()))


def stream_rows(s, world, most=4000, rate=None):
    """The recording, and its rows whose depth is good for a cloud, none of it read yet"""
    st = Stream(s)
    rows, j = [], 0
    for r in st.rows:
        while st.rows[j + 1]["t"] <= r["t"] - 0.03 if j + 1 < len(st.rows) else False:
            j += 1                                                  # how fast it turned over the last 30 ms: between two frames that is mostly noise
        prev = st.rows[j]
        if prev["world"] == r["world"] == world and r["t"] > prev["t"]:
            a = np.array(prev["T"])[:3, :3].T @ np.array(r["T"])[:3, :3]
            r["turn"] = float(np.arccos(np.clip((np.trace(a) - 1) / 2, -1, 1)) / (r["t"] - prev["t"]))
        if r.get("depth") and r["world"] == world and r["tracking"] == "normal" and r.get("turn", 0) < TURNING:
            rows.append(r)
    if rate:                                                        # as if fewer had been recorded
        kept, due = [], -1.0
        for r in rows:
            if r["t"] >= due - 0.02:
                kept.append(r)
                due = max(due + 1 / rate, r["t"] + 0.5 / rate)
        rows = kept
    return st, rows[:: -(-len(rows) // most) or 1]


def stream_maps(s, world, most=4000, rate=None):
    st, rows = stream_rows(s, world, most, rate)
    number, at = {id(r): i for i, r in enumerate(rows)}, {"last": None, "pictures": None, "ahead": None}

    def picture(r):
        """The maps are asked for theirs in order, so the video is read once, from start to end."""
        i = number[id(r)]
        if at["last"] is None or not at["last"] <= i <= at["last"] + 100:
            at.update(pictures=st.pictures(rows[i:], 480), ahead=None)                 # 480x360 is finer than the depth
        at["last"] = i
        while at["ahead"] is None or at["ahead"][0]["t"] < r["t"]:
            at["ahead"] = next(at["pictures"], None)
            if at["ahead"] is None:
                return None
        q, rgb = at["ahead"]
        return (rgb, st.camera(q, rgb.shape[1], rgb.shape[0])) if q is r else None
    return st.maps(rows, picture)


# ---- cells

def keys(p, size, n=None):
    """One number per cell; with directions, the six ways a surface can face are kept apart, so that corners stay sharp."""
    i = np.floor(p / size).astype(np.int64) + (1 << 18)
    k = (i[:, 0] << 38) | (i[:, 1] << 19) | i[:, 2]
    if n is not None:
        a = np.argmax(abs(n), 1)
        k = k * 6 + 2 * a + (n[np.arange(len(n)), a] > 0)
    return k


class Cells:
    """Weighted sums per cell. Maps are folded in by batches, so memory follows the size of the place and not the length of the walk."""
    W = 11                                     # weight, position 3, direction 3, colour 3, weight of colour
    BATCH = 2_000_000

    def __init__(self, size):
        self.size, self.done, self.used = size, 0, 0                    # rows that are one per cell, and those with the maps after them
        self.rows, self.spare = self.room(self.BATCH), self.room(0)

    def room(self, n):
        return np.empty(n, np.int64), np.empty((n, self.W)), np.empty(n, np.int32)

    @property
    def k(self): return self.fold().rows[0][:self.done]

    @property
    def v(self): return self.fold().rows[1][:self.done]

    @property
    def n(self): return self.fold().rows[2][:self.done]

    def add(self, p, n, w, c=None, cw=None):
        v = np.zeros((len(p), self.W))
        v[:, 0], v[:, 1:4], v[:, 4:7] = w, p * w[:, None], n * w[:, None]
        if c is not None:
            v[:, 7:10], v[:, 10] = c * cw[:, None], cw
        k, v, _ = self.sums(keys(p, self.size, n), v, np.ones(len(p), np.int32))
        if self.used + len(k) > len(self.rows[0]):
            self.fold(len(k))
        to = slice(self.used, self.used + len(k))
        for a, x in zip(self.rows, (k, v, 1)):                          # 1: counts maps, not pixels
            a[to] = x
        self.used = to.stop

    def fold(self, more=0):
        """Makes one row per cell again. The rows go back and forth between two pieces of memory: new ones each time were seldom given back."""
        if self.used > self.done or more:
            if len(self.spare[0]) < self.used:
                self.spare = self.room(len(self.rows[0]))
            self.done = self.used = self.sums(*(a[:self.used] for a in self.rows), self.spare)
            self.rows, self.spare = self.spare, self.rows
            if self.done > 60_000_000:
                raise Broken("the capture has more surface than a house")
            if more and self.done + max(more, self.BATCH // 2) > len(self.rows[0]):
                self.spare = None
                new = self.room(self.done + self.done // 4 + more + self.BATCH)
                for a, b in zip(new, self.rows):
                    a[:self.done] = b[:self.done]
                self.rows, self.spare = new, self.room(0)
        return self

    @staticmethod
    def sums(k, v, n, out=None):
        """One row for each number in k, as new arrays; or in `out`, and then it returns how many."""
        o = np.argsort(k, kind="stable")
        k = k[o]
        at = np.flatnonzero(np.r_[True, k[1:] != k[:-1]]) if len(k) else np.zeros(0, int)
        m, some, ends = len(at), 1 << 17, np.r_[at, len(k)]
        K, V, N = out or (np.empty(m, k.dtype), np.empty((m, v.shape[1])), np.empty(m, n.dtype))
        K[:m] = k[at]
        if m:
            N[:m] = np.add.reduceat(n[o], at)
        for i in range(0, m, some):                                     # by pieces, as a sorted copy of all of v would double the memory
            j = min(i + some, m)
            V[i:j] = np.add.reduceat(v[o[ends[i]:ends[j]]], at[i:j] - at[i], axis=0)
        return m if out else (K, V, N)

    def means(self):
        v = self.v
        n = v[:, 4:7]
        return v[:, 1:4] / v[:, :1], n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9), v[:, 0].copy()


class Surface:
    """The place as little flat pieces, to draw points onto."""

    def __init__(self, p, n, w, size=0.04):
        self.size = size
        cell = Cells(size)
        for i in range(0, len(p), 2_000_000):
            j = slice(i, i + 2_000_000)
            cell.add(p[j], n[j], w[j])
        self.k = cell.fold().k
        self.v = cell.v[:, :7]

    def near(self, p, n, some=1 << 18):
        """Centre and direction of what all the cells around say; weight 0 where there is nothing."""
        out = np.empty((len(p), 3)), np.empty((len(p), 3)), np.empty(len(p))
        for i in range(0, len(p), some):
            for all_, part in zip(out, self._near(p[i:i + some], n[i:i + some])):
                all_[i:i + some] = part
        return out

    def _near(self, p, n):
        # Half a cell each way: eight cells that together reach at least half a cell in every direction. The points of one cell have the same eight.
        k, back = np.unique(keys(p - self.size / 2, self.size, n), return_inverse=True)
        total = np.zeros((len(k), 7))
        for a in (0, 1):
            for b in (0, 1):
                for c in (0, 1):
                    q = k + 6 * ((a << 38) + (b << 19) + c)
                    i = np.minimum(np.searchsorted(self.k, q), len(self.k) - 1)
                    hit = self.k[i] == q
                    total[hit] += self.v[i[hit]]
        w = np.maximum(total[:, 0], 1e-12)
        m = total[:, 4:7]
        return (total[:, 1:4] / w[:, None])[back], (m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12))[back], total[back, 0]


# ---- putting it together

class Cubes:
    """Points sorted into cubes of one metre, to leave out most of what a camera cannot see before looking at single points."""

    def __init__(self, p, size=1.):
        k = keys(p, size)
        self.o = np.argsort(k, kind="stable")
        self.at = np.flatnonzero(np.r_[True, np.diff(k[self.o]) != 0]) if len(k) else np.zeros(0, int)
        self.end = np.r_[self.at[1:], len(k)]
        self.mid, self.r = (np.floor(p[self.o[self.at]] / size) + .5) * size, size * .87

    def seen(self, m):
        """The numbers of the points in all cubes that the map's camera may see."""
        q, h, w, K = (self.mid - m.T[:3, 3]) @ m.T[:3, :3], m.cam.h, m.cam.w, m.cam.K
        x, y, z = q[:, 0], q[:, 1], -q[:, 2]
        ok = (z > -self.r) & (np.linalg.norm(q, axis=1) < 1.5 * FAR + self.r)     # FAR along the axis is farther in the corners of the picture
        for a, b, c in ((K[0, 0], x, K[0, 2]), (-K[0, 0], x, w - 1 - K[0, 2]), (-K[1, 1], y, K[1, 2]), (K[1, 1], y, h - 1 - K[1, 2])):      # its four sides
            ok &= a * b + c * z > -self.r * np.hypot(a, c)
        return np.concatenate([self.o[a:b] for a, b in zip(self.at[ok], self.end[ok])]) if ok.any() else np.zeros(0, int)


def recolour(P, N, C, views):
    """The mean of hundreds of pictures, each off by a few millimetres, is a blur. So every point takes its colour from the one that shows it best."""
    top, cubes = np.zeros(len(P)), Cubes(P)
    for sharp, m, picture in views:
        i = cubes.seen(m)
        eye = m.T[:3, 3] - P[i]
        far = np.linalg.norm(eye, axis=1)
        cos = np.einsum("ij,ij->i", eye, N[i]) / far
        ok = (far < FAR) & (cos > 0.2)
        i, cos = i[ok], cos[ok]
        h, w = m.cam.h, m.cam.w
        q = (P[i] - m.T[:3, 3]) @ m.T[:3, :3]
        x, y = m.cam.K[0, 0] * q[:, 0] / -q[:, 2] + m.cam.K[0, 2], -m.cam.K[1, 1] * q[:, 1] / -q[:, 2] + m.cam.K[1, 2]
        ok = (q[:, 2] < -NEAR) & (x >= 0) & (y >= 0) & (x < w - 1) & (y < h - 1)
        i, cos, x, y, z = i[ok], cos[ok], np.rint(x[ok]).astype(int), np.rint(y[ok]).astype(int), -q[ok, 2]
        seen = abs(m.mm[y, x] / 1000.0 - z) < 0.03 + 0.02 * z                           # not hidden behind something
        i = i[seen]
        c, v = paint(m, P[i], picture)
        v = v * cos[seen] * np.sqrt(sharp)
        better = v > top[i]
        C[i[better]], top[i[better]] = c[better], v[better]


def paint(m, p, picture):
    """Colour of world points in the map's own picture, and how well it shows them."""
    c, w = np.zeros((len(p), 3)), np.zeros(len(p))
    if picture is None:
        return c, w
    rgb, cam = picture
    cam = Camera(cam.K, m.T @ np.linalg.inv(m.cam.T) @ cam.T, cam.w, cam.h)
    x, y, z = cam.project(p)
    with np.errstate(invalid="ignore"):
        ok = (x >= 0) & (y >= 0) & (x <= cam.w - 1) & (y <= cam.h - 1)
    c[ok] = rgb[np.rint(y[ok]).astype(int), np.rint(x[ok]).astype(int)]
    w[ok] = 1 / (0.2 + z[ok]) ** 2
    return c, w


def few(maps, most=500):
    """Every so many-th of the maps, at least `most` and less than twice as many where there are more. Of these it gives all again."""
    return maps[:: max(1, len(maps) // most)]


def seen_through(p, maps, most=500):
    """For each point: how many maps show it, and how many show something well behind it. A map that is None shows neither."""
    maps = [m for m in few(maps, most) if m is not None]
    if house_capture and len(p):
        return tuple(a.astype(np.int32) for a in house_capture.seen_through(np.ascontiguousarray(p, float), [(m.mm, m.cam.K, m.T) for m in maps]))
    yes, no, cubes = np.zeros(len(p), np.int32), np.zeros(len(p), np.int32), Cubes(p)
    for m in maps:
        cam = Camera(m.cam.K, m.T, m.cam.w, m.cam.h)
        mine = cubes.seen(m)
        c = (p[mine] - cam.origin) @ cam.T[:3, :3]
        z = -c[:, 2]
        i = np.flatnonzero((z > NEAR) & (z < FAR))
        x = np.rint(cam.K[0, 0] * c[i, 0] / z[i] + cam.K[0, 2]).astype(int)
        y = np.rint(-cam.K[1, 1] * c[i, 1] / z[i] + cam.K[1, 2]).astype(int)
        ok = (x >= 2) & (y >= 2) & (x < cam.w - 2) & (y < cam.h - 2)
        i, x, y = i[ok], x[ok], y[ok]
        d = m.z
        # All around has to be farther: next to an edge one pixel says little.
        around = np.stack([d[y + a, x + b] for a, b in ((0, 0), (-2, 0), (2, 0), (0, -2), (0, 2))])
        band = 0.05 + 0.02 * z[i]
        with np.errstate(invalid="ignore"):
            yes[mine[i[abs(around[0] - z[i]) < band]]] += 1
            no[mine[i[(around > z[i] + 1.6 * band).all(0)]]] += 1
    return yes, no


def all_of(maps):
    """The maps as a list. Where they would take a quarter of the memory that is free, they do not hold their depth, and read it again when it is asked for"""
    out, most, held = [], needs.memory() / 4, 0
    for m in maps:
        out.append(m)
        held += m.held.nbytes
        if held > most:
            for m in out:
                m.hold(False)
            held = 0
    return out


def fuse(s, world=None, voxel=VOXEL, stills=False, rate=None, say=print, where=None, colours=True):
    """The cloud as a dict of arrays: p, n, c (RGB), maps (how many saw it). Without colours the rest is the same, and no video is read for it."""
    world = world or s.main_world()
    streamed = not stills and "depth.bin" in s.names
    maps = all_of(stream_maps(s, world, rate=rate) if streamed else still_maps(s, world))
    if not maps and streamed:
        streamed, maps = False, all_of(still_maps(s, world))
    if not maps:
        raise SystemExit("no depth to put together in that world")
    say(f"{len(maps)} depth maps from {'the recording' if streamed else 'the photos'}")
    if not colours:
        for m in maps:
            m.picture = lambda: None
    c, most = None, house_capture and most_cells(needs.memory(), len(maps), max(m.cam.w * m.cam.h for m in maps), colours, streamed)
    if most:
        c = compiled(maps, voxel, streamed, most)
    if c is None:
        if house_capture:
            say("there is little memory: put together square by square, which takes several times as long")
        c = put_together(maps, voxel, streamed, where, say)
    say(f"{c['cells']} cells, {c['drawn']} after drawing together; dropped {c['seen_through']} seen through or moving, {c['alone']} alone, {c['seen_once']} seen once")
    say(f"{len(c['p'])} points")
    return {"cameras": maps, **{k: c[k] for k in ("p", "n", "maps", *["c"] * colours)}}


class Aside:
    """Rows on the disk, each lot under a key, and read back by key. The file has no name: the system takes it away however the program ends."""
    def __init__(self, row, where=None):
        self.row, self.lots, self.file = row, {}, tempfile.TemporaryFile(dir=where)

    def __del__(self):
        self.file.close()

    def put(self, key, rows):
        self.lots.setdefault(key, []).append((self.file.seek(0, os.SEEK_END), len(rows)))
        self.file.write(rows.tobytes())

    def some(self, key, most=1 << 17):
        """The rows of a key in the order in which they came, at most so many at a time"""
        for at, n in self.lots.get(key, []):
            for i in range(0, n, most):
                out = np.empty(min(most, n - i), self.row)
                self.file.seek(at + i * out.itemsize)
                if self.file.readinto(out.view("u1")) != out.nbytes:
                    raise OSError(0, "what was set aside on the disk is cut off")
                yield out

    def get(self, key):
        """All of them"""
        out, i = np.empty(sum(n for _, n in self.lots.get(key, [])), self.row), 0
        for rows in self.some(key):
            out[i:i + len(rows)] = rows
            i += len(rows)
        return out


class Stretches:
    """The cells of one stretch of the walk after another, written out by the square of the place that they are in, and read back square by square."""
    ROW = np.dtype([("k", "<i8"), ("v", "<f8", Cells.W), ("n", "<i4")])                # whole precision: with less, thresholds fall otherwise
    MARGIN = 0.2                                                                 # metres round a square that its work needs to see

    def __init__(self, where, voxel, margin=MARGIN):
        self.rows, self.voxel, self.across, self.squares, self.written, self.margin = Aside(self.ROW, where), voxel, round(TILE / voxel), set(), 0, margin

    def cells(self, k):
        """The numbers along x and z of the cells with these keys, which hold a direction too"""
        at = k // 6
        return (at >> 38) - (1 << 18), (at & ((1 << 19) - 1)) - (1 << 18)

    def write(self, cell):
        """Writes out what a Cells holds, and empties it."""
        cell.fold()
        self.written += cell.done
        if self.written > WRITTEN:
            raise Broken("the capture has more surface than a house")
        k, v, n = (a[:cell.done] for a in cell.rows)
        x, z = self.cells(k)
        a, b = x // self.across, z // self.across
        o = np.lexsort((b, a))
        at = np.flatnonzero(np.r_[True, (np.diff(a[o]) != 0) | (np.diff(b[o]) != 0)]) if len(o) else []
        for i, j in zip(at, [*at[1:], len(o)]):
            mine = o[i:j]
            rows = np.empty(len(mine), self.ROW)
            rows["k"], rows["v"], rows["n"] = k[mine], v[mine], n[mine]
            x0, z0 = int(a[mine[0]]), int(b[mine[0]])
            self.rows.put((x0, z0), rows)
            # A point near a side may be drawn over it, into a square that nothing was seen in yet.
            def near(c, q):
                at = c - q * self.across                                        # the cell within the square
                return [int(q), *([int(q) - 1] if at.min() < 10 else []), *([int(q) + 1] if at.max() >= self.across - 10 else [])]
            self.squares |= {(i, j) for i in near(x[mine], x0) for j in near(z[mine], z0)}
        cell.done = cell.used = 0

    def whole(self, x, z):
        """A square as a part of the place: its first cell along x and the one after its last, and the same along z"""
        return x * self.across, (x + 1) * self.across, z * self.across, (z + 1) * self.across

    def within(self, part):
        """The rows of a part and its margin, some at a time. Those of one cell come in the order of time"""
        reach, n = round(self.margin / self.voxel), self.across
        x0, x1, z0, z1 = part[0] - reach, part[1] + reach, part[2] - reach, part[3] + reach
        for at in ((i, j) for i in range(x0 // n, (x1 - 1) // n + 1) for j in range(z0 // n, (z1 - 1) // n + 1)):
            for rows in self.rows.some(at):
                a, b = self.cells(rows["k"])
                yield rows[(a >= x0) & (a < x1) & (b >= z0) & (b < z1)]

    def many(self, part):
        """How many rows that are"""
        return sum(map(len, self.within(part)))

    def read(self, part):
        """One row per cell of a part and its margin, over all stretches: keys, sums, counts"""
        n, i = self.many(part), 0
        k, v, count = np.empty(n, np.int64), np.empty((n, Cells.W)), np.empty(n, np.int32)
        for rows in self.within(part):
            j = i + len(rows)
            k[i:j], v[i:j], count[i:j] = rows["k"], rows["v"], rows["n"]
            i = j
        return Cells.sums(k, v, count) if n else (None, None, None)


def enough(need, free):
    """Ends in one line what needs more bytes of memory than are free, before the system ends it without a word"""
    if need > free:
        raise Broken(f"this capture needs {need / 1e9:.1f} GB of memory, and {free / 1e9:.1f} GB are free")


def halved(part, many, free, least):
    """A part of the place as it is, or in halves of halves, each small enough for the memory that is `free()`. many(part) says how many rows it has. Under `least` cells little is gained, as each needs its margin too: then there is not enough."""
    x0, x1, z0, z1 = part
    need, long = ROW * many(part), max(x1 - x0, z1 - z0)
    if need <= free():
        yield part
        return
    if long < 2 * least:
        enough(need, free())
    x, z = ((x0 + x1) // 2, z1) if long == x1 - x0 else (x1, (z0 + z1) // 2)
    for half in (x0, x, z0, z), ((x, x1, z0, z1) if z == z1 else (x0, x1, z, z1)):
        yield from halved(half, many, free, least)


def most_cells(free, maps, pixels, colours, streamed):
    """How many cells the compiled module may hold with so many bytes of memory free; 0 where it cannot work. As measured: 200 bytes for each cell while it
    finishes, 230 for each pixel of the 32 maps that it works on at once, a thousand maps that it looks through again, and the pictures it takes colours from."""
    held = 230 * 32 * pixels + 2 * pixels * min(maps, 1000) + colours * (.4e9 if streamed else min(2e9, 2.4e6 * maps))
    return int(min(SURFACE, max(0, free - held) / 200))


def compiled(maps, voxel, streamed, most=SURFACE):
    """put_together by the module house_capture. None where the place has more than `most` cells, and that is not more than a house has"""
    f = house_capture.Fusion(len(maps), maps[0].t, maps[-1].t, voxel=voxel, streamed=streamed, most_cells=most)
    try:
        for m in maps:
            shown = m.picture()
            f.add(m.t, m.mm, m.cam.K, m.T, m.strong, shown and (shown[0], shown[1].K, shown[1].T))
        c = f.finish()
    except ValueError as e:
        if "more surface" in str(e) and most < SURFACE:
            return None
        raise Broken(f"the depth cannot be put together: {e}")
    checked.place(c["p"])
    return c


def put_together(maps, voxel, streamed, where=None, say=lambda *_: None):
    """What the compiled module does, by numpy on one processor: maps in the order of time, to p, n, c and maps (how many saw each point), and how
    many points were left out. The cells are written out, to a file in the folder `where`, and then worked on square by square, so that the memory does
    not grow with the walk."""
    written, cell, best, most = Stretches(where, voxel), Cells(voxel), {}, min(HELD, needs.memory() // STRETCH // 2)
    every = max(0.5, (maps[-1].t - maps[0].t) / 600)                # the sharpest picture of each half second, for the colours
    for i, m in enumerate(maps, 1):
        p, n, w = m.points()
        R = m.T[:3, :3]
        q = p @ R.T + m.T[:3, 3]
        shown = m.picture()
        cell.add(q, n @ R.T, w, *paint(m, q, shown))
        if cell.used > 1.5 * most:
            cell.fold()
            if cell.done > most:
                written.write(cell)
        if shown is not None:
            k, sharp = int(m.t / every) if streamed else m.t, sharpness(shown[0])
            if k not in best or sharp > best[k][0]:
                best[k] = sharp, m, (shown[0].copy(), shown[1])
        if i % 200 == 0:
            say(f".. depth maps: {i} of {len(maps)}")
    written.write(cell)
    views = [best[k] for k in sorted(best)]
    del cell                                                            # its memory is needed now
    maps = few(maps)
    enough(sum(2 * m.cam.w * m.cam.h for m in maps if m.held is None), needs.memory())
    for m in maps:
        m.hold()
    said, done, squares, room = dict(cells=0, drawn=0, seen_through=0, alone=0, seen_once=0), [], sorted(written.squares), needs.memory()
    free = lambda: room - POINT * sum(len(a[0]) for a in done)
    for i, at in enumerate(squares, 1):
        for part in halved(written.whole(*at), written.many, free, round(2 * written.margin / voxel)):
            made = square(written, part, maps, voxel, streamed, views, said)
            if said["cells"] > SURFACE:
                raise Broken("the capture has more surface than a house")
            if made is not None:
                done.append(made)
        if i % max(1, len(squares) // 5) == 0:
            say(f".. squares of the place: {i} of {len(squares)}")
    if not done:
        return {**said, "p": np.zeros((0, 3)), "n": np.zeros((0, 3)), "c": np.zeros((0, 3), "u1"), "maps": np.zeros(0, int)}
    order = np.argsort(np.concatenate([a[0] for a in done]), kind="stable")          # by cell, whatever square it was in
    p, n, c, count = (np.concatenate([a[i] for a in done])[order] for i in (1, 2, 3, 4))
    checked.place(p)                                                    # all of it together: each square alone is small
    return {**said, "p": p, "n": n, "c": c, "maps": count}


def square(written, part, maps, voxel, streamed, views, said):
    """The points of one part of the place: (keys, p, n, c, maps), or None. Adds to `said`."""
    k, v, count = written.read(part)
    if k is None:
        return None
    x0, x1, z0, z1 = part

    def own(p, more=0.):
        return (p[:, 0] >= x0 * voxel - more) & (p[:, 0] < x1 * voxel + more) & (p[:, 2] >= z0 * voxel - more) & (p[:, 2] < z1 * voxel + more)
    a, b = written.cells(k)
    said["cells"] += int(((a >= x0) & (a < x1) & (b >= z0) & (b < z1)).sum())
    W = v[:, 0].copy()
    P, N = v[:, 1:4] / v[:, :1], v[:, 4:7] / np.maximum(np.linalg.norm(v[:, 4:7], axis=1, keepdims=True), 1e-9)
    checked.place(P)
    C = v[:, 7:10] / np.maximum(v[:, 10:], 1e-12)
    del k, v

    # The sensor's noise and what is left of the drift: draw each point along its direction onto the surface around it.
    around = Surface(P, N, W, 0.04)
    for _ in range(2):
        c, cn, cw = around.near(P, N)
        ok = (np.einsum("ij,ij->i", cn, N) > 0.85) & (cw > W)
        step = np.einsum("ij,ij->i", c - P, cn)
        P = P + (np.where(ok, np.clip(step, -0.03, 0.03), 0))[:, None] * cn
    N = np.where(ok[:, None], cn, N)
    # Then once more one point per cell: layers that now lie on each other become one.
    k, v = keys(P, voxel, N), np.empty((len(P), 10))
    v[:, 0], v[:, 1:4], v[:, 4:7], v[:, 7:10] = W, P * W[:, None], N * W[:, None], C * W[:, None]
    del c, cn, cw, ok, step, P, N, W, C, around
    k, v, count = Cells.sums(k, v, count)
    P, C = v[:, 1:4] / v[:, :1], v[:, 7:10] / v[:, :1]
    N = v[:, 4:7] / np.maximum(np.linalg.norm(v[:, 4:7], axis=1, keepdims=True), 1e-9)
    del v
    near = own(P, 0.12)                                                  # what the cleaning of this square has to see
    k, P, C, N, count = k[near], P[near], C[near], N[near], count[near]
    if not len(P):
        return None
    mine = own(P)
    said["drawn"] += int(mine.sum())

    # Cleaning is judged on 3 cm pieces: a single pixel is too noisy a witness.
    key = keys(P, 0.03, N)
    u, first, back = np.unique(key, return_index=True, return_inverse=True)
    mean = np.stack([np.bincount(back, P[:, i]) for i in range(3)], 1) / np.bincount(back)[:, None]
    yes, no = seen_through(mean, maps)
    gone = no > np.maximum(1, 0.5 * yes)
    alone = crowd(mean, np.bincount(back)) < 12
    few = np.zeros(len(u), bool) if not streamed else np.bincount(back, count) / np.bincount(back) < 1.5
    said["seen_through"] += int((gone[back] & mine).sum())
    said["alone"] += int(((alone & ~gone)[back] & mine).sum())
    said["seen_once"] += int(((few & ~alone & ~gone)[back] & mine).sum())
    keep = ~(gone | alone | few)[back] & mine
    if not keep.any():
        return None
    k, P, N, C, count = k[keep], P[keep], N[keep], C[keep], count[keep]
    recolour(P, N, C, views)
    return k, P, N, np.clip(np.rint(C), 0, 255).astype("u1"), np.minimum(count, 65535)


def taken(locks, say, what):
    """Waits until this process has one of these locks. The system gives a lock back when the process that has it ends, however it ends."""
    until, told = time.monotonic() + WAIT, False
    while True:
        for f in locks:
            with contextlib.suppress(BlockingIOError):
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
        if time.monotonic() > until:
            raise SystemExit(f"waited {WAIT // 60} minutes for {what}, and it is not done")
        if not told:
            say(f".. waiting for {what}")
        told = True
        time.sleep(.2)      # noqa: TID251  The system has no wait for one of several locks, nor one with a limit; WAIT ends this loop


@contextlib.contextmanager
def turn(say):
    """Waits while as many walks are being put together as this computer has memory for: a long one takes some gigabytes. Nothing under it takes a lock."""
    free, locks = max(1, int(needs.memory() // 3e9)), []
    try:
        for i in range(free):
            name = os.path.join(tempfile.gettempdir(), f"house-capture-{os.getuid()}-{i}.lock")
            locks.append(os.open(name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
        taken(locks, say, f"another walk: {free} at a time are put together on this computer, for its memory")
    except OSError:
        pass                                                                # no locks here: then nobody waits
    try:
        yield
    finally:
        for f in locks:
            os.close(f)


def folders(s):
    """Where what is made of a walk is kept: the shared folder, or beside the capture where that one cannot be written to"""
    return shared(), os.path.splitext(s.path)[0] + ".cache"


def shared():
    """One folder for all commands and agents of a user. The names in it go by the content of a walk, never by its name or place."""
    caches = "~/Library/Caches" if sys.platform == "darwin" else os.environ.get("XDG_CACHE_HOME") or "~/.cache"      # Time Machine leaves the first out
    return os.path.abspath(os.path.expanduser(os.environ.get("HOUSE_CAPTURE_CACHE") or os.path.join(caches, "house-capture")))


def used(path):
    """Notes that a kept file was used now: tidy goes by it"""
    with contextlib.suppress(OSError):
        os.utime(path)


def tidy(folder, now=None):
    """Deletes what is OLD, and what was used longest ago until the rest is under MOST, or under less where the disk is nearly full. A walk that still lies in
    somebody's own folder does not count, as deleting it would free nothing. Never what was used within the hour, as a command may be at it; nor, for a day, what an agent left or a file that is being written.
    A note on what an agent left goes only by its age, which is that of the result: without it nobody would know that the result was replaced.
    Locks stay: they are empty, and one that goes while somebody waits for it locks nothing."""
    now, total, found, most = now or time.time(), 0, [], MOST
    with contextlib.suppress(OSError):
        for name in os.listdir(folder):
            if name.startswith(KEPT) and not name.endswith(".lock"):
                with contextlib.suppress(OSError):                          # another command may have deleted it
                    found.append((os.lstat(os.path.join(folder, name)), name))
        most = min(MOST, shutil.disk_usage(folder).free / FREE)
    for st, name in sorted((f for f in found if stat.S_ISREG(f[0].st_mode) and f[0].st_nlink == 1), key=lambda f: -f[0].st_mtime):
        age, total = now - st.st_mtime, total + st.st_size
        needed = age < (DAY if name.startswith("left-") or name.endswith(".new") else HOUR)
        if not needed and (age > OLD or total > most and not name.startswith("note-")):
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(folder, name))
                total -= st.st_size


def locked(path):
    """The open file whose lock is that of `path`"""
    return os.fdopen(os.open(path + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "r+")


def private(folder):
    """Makes the folder, for its user alone. A link is refused, and a folder of somebody else: the names in it are known, so they could put a file or a link there first.
    One of its user's own that others may write to, as earlier versions left it, is closed to them, and what is kept in it goes, as anybody may have put them there."""
    os.makedirs(folder, 0o700, exist_ok=True)
    why = "it is a link to somewhere else" if os.path.islink(folder) else None
    at = None if why else os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        if not why and os.fstat(at).st_uid != os.geteuid():
            why = "it belongs to somebody else"
        if why:
            raise OSError(0, f"{why}. Delete it, or move the capture to a folder that only you can write to")
        if os.fstat(at).st_mode & 0o022:
            os.fchmod(at, 0o700)
            for name in os.listdir(at):
                if name.startswith(KEPT) and not stat.S_ISDIR(os.lstat(name, dir_fd=at).st_mode):
                    os.unlink(name, dir_fd=at)
    finally:
        if at is not None:
            os.close(at)


def version():
    """What makes clouds: this code and the compiled one. Another version does not take a cloud of this one, and makes it again"""
    mine = hashlib.sha256(repr(house_capture and house_capture.__version__).encode())
    for name in CODE:
        with open(os.path.join(HERE, name), "rb") as f:
            mine.update(f.read())
    return mine.hexdigest()[:16]


def cloud_of(s, world=None, stills=False, rate=None):
    """The name of the file with that cloud"""
    return f"cloud-{name_of(s, (world or s.main_world(), stills, rate))}.npz"


def name_of(s, asked, *more):
    """A name for what was made of a walk, and of what was asked of it, by the code of the cloud and of the files `more`: other code, another walk or another drift have another"""
    mine = hashlib.sha256()
    for name in (*CODE, *more):
        with open(os.path.join(HERE, name), "rb") as f:
            mine.update(f.read())
    mine.update(repr((s.contents(), asked, house_capture and house_capture.__version__)).encode())
    if s.drift is not None:
        mine.update(repr((s.drift.world, s.drift.slid())).encode())
    return mine.hexdigest()[:16]


def kept(s, world=None, stills=False, rate=None, say=print, colours=False):
    """What fuse gives, without its cameras. It is made once and kept in the shared folder, for every command and every agent that asks for the same one.
    Its colours, c, are half of the work, and next to nobody looks at them: they are there only when somebody has asked for them."""
    world = world or s.main_world()
    name, lock = cloud_of(s, world, stills, rate), None

    def read():
        try:
            with np.load(path, allow_pickle=False) as z:
                c = {k: z[k] for k in ("p", "n", "maps", *["c"] * ("c" in z or colours))}       # one without the colours that are asked for is made again
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            return None
        checked.place(c["p"])
        used(path)
        say(f"{len(c['p'])} points, made before and used again: {path}")
        return c
    for folder in folders(s):
        path = os.path.join(folder, name)
        try:
            private(folder)
            if (c := read()) is not None:                                   # also where this command may only read
                return c
            lock = locked(path)
            break
        except OSError as e:
            say(f"the cloud is not kept in {folder}: {e.strerror}")
    if lock is None:
        with turn(say):
            return fuse(s, world, stills=stills, rate=rate, say=say, colours=colours)
    with lock:                                                              # closing it, also by a crash, lets the next one in
        if (c := read()) is None:
            new = f"{path}.{os.getpid()}.new"
            with contextlib.suppress(OSError):                             # a disk on the network may have no locks
                taken([lock], say, "another command that puts the same walk together")
                new = path + ".new"                                        # one name under the lock: what is there was left by a killed command
            if (c := read()) is None:
                told = colours and len(s.problems)
                with turn(say):
                    c = fuse(s, world, stills=stills, rate=rate, say=say, where=folder, colours=colours)
                c = {"p": c["p"].astype("f4"), "n": c["n"].astype("f4"), "maps": c["maps"].astype("<u2"), **{k: c[k] for k in c if k == "c"}}
                if colours and len(s.problems) > told:                      # black where no picture came: kept, it would be used again without a word
                    say("the cloud is not kept, as not all of it could be read (see PROBLEM): the next run makes it again")
                    return c
                try:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(new)
                    with os.fdopen(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "wb") as f:
                        np.savez(f, **c)
                    os.replace(new, path)                                  # never half a file under its name
                    tidy(folder)
                except OSError as e:
                    say(f"the cloud is not kept: {e.strerror}: {path}")
                finally:                                                   # also where the program is told to end
                    with contextlib.suppress(OSError):
                        os.remove(new)
    return c


def crowd(p, count, size=0.05):
    """Points in the cells around each: a surface has many, a stray has not."""
    if house_capture and len(p):
        return house_capture.crowd(np.ascontiguousarray(p, float), np.ascontiguousarray(count, float), size)
    i = np.floor(p / size).astype(np.int64) + (1 << 18)
    pack = lambda i: (i[:, 0] << 38) | (i[:, 1] << 19) | i[:, 2]
    k, inv = np.unique(pack(i), return_inverse=True)
    n = np.bincount(inv, count)
    total = np.zeros(len(p))
    for a in (-1, 0, 1):
        for b in (-1, 0, 1):
            for c in (-1, 0, 1):
                q = pack(i + [a, b, c])
                j = np.minimum(np.searchsorted(k, q), len(k) - 1)
                total += np.where(k[j] == q, n[j], 0)
    return total


def write_cloud(path, cloud):
    rgb = "c" in cloud
    with open(path, "wb") as f:
        f.write((f"ply\nformat binary_little_endian 1.0\ncomment metres, +y up\nelement vertex {len(cloud['p'])}\n" + "".join(f"property float {a}\n" for a in ("x", "y", "z", "nx", "ny", "nz"))
                 + "property uchar red\nproperty uchar green\nproperty uchar blue\n" * rgb + "property ushort maps\nend_header\n").encode())
        a = np.zeros(len(cloud["p"]), [("p", "<f4", 3), ("n", "<f4", 3), *[("c", "u1", 3)] * rgb, ("m", "<u2")])
        a["p"], a["n"], a["m"] = cloud["p"], cloud["n"], cloud["maps"]
        if rgb:
            a["c"] = cloud["c"]
        f.write(a.tobytes())
