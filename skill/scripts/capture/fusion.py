"""One clean point cloud out of every depth map of a session, and pictures out of its video. Used by roomcapture.py fuse and frames.

How a cloud is made:
  1. Each depth map gives points with a direction. Unsure, far, edge-on and edge pixels are left out.
  2. Points are averaged in small cells, a near and square view counting for more than a far and slanted one.
  3. What later or earlier maps look straight through was not really there, or moved: it goes. So does what stands alone.
"""
import os, re, subprocess, sys, zlib
import numpy as np
from PIL import Image

import checked
from checked import PIXELS, Broken
from roomcapture import Camera

FAR, NEAR = 5.0, 0.2                        # metres; the LiDAR is not made for more
GRAZING = 0.26                              # cosine: 75 degrees off square
VOXEL = 0.01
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
            at = [(x.t, x.fix) for x in st]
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
        return Camera(K, self.fix(r) @ np.array(r["T"], float), w, h)

    def depth(self, r):
        d = r.get("depth")
        if not d or "depth.bin" not in self.s.names:
            return None
        try:
            return unpack_depth(self.s.part("depth.bin", d["at"], d["bytes"]))
        except (ValueError, zlib.error):
            self.s.problems.append(f"the depth at t={r['t']:.2f} is cut off or broken")
            return None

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
            for k in range(i, j):
                raw = p.stdout.read(w * h * 3)
                if len(raw) < w * h * 3:
                    break
                near = want.get(int(times[k])) or next((want[q] for q in (int(times[k]) - 1, int(times[k]) + 1) if q in want), None)
                if near is not None:
                    yield near, np.frombuffer(raw, "u1").reshape(h, w, 3)
            p.stdout.close(); p.wait()


def video_times(path):
    """When each picture of a video is, in microseconds from its start. Also works for one that was cut off by a kill."""
    out = subprocess.run(["ffprobe", "-v", "error", *MOV, "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", "-i", path], capture_output=True, text=True).stdout
    return np.array(sorted(round(float(x.strip(",")) * 1e6) for x in out.split() if re.fullmatch(r"\d{1,9}(\.\d{1,9})?", x.strip(","))), dtype=np.int64)


def sharpness(rgb):
    """Share of fine detail in a picture, for choosing between neighbours that show the same."""
    g = np.asarray(Image.fromarray(rgb).convert("L").resize((640, 480)), float)
    return float(np.var(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]))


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
        up = cam.T[1, :3]
        turn = (0 if up[1] >= 0 else 180) if abs(up[1]) >= abs(up[0]) else 90 if up[0] < 0 else 270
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


