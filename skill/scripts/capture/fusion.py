"""One clean point cloud out of every depth map of a session, and pictures out of its video. Used by roomcapture.py fuse and frames.

How a cloud is made:
  1. Each depth map gives points with a direction. Unsure, far, edge-on and edge pixels are left out.
  2. Points are averaged in small cells, a near and square view counting for more than a far and slanted one.
  3. What later or earlier maps look straight through was not really there, or moved: it goes. So does what stands alone.
"""
import concurrent.futures, contextlib, fcntl, hashlib, multiprocessing, os, pathlib, re, subprocess, sys, tempfile, zipfile, zlib
import numpy as np
from PIL import Image

import checked
import needs
from checked import PIXELS, Broken
from roomcapture import Camera

try:
    import house_capture                    # does the heavy parts, compiled: put_together four times faster, in a third of the memory. Not needed
    house_capture.look_through              # what 0.1 did not have
except (ImportError, AttributeError):
    house_capture = None

FAR, NEAR = 5.0, 0.2                        # metres; the LiDAR is not made for more
GRAZING = 0.26                              # cosine: 75 degrees off square
VOXEL = 0.01
TILE = 3.6                                  # metres: the place is put together by squares of this, seen from above. A whole number of every cell's size
COMPILED_MOST, COMPILED_PLAIN = 900, 3000    # maps that the compiled module may be given: with pictures it takes some 2.5 GB for 1600, without 1.8 GB for 2400
PARENT, EACH = 0.9e9, 0.5e9                   # bytes: what fuse takes itself, and each process beside it
SURFACE = 60_000_000                         # cells of one walk: more is more surface than a house has
WRITTEN = 4 * SURFACE                        # rows that may go to disk, as a cell that is seen again later is written again
HELD = 1_000_000                            # cells held before they are written out, so that memory does not grow with the walk
MOV = ["-protocol_whitelist", "file,subfile", "-f", "mov"]    # whatever the file says it is, it is read as a video and opens nothing else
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
    """frames.jsonl, depth.bin and video/. Rows keep their order; K is filled in where the file leaves it out."""

    def __init__(self, s):
        self.s, self.rows, K, size = s, [], None, None
        for r in s.rows("frames.jsonl", checked.FRAME):
            K, size = r.get("K", K), r.get("size", size)
            if K is not None and size is not None:
                self.rows.append({**r, "K": K, "size": size})
        self._fix, self._steps, self._t = {}, {}, np.array([r["t"] for r in self.rows])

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

    def depth(self, r):
        d = r.get("depth")
        if not d or "depth.bin" not in self.s.names:
            return None
        try:
            return unpack_depth(self.s.part("depth.bin", d["at"], d["bytes"]))
        except (ValueError, zlib.error):
            self.s.problems.append(f"the depth at t={r['t']:.2f} is cut off or broken")
            return None

    def map(self, r, picture=None):
        d = self.depth(r)
        return d and Map(r["t"], self.camera(r, d[0].shape[1], d[0].shape[0]), *d, picture, 1.0 if r.get("turn", 0) < 0.7 else 0.4)

    # ---- video
    def video_file(self, n):
        return f"video/{checked.whole(0, 999)(n, 'the number of a video'):03d}.mov"

    def pictures(self, rows, width=None):
        """(row, RGB array) for each of the given rows that has a picture in the video. In order; one at a time in memory."""
        by = {}
        for r in rows:
            if r.get("video") is not None:
                by.setdefault(r["video"], []).append(r)
        for n, rs in sorted(by.items()):
            name = self.video_file(n)
            if name not in self.s.names:
                self.s.problems.append(f"missing {name}")
                continue
            yield from self._decode(self.s.url(name), rs, width)

    def _decode(self, path, rs, width):
        W, H = rs[0]["size"]
        w = W if width is None else min(W, width) // 2 * 2
        h = round(H * w / W / 2) * 2
        want = {r["pts"]: r for r in rs if "pts" in r}
        if not want:
            return
        times = video_times(path)                                   # microseconds, of each picture in the file
        # Far apart: jump to each. Close together: read through once.
        span = [(min(want), max(want))] if len(want) * 4 > len(times) or max(want) - min(want) < 2_000_000 * len(want) else [(p, p) for p in sorted(want)]
        for a, b in span:
            i, j = np.searchsorted(times, a - 500), np.searchsorted(times, b + 500)
            if i == j:
                continue
            start = (times[i - 1] + times[i]) / 2e6 if i else 0
            p = subprocess.Popen(["ffmpeg", "-v", "error", "-ss", f"{start:.6f}", *MOV, "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough", "-frames:v", str(j - i),
                                  "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                for k in range(i, j):
                    raw = p.stdout.read(w * h * 3)
                    if len(raw) < w * h * 3:
                        break
                    near = want.get(int(times[k])) or next((want[q] for q in (int(times[k]) - 1, int(times[k]) + 1) if q in want), None)
                    if near is not None:
                        yield near, np.frombuffer(raw, "u1").reshape(h, w, 3)
            finally:                                                # also where nobody asks for the rest: else it waits with its 150 MB until this process ends
                p.kill(); p.stdout.close(); p.wait()


def video_times(path):
    """When each picture of a video is, in microseconds from its start. Also works for one that was cut off by a kill."""
    out = subprocess.run(["ffprobe", "-v", "error", *MOV, "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", "-i", path], capture_output=True, text=True).stdout
    return np.array(sorted(round(float(x.strip(",")) * 1e6) for x in out.split() if re.fullmatch(r"\d{1,9}(\.\d{1,9})?", x.strip(","))), dtype=np.int64)


def sharpness(rgb):
    """Share of fine detail in a picture, for choosing between neighbours that show the same."""
    g = np.asarray(Image.fromarray(rgb).convert("L").resize((640, 480)), float)
    return float(np.var(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]))


def turned(cam):
    """Degrees clockwise that make the picture of a camera upright"""
    up = cam.T[1, :3]
    return (0 if up[1] >= 0 else 180) if abs(up[1]) >= abs(up[0]) else 90 if up[0] < 0 else 270


def save_frames(s, out, times, window=0.25, upright=True):
    """For each time the sharpest picture within `window` seconds. Returns what was written."""
    st, made = Stream(s), []
    have = [r for r in st.rows if r.get("video") is not None]
    if not have:
        raise SystemExit("this session has no video (walks have one since format 1.1)")
    os.makedirs(out, exist_ok=True)
    t = np.array([r["t"] for r in have])
    for want in times:
        near = [have[i] for i in np.flatnonzero(abs(t - want) <= window)] or [have[int(np.argmin(abs(t - want)))]]
        best = max(st.pictures(near), key=lambda p: sharpness(p[1]), default=None)
        if best is None:
            print(f"t={want:.2f}: no picture there", file=sys.stderr)
            continue
        r, rgb = best
        im, cam = Image.fromarray(rgb), st.camera(r)
        turn = turned(cam)
        if upright and turn:
            im = im.transpose({90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}[turn])
        name = os.path.join(out, f"t{r['t']:08.3f}.jpg")
        im.save(name, quality=93)
        made.append({"file": name, "t": r["t"], "asked": want, "world": r["world"], "K": r["K"], "T": cam.T.tolist(), "size": r["size"], "turned_cw_deg": turn if upright else 0,
                     "exposure_s": r.get("exposure_s")})
    return made


# ---- maps

class Map:
    """One depth map with its camera. Kept small, there can be thousands: sure depth in millimetres, 0 for the rest."""

    def __init__(self, t, cam, z, conf, picture, strong=1.0):
        self.t, self.cam, self.picture, self.strong = t, cam, picture, strong
        with np.errstate(invalid="ignore"):
            self.mm = np.where((conf >= 2) & (z > NEAR) & (z < 60), np.nan_to_num(z) * 1000 + 0.5, 0).astype("<u2")
        self.T = cam.T.copy()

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
            yield Map(st.t, cam, z, conf, lambda st=st: picture(st), 1.0 if st.row["turn_rps"] < TURNING else 0.1)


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
    number, at = {id(r): i for i, r in enumerate(rows)}, {"by": None, "last": 0, "pictures": None, "ahead": None}

    def picture(r):
        """The maps are asked for theirs in order, so the video is read once, from start to end: by each process from where it begins."""
        i = number[id(r)]
        if at["by"] != os.getpid() or not at["last"] <= i <= at["last"] + 100:
            at.update(by=os.getpid(), pictures=st.pictures(rows[i:], 480), ahead=None)                 # 480x360 is finer than the depth
        at["last"] = i
        while at["ahead"] is None or at["ahead"][0]["t"] < r["t"]:
            at["ahead"] = next(at["pictures"], None)
            if at["ahead"] is None:
                return None
        q, rgb = at["ahead"]
        return (rgb, st.camera(q, rgb.shape[1], rgb.shape[0])) if q is r else None
    for r in rows:
        if m := st.map(r, lambda r=r: picture(r)):
            yield m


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
        q, (h, w), K = (self.mid - m.T[:3, 3]) @ m.T[:3, :3], m.mm.shape, m.cam.K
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
        h, w = m.mm.shape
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


def seen_through(p, maps, most=500):
    """For each point: how many maps show it, and how many show something well behind it."""
    maps = maps[:: max(1, len(maps) // most)]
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


def fuse(s, world=None, voxel=VOXEL, stills=False, rate=None, say=print, where=None, colours=True):
    """The cloud as a dict of arrays: p, n, c (RGB), maps (how many saw it). Without colours the rest is the same, and no video is read for it."""
    world = world or s.main_world()
    streamed = not stills and "depth.bin" in s.names
    maps = list(stream_maps(s, world, rate=rate) if streamed else still_maps(s, world))
    if not maps and streamed:
        streamed, maps = False, list(still_maps(s, world))
    if not maps:
        raise SystemExit("no depth to put together in that world")
    say(f"{len(maps)} depth maps from {'the recording' if streamed else 'the photos'}")
    # The compiled module is faster, but holds the whole walk at once: a third of what numpy once took, which was 1.5 GB for 100 maps a minute.
    fast = house_capture is not None and len(maps) <= (COMPILED_MOST if colours else COMPILED_PLAIN)
    if not colours:
        for m in maps:
            m.picture = lambda: None
    c = compiled(maps, voxel, streamed) if fast else put_together(maps, voxel, streamed, where, say)
    say(f"{c['cells']} cells, {c['drawn']} after drawing together; dropped {c['seen_through']} seen through or moving, {c['alone']} alone, {c['seen_once']} seen once")
    say(f"{len(c['p'])} points")
    return {"cameras": maps, **{k: c[k] for k in ("p", "n", "maps", *["c"] * colours)}}


class Stretches:
    """The cells of one stretch of the walk after another, written out by the square of the place that they are in, and read back square by square."""
    ROW = np.dtype([("k", "<i8"), ("v", "<f8", Cells.W), ("n", "<i4")])                # whole precision: with less, thresholds fall otherwise
    MARGIN = 0.2                                                                 # metres round a square that its work needs to see

    def __init__(self, folder, voxel, part=0, margin=MARGIN):
        self.folder, self.voxel, self.across, self.squares, self.part, self.parts, self.margin = folder, voxel, round(TILE / voxel), set(), part, 1, margin
        self.written, self.most = 0, WRITTEN

    def path(self, x, z, part=None):
        return os.path.join(self.folder, f"{x}_{z}_{self.part if part is None else part}")

    def cells(self, k):
        """The numbers along x and z of the cells with these keys, which hold a direction too"""
        at = k // 6
        return (at >> 38) - (1 << 18), (at & ((1 << 19) - 1)) - (1 << 18)

    def write(self, cell):
        """Writes out what a Cells holds, and empties it."""
        cell.fold()
        self.written += cell.done
        if self.written > self.most:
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
            with open(self.path(x0, z0), "ab") as f:
                f.write(rows.tobytes())
            # A point near a side may be drawn over it, into a square that nothing was seen in yet.
            def near(c, q):
                at = c - q * self.across                                        # the cell within the square
                return [int(q), *([int(q) - 1] if at.min() < 10 else []), *([int(q) + 1] if at.max() >= self.across - 10 else [])]
            self.squares |= {(i, j) for i in near(x[mine], x0) for j in near(z[mine], z0)}
        cell.done = cell.used = 0

    def read(self, x, z):
        """One row per cell of a square and its margin, over all stretches: keys, sums, counts"""
        reach, parts = self.margin / self.voxel, []
        around_ = lambda q: (q - 1, q, q + 1) if reach else (q,)
        for i, j, part in ((i, j, part) for part in range(self.parts) for i in around_(x) for j in around_(z)):
                if os.path.exists(self.path(i, j, part)):
                    rows = np.fromfile(self.path(i, j, part), self.ROW)
                    if (i, j) != (x, z):
                        a, b = self.cells(rows["k"])
                        rows = rows[(a >= x * self.across - reach) & (a < (x + 1) * self.across + reach) & (b >= z * self.across - reach) & (b < (z + 1) * self.across + reach)]
                    parts.append(rows)
        rows = np.concatenate(parts) if parts else np.empty(0, self.ROW)
        return (Cells.sums(rows["k"], rows["v"].astype(float), rows["n"]) if len(rows) else (None, None, None))


def compiled(maps, voxel, streamed):
    """put_together by the module house_capture"""
    f = house_capture.Fusion(len(maps), maps[0].t, maps[-1].t, voxel=voxel, streamed=streamed)
    try:
        for m in maps:
            shown = m.picture()
            f.add(m.t, m.mm, m.cam.K, m.T, m.strong, shown and (shown[0], shown[1].K, shown[1].T))
        c = f.finish()
    except ValueError as e:
        raise Broken(f"the depth cannot be put together: {e}")
    checked.place(c["p"])
    return c


def processes(most):
    """How many may work side by side: by the processors and by the memory, which may be those of a container. One where processes cannot be forked safely."""
    if not sys.platform.startswith("linux"):
        return 1
    room = (min(needs.memory(), needs.BUDGET) - PARENT) // EACH
    asked = os.environ.get("HOUSE_CAPTURE_PROCESSES", "")
    return max(1, min(most, needs.cores(), int(room), int(asked) if asked.isdigit() else most))


JOB = None                                                                          # what the processes that are forked work on


def each(work, items, n):
    """work(item) for each, in n processes that see all that this one has, or here; in the order of the items.
    What one of them refuses is refused here. A multiprocessing.Pool would wait for ever, for that as for a process that is killed."""
    if n < 2 or len(items) < 2:
        yield from map(work, items)
        return
    with concurrent.futures.ProcessPoolExecutor(n, multiprocessing.get_context("fork")) as pool:
        try:
            yield from pool.map(work, items)
        except concurrent.futures.process.BrokenProcessPool:
            raise SystemExit("one of the processes was killed, maybe as the memory ran out: HOUSE_CAPTURE_PROCESSES=1 needs the least")


def stretch(part):
    """The maps of one stretch of the walk: their cells written out, and the sharpest picture of each half second in it"""
    kept_, maps, voxel, streamed, ends, every = JOB
    mine = Stretches(kept_.folder, voxel, part)
    mine.most = WRITTEN // kept_.parts                                  # the stretches are of one size
    cell, best = Cells(voxel), {}
    for i in range(ends[part], ends[part + 1]):
        m = maps[i]
        p, n, w = m.points()
        R = m.T[:3, :3]
        q = p @ R.T + m.T[:3, 3]
        shown = m.picture()
        cell.add(q, n @ R.T, w, *paint(m, q, shown))
        if cell.used > 1.5 * HELD:
            cell.fold()
            if cell.done > HELD:
                mine.write(cell)
        if shown is not None:
            k, sharp = int(m.t / every) if streamed else m.t, sharpness(shown[0])
            if k not in best or sharp > best[k][0]:
                best[k] = sharp, i, (shown[0].copy(), shown[1])
    mine.write(cell)
    return mine.squares, best


def one_square(at):
    kept_, maps, voxel, streamed, views = JOB
    said = dict(cells=0, drawn=0, seen_through=0, alone=0, seen_once=0)
    return square(kept_, *at, maps, voxel, streamed, views, said), said


def put_together(maps, voxel, streamed, where=None, say=lambda *_: None):
    """The heavy part, by itself: maps in the order of time, to p, n, c and maps (how many saw each point), and how many points were left out.
    The cells are written out in stretches, to a folder in `where`, and then worked on square by square, so that the memory does not grow
    with the walk. Stretches and squares are worked on side by side where there are processors and memory for that."""
    global JOB
    with tempfile.TemporaryDirectory(prefix="stretches-", dir=where) as folder:
        kept_ = Stretches(folder, voxel)
        every = max(0.5, (maps[-1].t - maps[0].t) / 600)                # the sharpest picture of each half second, for the colours
        n = processes(8)
        kept_.parts = max(1, min(4 * n, len(maps) // 50)) if n > 1 else 1
        ends = [len(maps) * i // kept_.parts for i in range(kept_.parts + 1)]
        JOB, best, squares = (kept_, maps, voxel, streamed, ends, every), {}, set()
        for i, (seen, sharpest) in enumerate(each(stretch, range(kept_.parts), n), 1):
            squares |= seen
            for k, v in sharpest.items():
                if k not in best or v[0] > best[k][0]:
                    best[k] = v
            if kept_.parts > 1:
                say(f".. depth maps: {ends[i]} of {len(maps)}")
        views = [(sharp, maps[i], picture) for sharp, i, picture in (best[k] for k in sorted(best))]
        JOB = kept_, maps, voxel, streamed, views
        said, parts, squares = dict(cells=0, drawn=0, seen_through=0, alone=0, seen_once=0), [], sorted(squares)
        for i, (part, its) in enumerate(each(one_square, squares, n), 1):
            for k in said:
                said[k] += its[k]
            if said["cells"] > SURFACE:
                raise Broken("the capture has more surface than a house")
            if part is not None:
                parts.append(part)
            if i % max(1, len(squares) // 5) == 0:
                say(f".. squares of the place: {i} of {len(squares)}")
        JOB = None
    if not parts:
        return {**said, "p": np.zeros((0, 3)), "n": np.zeros((0, 3)), "c": np.zeros((0, 3), "u1"), "maps": np.zeros(0, int)}
    order = np.argsort(np.concatenate([a[0] for a in parts]), kind="stable")          # by cell, whatever square it was in
    p, n, c, count = (np.concatenate([a[i] for a in parts])[order] for i in (1, 2, 3, 4))
    checked.place(p)                                                    # all of it together: each square alone is small
    return {**said, "p": p, "n": n, "c": c, "maps": count}


def square(kept_, x, z, maps, voxel, streamed, views, said):
    """The points of one square: (keys, p, n, c, maps), or None. Adds to `said`."""
    k, v, count = kept_.read(x, z)
    if k is None:
        return None

    def own(p, more=0.):
        return (np.abs(p[:, 0] - (x + .5) * TILE) <= TILE / 2 + more) & (np.abs(p[:, 2] - (z + .5) * TILE) <= TILE / 2 + more) if more else \
            (np.floor(p[:, 0] / TILE) == x) & (np.floor(p[:, 2] / TILE) == z)
    a, b = kept_.cells(k)
    said["cells"] += int(((a // kept_.across == x) & (b // kept_.across == z)).sum())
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


@contextlib.contextmanager
def turn(say):
    """Waits while as many walks are being put together as this computer has memory for: a long one takes some gigabytes."""
    free, folder = max(1, int(needs.memory() // 3e9)), tempfile.gettempdir()
    locks = []
    try:
        for i in range(free):
            locks.append(os.open(os.path.join(folder, f"house-capture-{os.getuid()}-{i}.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
            with contextlib.suppress(BlockingIOError):
                fcntl.flock(locks[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
        else:
            say(f"waiting: {free} at a time are put together on this computer, for its memory")
            fcntl.flock(locks[os.getpid() % free], fcntl.LOCK_EX)
    except OSError:
        pass                                                                # no locks here: then nobody waits
    try:
        yield
    finally:
        for f in locks:
            os.close(f)


def kept(s, world=None, stills=False, rate=None, say=print, colours=False):
    """What fuse gives, without its cameras. It is made once and kept beside the capture, for every command and every process that asks for the same one.
    Its colours, c, are half of the work, and next to nobody looks at them: they are there only when somebody has asked for them."""
    world = world or s.main_world()
    folder = os.path.splitext(s.path)[0] + ".cache"
    mine = hashlib.sha256(open(__file__, "rb").read())                 # another way to fuse makes another cloud
    mine.update(repr((s.contents(), world, stills, rate, house_capture and house_capture.__version__)).encode())
    if s.drift is not None:
        mine.update(repr((s.drift.turn, s.drift.move.tolist(), s.drift.drift.tolist())).encode())
    path = os.path.join(folder, f"cloud-{mine.hexdigest()[:16]}.npz")

    def read():
        try:
            with np.load(path, allow_pickle=False) as z:
                c = {k: z[k] for k in ("p", "n", "maps", *["c"] * ("c" in z or colours))}       # one without the colours that are asked for is made again
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            return None
        checked.place(c["p"])
        say(f"{len(c['p'])} points, from {path}")
        return c
    try:
        os.makedirs(folder, exist_ok=True)
        if os.path.islink(folder):
            raise OSError(0, "it is a link to somewhere else")
        lock = os.fdopen(os.open(path + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600), "r+")
    except OSError as e:
        say(f"the cloud is not kept: {e.strerror}: {folder}")
        with turn(say):
            return fuse(s, world, stills=stills, rate=rate, say=say, colours=colours)
    with lock:                                                              # closing it, also by a crash, lets the next one in
        if (c := read()) is None:
            with contextlib.suppress(OSError):                             # a disk on the network may have no locks
                fcntl.flock(lock, fcntl.LOCK_EX)                           # somebody else may be making it now
            if (c := read()) is None:
                with turn(say):
                    c = fuse(s, world, stills=stills, rate=rate, say=say, where=folder, colours=colours)
                c = {"p": c["p"].astype("f4"), "n": c["n"].astype("f4"), "maps": c["maps"].astype("<u2"), **{k: c[k] for k in c if k == "c"}}
                new = None
                try:
                    f, new = tempfile.mkstemp(prefix="cloud-", dir=folder)
                    with os.fdopen(f, "wb") as f:
                        np.savez(f, **c)
                    os.replace(new, path)                                  # never half a file under its name
                except OSError as e:
                    say(f"the cloud is not kept: {e.strerror}: {path}")
                    if new:
                        pathlib.Path(new).unlink(missing_ok=True)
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