def stream_maps(s, world, most=4000, rate=None):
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
    rows = rows[:: -(-len(rows) // most) or 1]
    pictures, ahead = st.pictures(rows, 480), [None]                                    # 480x360 is finer than the depth

    def picture(r):
        """The maps are asked for theirs in order, so the video is read once, from start to end."""
        while ahead[0] is None or ahead[0][0]["t"] < r["t"]:
            ahead[0] = next(pictures, None)
            if ahead[0] is None:
                return None
        q, rgb = ahead[0]
        return (rgb, st.camera(q, rgb.shape[1], rgb.shape[0])) if q is r else None
    for r in rows:
        d = st.depth(r)
        if d:
            yield Map(r["t"], st.camera(r, d[0].shape[1], d[0].shape[0]), *d, lambda r=r: picture(r), 1.0 if r.get("turn", 0) < 0.7 else 0.4)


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

    def __init__(self, size):
        self.size, self.k, self.v, self.n = size, np.zeros(0, np.int64), np.zeros((0, self.W)), np.zeros(0, np.int32)
        self.todo, self.waiting = [], 0

    def add(self, p, n, w, c=None, cw=None):
        v = np.zeros((len(p), self.W))
        v[:, 0], v[:, 1:4], v[:, 4:7] = w, p * w[:, None], n * w[:, None]
        if c is not None:
            v[:, 7:10], v[:, 10] = c * cw[:, None], cw
        k, v, _ = self.sums(keys(p, self.size, n), v, np.ones(len(p), np.int32))
        self.todo.append((k, v, np.ones(len(k), np.int32)))             # counts maps, not pixels
        self.waiting += len(k)
        if self.waiting > 3_000_000:
            self.fold()

    def fold(self):
        if self.todo:
            a = [(self.k, self.v, self.n)] + self.todo
            self.k, self.v, self.n = self.sums(*(np.concatenate([x[i] for x in a]) for i in range(3)))
            self.todo, self.waiting = [], 0
            if len(self.k) > 60_000_000:
                raise Broken("the capture has more surface than a house")
        return self

    @staticmethod
    def sums(k, v, n):
        o = np.argsort(k, kind="stable")
        k = k[o]
        at = np.flatnonzero(np.r_[True, k[1:] != k[:-1]]) if len(k) else np.zeros(0, int)
        return k[at], np.add.reduceat(v[o], at, axis=0) if len(at) else v[:0], np.add.reduceat(n[o], at) if len(at) else n[:0]

    def means(self):
        self.fold()
        w = self.v[:, :1]
        n = self.v[:, 4:7]
        return self.v[:, 1:4] / w, n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9), self.v[:, 0]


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

    def near(self, p, n):
        """Centre and direction of what all the cells around say; weight 0 where there is nothing."""
        total = np.zeros((len(p), 7))
        # Half a cell each way: eight cells that together reach at least half a cell in every direction.
        for a in (-0.5, 0.5):
            for b in (-0.5, 0.5):
                for c in (-0.5, 0.5):
                    k = keys(p + np.array([a, b, c]) * self.size, self.size, n)
                    i = np.minimum(np.searchsorted(self.k, k), len(self.k) - 1)
                    hit = self.k[i] == k
                    total[hit] += self.v[i[hit]]
        w = np.maximum(total[:, 0], 1e-12)
        m = total[:, 4:7]
        return total[:, 1:4] / w[:, None], m / np.maximum(np.linalg.norm(m, axis=1, keepdims=True), 1e-12), total[:, 0]


# ---- putting it together

def recolour(P, N, C, views):
    """The mean of hundreds of pictures, each off by a few millimetres, is a blur. So every point takes its colour from the one that shows it best."""
    top = np.zeros(len(P))
    for sharp, m, picture in views:
        eye = m.T[:3, 3] - P
        far = np.linalg.norm(eye, axis=1)
        cos = np.einsum("ij,ij->i", eye, N) / far
        i = np.flatnonzero((far < FAR) & (cos > 0.2))
        h, w = m.mm.shape
        q = (P[i] - m.T[:3, 3]) @ m.T[:3, :3]
        x, y = m.cam.K[0, 0] * q[:, 0] / -q[:, 2] + m.cam.K[0, 2], -m.cam.K[1, 1] * q[:, 1] / -q[:, 2] + m.cam.K[1, 2]
        ok = (q[:, 2] < -NEAR) & (x >= 0) & (y >= 0) & (x < w - 1) & (y < h - 1)
        i, x, y, z = i[ok], np.rint(x[ok]).astype(int), np.rint(y[ok]).astype(int), -q[ok, 2]
        seen = abs(m.mm[y, x] / 1000.0 - z) < 0.03 + 0.02 * z                           # not hidden behind something
        i = i[seen]
        c, v = paint(m, P[i], picture)
        v = v * cos[i] * np.sqrt(sharp)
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
    yes, no = np.zeros(len(p), np.int32), np.zeros(len(p), np.int32)
    for m in maps[:: max(1, len(maps) // most)]:
        cam = Camera(m.cam.K, m.T, m.cam.w, m.cam.h)
        c = (p - cam.origin) @ cam.T[:3, :3]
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
            yes[i[abs(around[0] - z[i]) < band]] += 1
            no[i[(around > z[i] + 1.6 * band).all(0)]] += 1
    return yes, no


def fuse(s, world=None, voxel=VOXEL, stills=False, rate=None, say=print):
    """The cloud as a dict of arrays: p, n, c (RGB), maps (how many saw it)."""
    world = world or s.main_world()
    streamed = not stills and "depth.bin" in s.names
    maps = list(stream_maps(s, world, rate=rate) if streamed else still_maps(s, world))
    if not maps and streamed:
        streamed, maps = False, list(still_maps(s, world))
    if not maps:
        raise SystemExit("no depth to put together in that world")
    say(f"{len(maps)} depth maps from {'the recording' if streamed else 'the photos'}")
    cell = Cells(voxel)
    best, every = {}, max(0.5, (maps[-1].t - maps[0].t) / 600)     # the sharpest picture of each half second, for the colours
    for m in maps:
        p, n, w = m.points()
        R = m.T[:3, :3]
        q = p @ R.T + m.T[:3, 3]
        shown = m.picture()
        cell.add(q, n @ R.T, w, *paint(m, q, shown))
        if shown is not None:
            k, sharp = int(m.t / every) if streamed else m.t, sharpness(shown[0])
            if k not in best or sharp > best[k][0]:
                best[k] = sharp, m, (shown[0].copy(), shown[1])
    P, N, W = cell.means()
    checked.place(P)
    count, C = cell.n, cell.v[:, 7:10] / np.maximum(cell.v[:, 10:], 1e-12)
    raw = len(P)

    # The sensor's noise and what is left of the drift: draw each point along its direction onto the surface around it.
    around = Surface(P, N, W, 0.04)
    for _ in range(2):
        c, cn, cw = around.near(P, N)
        ok = (np.einsum("ij,ij->i", cn, N) > 0.85) & (cw > W)
        step = np.einsum("ij,ij->i", c - P, cn)
        P = P + (np.where(ok, np.clip(step, -0.03, 0.03), 0))[:, None] * cn
    N = np.where(ok[:, None], cn, N)
    # Then once more one point per cell: layers that now lie on each other become one.
    k, v, count = Cells.sums(keys(P, voxel, N), np.concatenate([W[:, None], P * W[:, None], N * W[:, None], C * W[:, None]], 1), count)
    P, C = v[:, 1:4] / v[:, :1], v[:, 7:10] / v[:, :1]
    N = v[:, 4:7] / np.maximum(np.linalg.norm(v[:, 4:7], axis=1, keepdims=True), 1e-9)

    # Cleaning is judged on 3 cm pieces: a single pixel is too noisy a witness.
    key = keys(P, 0.03, N)
    u, first, back = np.unique(key, return_index=True, return_inverse=True)
    mean = np.stack([np.bincount(back, P[:, i]) for i in range(3)], 1) / np.bincount(back)[:, None]
    yes, no = seen_through(mean, maps)
    gone = no > np.maximum(1, 0.5 * yes)
    alone = crowd(mean, np.bincount(back)) < 12
    few = np.zeros(len(u), bool) if not streamed else np.bincount(back, count) / np.bincount(back) < 1.5
    keep = ~(gone | alone | few)[back]
    say(f"{raw} cells, {len(P)} after drawing together; dropped {gone[back].sum()} seen through or moving, {(alone & ~gone)[back].sum()} alone, {(few & ~alone & ~gone)[back].sum()} seen once")
    say(f"{keep.sum()} points")
    P, N, C = P[keep], N[keep], C[keep]
    recolour(P, N, C, best.values())
    return {"p": P, "n": N, "c": np.clip(np.rint(C), 0, 255).astype("u1"), "maps": np.minimum(count[keep], 65535), "cameras": maps}


def crowd(p, count, size=0.05):
    """Points in the cells around each: a surface has many, a stray has not."""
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
    with open(path, "wb") as f:
        f.write((f"ply\nformat binary_little_endian 1.0\ncomment metres, +y up\nelement vertex {len(cloud['p'])}\n" + "".join(f"property float {a}\n" for a in ("x", "y", "z", "nx", "ny", "nz"))
                 + "property uchar red\nproperty uchar green\nproperty uchar blue\nproperty ushort maps\nend_header\n").encode())
        a = np.zeros(len(cloud["p"]), [("p", "<f4", 3), ("n", "<f4", 3), ("c", "u1", 3), ("m", "<u2")])
        a["p"], a["n"], a["c"], a["m"] = cloud["p"], cloud["n"], cloud["c"], cloud["maps"]
        f.write(a.tobytes())
