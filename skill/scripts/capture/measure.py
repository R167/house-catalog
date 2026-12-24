"""Commands of roomcapture.py that measure in the house's feet, across several photos and in pictures of the video: point, box, quad, crop, sees."""
import bisect
import json
import os
import re

import numpy as np
from PIL import Image, ImageDraw

import depthview
import fusion
import roomcapture as rc
from place import FT

STEP = 0.2                                                               # seconds between the pictures of the video that sees asks


class Shot(rc.Still):
    """A picture of the video, to measure in as in a photo. Its pixels are those of the upright picture that `frames` writes."""

    def __init__(self, s, name, t, world, cam, rot, depth=None, dcam=None):
        self.s, self.id, self.t, self.world, self.cam, self.rot, self.trusted = s, name, t, world, cam, rot, True
        self.vw, self.vh = (cam.h, cam.w) if rot in (90, 270) else (cam.w, cam.h)
        self.scale, self.fix, self._grid, self._depth = 1.0, np.eye(4), None, depth
        self.row = {"depth": {"shape": list(depth[0].shape), "K": dcam.K, "T": dcam.T}} if depth else {}

    def depth(self):
        return self._depth


def written(s, path):
    """A picture that `frames` wrote"""
    beside = os.path.join(os.path.dirname(path) or ".", "frames.json")
    try:
        with open(beside, encoding="utf-8") as f:
            m = next((m for m in json.load(f) if os.path.basename(m["file"]) == os.path.basename(path)), None)
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit(f"{path}: a picture of the video needs the frames.json that `frames` wrote beside it")
    if m is None:
        raise SystemExit(f"{path} is not in {beside}")
    if "photo" in m:                                                     # where there was no video, `frames` wrote a photo, in its full size
        p = s.still(m["photo"])
        got, d = p.depth(), p.row.get("depth")
        return Shot(s, os.path.basename(path), p.t, p.world, p.cam, m["turned_cw_deg"], got, rc.Camera(d["K"], p.fix @ np.array(d["T"], float), *got[0].shape[::-1]) if got else None)
    stream = fusion.Stream(s)
    rows = [r for r in stream.rows if r["world"] == m["world"] and abs(r["t"] - m["t"]) < .1]
    if not rows:
        raise SystemExit(f"{path} is of another capture: this one has no picture of world {m['world']} at {m['t']:.2f} s")
    r = min((r for r in rows if r.get("depth")), key=lambda r: abs(r["t"] - m["t"]), default=None)
    got = stream.depth(r) if r else None
    T = np.array(m["T"], float)                                          # as `frames` wrote it, which knows of no drift
    if s.drift is not None and m["world"] == s.drift.world:
        T = s.drift.bent(T, m["t"]) @ T
    return Shot(s, os.path.basename(path), m["t"], m["world"], rc.Camera(m["K"], T, *m["size"]), m["turned_cw_deg"], got, stream.camera(r, *got[0].shape[::-1]) if got else None)


def filmed(s, world, second):
    """The picture of the video at a second of `world`, as a Shot, and the picture itself as it was stored"""
    stream = fusion.Stream(s)
    r = min((r for r in stream.rows if r["world"] == world and r.get("video") is not None), key=lambda r: abs(r["t"] - second), default=None)
    r, rgb = next(iter(stream.pictures([r])), (None, None)) if r else (None, None)
    if r is None:
        raise SystemExit(f"the video has no picture at second {second:g}")
    cam, got = stream.camera(r, rgb.shape[1], rgb.shape[0]), stream.depth(r) if r.get("depth") else None
    return Shot(s, f"video {r['t']:.2f} s", r["t"], world, cam, fusion.turned(cam), got, stream.camera(r, *got[0].shape[::-1]) if got else None), Image.fromarray(rgb)


def picture(s, id):
    """A photo by its number, or a picture out of the video by its file"""
    return written(s, id) if os.path.sep in id or re.fullmatch(r"t\d+\.\d+(-photo)?\.jpg", id) else s.still(id)


# ---- in feet
POINTS, WAYS = {"position", "center", "corners"}, {"normal"}
LENGTHS = {"distance", "width", "height", "depth", "above_floor", "distance_from_camera", "bottom_above_floor", "top_above_floor", "others", "rough", "spread"}


def in_house(r, place):
    """What a command found, in the feet of a place."""
    if place is None or "error" in r:
        return r

    def turn(k, v):
        if isinstance(v, dict):
            return {a: turn(a, b) for a, b in v.items()}
        if v is not None and k in POINTS:
            return place.points(v)
        if v is not None and k in WAYS:
            return place.ways(v)
        if k in LENGTHS and isinstance(v, (int, float, np.number)) and not isinstance(v, bool):
            return float(v) * FT
        return [turn(k, x) for x in v] if isinstance(v, list) else v
    return {"units": place.units(), **turn("", r)}


class Axes:
    """The frame that the numbers of a command are in: a place's feet, or the capture's metres."""

    def __init__(self, place):
        self.place, self.k, self.short = place, FT if place else 1., "ft" if place else "m"
        self.units = place.units() if place else "metres, y up, in the capture's axes"

    def points(self, p):
        return self.place.points(p) if self.place else np.asarray(p, float)

    def ways(self, n):
        return self.place.ways(n) if self.place else np.asarray(n, float)

    def back(self, q):
        return self.place.back(q) if self.place else np.asarray(q, float)

    def text(self, p):
        return " ".join(f"{v:8.{2 if self.place else 3}f}" for v in p)

    def small(self, d):
        """a small length, with its unit"""
        return f"{d * 12:.1f} in" if self.place else f"{d * 100:.1f} cm"


def fits(t, place):
    if place and place.world and t.world != place.world:
        raise SystemExit(f"photo {t.id} is in world {t.world}, and the place holds for {place.world}: the two are not joined")


def plane(word, t, xy, a):
    """The plane that --on names, in the units of the answer: a normal, how far along it, and what to call it"""
    if m := re.fullmatch(r"([xyz])=(-?\d+(?:\.\d*)?|-?\.\d+)", word):
        return np.eye(3)["xyz".index(m[1])], float(m[2]), word
    if word == "depth":
        low, high = np.min(xy, 0), np.max(xy, 0)
        more = np.maximum(0, .04 * max(t.vw, t.vh) * t.scale - (high - low) / 2)      # around one pixel, or a line of them
        (x0, y0), (x1, y1) = low - more, high + more
        found = t.flat([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        if not found:
            raise SystemExit("--on depth: no flat surface was seen around those pixels. Give the wall itself, such as --on 12.5,3,20.1,6.4")
        n, p = a.ways(found[0].n), a.points(found[0].points)
        turn = np.degrees(np.arctan2(-n[0], n[1] if a.place else n[2])) % 180
        print(f"that surface: {found[0].many} points of the {found[0].source}, {a.small(found[0].rough * a.k)} rough" + (f"; its wall runs {turn:.1f} degrees from x" if abs(n[2 if a.place else 1]) < .1 else "; it is not upright"))
        return n, float(np.median(p @ n)), "that surface"
    try:
        x0, y0, x1, y1 = (float(v) for v in word.split(","))
        n = np.array([y0 - y1, x1 - x0, 0.]) if a.place else np.array([y0 - y1, 0., x1 - x0])
        n /= np.linalg.norm(n) or float("nan")
        if not np.isfinite([*n, x0, y0]).all():
            raise ValueError
    except ValueError:
        raise SystemExit(f"--on {word!r} is no plane: give one such as z=4 or y=20, or X0,Y0,X1,Y1 for an upright wall through two points of the plan, or depth for the surface that the depth shows there")
    return n, float(n @ ((x0, y0, 0) if a.place else (x0, 0, y0))), "that wall"


def pictures(s, seen, place):
    """The photos of ID X Y, ID X Y, each opened once, all in one world"""
    shown = {}
    for id, x, y in seen:
        if id not in shown:
            shown[id] = picture(s, id)
            fits(shown[id], place)
        shown[id].inside(x, y)
    if len({t.world for t in shown.values()}) > 1:
        raise SystemExit("those photos are in different worlds of the walk, which are not joined: " + ", ".join(f"{t.id} in {t.world}" for t in shown.values()))
    return shown


def points(s, seen, place, on):
    """Where each pixel is, of one photo or of several: on a plane that is known, and by the depth"""
    shown, a = pictures(s, seen, place), Axes(place)
    wide = max(len(t.id) for t in shown.values()) + 2 if len(shown) > 1 else 0
    print(f"photo {', '.join(t.id for t in shown.values())}; {a.units}")
    planes = {id: plane(on, t, [q[1:] for q in seen if q[0] == id], a) for id, t in shown.items()} if on else {}
    called = next(iter(planes.values()))[2] if on else ""
    print(f"{'':{wide}}{'pixel':>15}   " + (f"{'where it meets ' + called:29}" if on else "") + f"{'by the depth':29}" + "from the one before")
    last = None
    for id, x, y in seen:
        t, (n, at, _) = shown[id], planes.get(id, (None, None, ""))
        said = t.point_at(x, y)
        seen = a.points(said["position"]) if said.get("position") is not None else None
        o, ray = a.points(t.cam.origin), a.ways(t.cam.ray(*t.to_stored(x, y)))
        words, here = "", seen
        if on:
            steep = ray @ n
            far = (at - o @ n) / steep if abs(steep) > 1e-6 else -1
            here = o + far * ray if far > 0 else None
            words = f"{a.text(here) if here is not None else 'it looks away from it':29}"
        words += f"{a.text(seen) if seen is not None else 'no depth there':29}"
        words += f"{np.linalg.norm(here - last):.{2 if place else 3}f} {a.short}" if here is not None and last is not None else ""
        if on and here is not None and seen is not None:
            off = np.linalg.norm(seen - o) - far
            if abs(off) > max(.04 * a.k, .02 * far):
                words += f"   THE DEPTH IS {a.small(abs(off))} {'NEARER' if off < 0 else 'FARTHER'}: is it on that plane?"
        if on and here is not None and abs(steep) < .2:
            words += f"   seen flat: one pixel is {a.small(far / t.cam.K[0, 0] / t.scale / abs(steep))} there"
        if said.get("source") == "mesh":
            words += "   (from the phone's mesh, less exact)"
        if said.get("spread", 0) > .04:
            words += f"   the depth around it SPREADS over {a.small(said['spread'] * a.k)}: an edge or a thin thing"
        print(f"{t.id if wide else '':{wide}}{x:7.1f} {y:7.1f}   {words.rstrip()}")
        last = here


def meet(rays):
    """The point that lies nearest to all rays"""
    A, b = np.zeros((3, 3)), np.zeros(3)
    for o, v in rays:
        m = np.eye(3) - np.outer(v, v)
        A, b = A + m, b + m @ o
    return np.linalg.lstsq(A, b, rcond=None)[0]


def join(s, seen, place):
    """One point that several photos show"""
    a, opened = Axes(place), pictures(s, seen, place)
    shown = [(t, x, y, a.points(t.cam.origin), a.ways(t.cam.ray(*t.to_stored(x, y)))) for id, x, y in seen for t in [opened[id]]]
    rays = [(o, v) for *_, o, v in shown]
    p = meet(rays)
    print(f"{a.units}\nthe point: {a.text(p).strip()}")
    for i, (t, x, y, o, v) in enumerate(shown):
        cx, cy, z = t.cam.project(a.back(p))
        px, py = t.to_view(cx, cy)
        words = f"{t.id}: misses it by {a.small(np.linalg.norm(np.cross(p - o, v)))}" + (f", {np.hypot(px - x, py - y):.0f} pixels" if np.isfinite(z) else "   IT LIES BEHIND THIS CAMERA")
        if len(rays) > 2:
            words += f"; without this photo the point is {a.small(np.linalg.norm(meet(rays[:i] + rays[i + 1:]) - p))} from here"
        print(words)
    wide = max(np.degrees(np.arccos(np.clip(u @ v, -1, 1))) for i, (_, u) in enumerate(rays) for _, v in rays[:i])
    if len(rays) == 2 and wide > .1:
        (o, u), (q, v) = rays
        print(f"the two sight lines pass each other at {a.small(abs((q - o) @ rc.unit(np.cross(u, v))))}")
    print(f"the photos look at it from {wide:.0f} degrees apart" + ("   TOO FEW: how far away it is, is unsure. Take photos from farther apart" if wide < 8 else ""))


# ---- parts of photos
def cut(t, box, grid, full, most=None):
    """A part of a photo out of the full one, by the pixels of the views image. A small one is made larger; the grid is labelled in the same pixels. A large one is made no longer than `most`, before the lines are drawn."""
    w, h = round(t.vw * t.scale), round(t.vh * t.scale)
    x0, x1, y0, y1 = max(min(box[0], box[2]), 0), min(max(box[0], box[2]), w), max(min(box[1], box[3]), 0), min(max(box[1], box[3]), h)
    if x1 - x0 < 2 or y1 - y0 < 2:
        raise SystemExit(f"{' '.join(f'{v:g}' for v in box)} is no box in photo {t.id}: upright it is {w} x {h} pixels")
    k = full.width / w
    im = full.crop((round(x0 * k), round(y0 * k), round(x1 * k), round(y1 * k)))
    if (more := 900 / max(im.size)) > 1:
        im = im.resize((max(1, round(im.width * more)), max(1, round(im.height * more))), Image.Resampling.LANCZOS)
    if most and max(im.size) > most:
        im.thumbnail((most, most), Image.Resampling.LANCZOS)
    if grid:
        d, text, long = ImageDraw.Draw(im), max(18, max(im.size) // 60), max(x1 - x0, y1 - y0)
        step = next((n for n in (1, 2, 5, 10, 20, 25, 50, 100, 200) if long / n <= 10), 250)
        for v in np.arange(np.ceil(x0 / step) * step, x1, step):
            at = (v - x0) * im.width / (x1 - x0)
            d.line([(at, 0), (at, im.height)], fill=(255, 235, 0))
            depthview.say_at(d, (at + 2, 2), f"{v:.0f}", text)
        for v in np.arange(np.ceil(y0 / step) * step, y1, step):
            at = (v - y0) * im.height / (y1 - y0)
            d.line([(0, at), (im.width, at)], fill=(255, 235, 0))
            depthview.say_at(d, (2, max(at + 2, 1.5 * text)), f"{v:.0f}", text)      # the corner is for the other direction
    return im


CROP, SHEET, BAR, GAP = 960, 2000, 26, 6                                  # pixels: a crop's longer side on a sheet, a sheet's, the words over a crop, between two


def sheets(out, ims):
    """Several crops, each at its own size under its name, so that it can be read: as many to a sheet as fit, then out-2.jpg and on."""
    cells = []
    for im, words in ims:
        cell = Image.new("RGB", (im.width, im.height + BAR), "white")
        cell.paste(im, (0, BAR))
        depthview.say_at(ImageDraw.Draw(cell), (2, 2), words, 18, halo=0)
        cells.append(cell)
    n = 0
    while cells:
        take = 1
        while take < len(cells) and depthview.flow_rows(cells[:take + 1], SHEET, GAP)[2] <= SHEET:
            take += 1
        rows, high, all_ = depthview.flow_rows(cells[:take], SHEET, GAP)
        wide = max(sum(c.width for c in r) + GAP * (len(r) - 1) for r in rows)
        n += 1
        path = out if n == 1 else f"{out[:-4]}-{n}.jpg"
        depthview.flow(cells[:take], wide, GAP).save(path, quality=90)
        print(f"{path}: {wide} x {all_} pixels, {take} crop{'s' * (take > 1)}")
        cells = cells[take:]


def crop(s, out, words, grid):
    if len(words) % 5:
        raise SystemExit("crop takes ID X0 Y0 X1 Y1, once for each crop")
    ims, full = [], {}
    for i in range(0, len(words), 5):
        id, *box = words[i:i + 5]
        try:
            box = [float(v) for v in box]
        except ValueError:
            raise SystemExit(f"{' '.join(words[i:i + 5])}: a crop is ID X0 Y0 X1 Y1, pixels of the upright photo, as views writes it")
        t = picture(s, id)
        if id not in full:
            full[id] = Image.open(id).convert("RGB") if isinstance(t, Shot) else t.upright(t.photo())
        ims.append((cut(t, box, grid, full[id], CROP if len(words) > 5 else None), f"{t.id}  {' '.join(f'{v:g}' for v in box)}"))
    if len(ims) > 1:
        return sheets(out, ims)
    ims[0][0].save(out, quality=92)
    print(f"{out}: {ims[0][0].width} x {ims[0][0].height} pixels of photo {ims[0][1]}")


# ---- who shows a point
def shows(cam, p, z=None, dcam=None):
    """How a camera shows a point: pixel, how far, and by how much something is before it by its depth: 0 nothing, None not known. None where it does not show it."""
    x, y, far = (float(v) for v in cam.project(p))
    edge = .03 * min(cam.w, cam.h)
    if not .15 < far < 8 or not (edge <= x <= cam.w - 1 - edge and edge <= y <= cam.h - 1 - edge):      # nan too
        return None
    before = None
    if z is not None:
        a, b, _ = dcam.project(p)
        a, b = max(int(round(float(a))), 0), max(int(round(float(b))), 0)
        near = z[max(0, b - 1):b + 2, max(0, a - 1):a + 2]
        if np.isfinite(near).sum() >= 3:
            before = float(far - np.nanmedian(near))
            before = 0. if before < .05 + .03 * far else before
    return x, y, far, before


def good(cam, v):
    """Near, in the middle, and nothing before it."""
    return (.15 if v[3] else .6 if v[3] is None else 1) / v[2] / (1 + np.hypot((v[0] - cam.w / 2) / cam.w, (v[1] - cam.h / 2) / cam.h))


def film_of(s, q, world, most):
    """Pictures of the video that show the point: one for each two seconds, as its neighbours show the same, and the sharpest of the best three there"""
    stream, found, due = fusion.Stream(s), {}, -9.
    maps = [r for r in stream.rows if r.get("depth") and r["world"] == world]
    at = [r["t"] for r in maps]
    for r in stream.rows:
        if r.get("video") is None or r["world"] != world or r["t"] < due:
            continue
        due, cam = r["t"] + STEP, stream.camera(r)
        if shows(cam, q) is None:
            continue
        i = bisect.bisect(at, r["t"])
        i = min((j for j in (i - 1, i) if 0 <= j < len(at)), key=lambda j: abs(at[j] - r["t"]), default=None)
        got = stream.depth(maps[i]) if i is not None and abs(at[i] - r["t"]) < .15 else None
        v = shows(cam, q, np.where(got[1] >= 1, got[0], np.nan), stream.camera(maps[i], *got[0].shape[::-1])) if got else shows(cam, q)
        found.setdefault(int(r["t"] // 2), []).append((good(cam, v), r, v, cam))
    for k in found:
        found[k].sort(key=lambda f: -f[0])
    asked = {id(f[1]): (k, f) for k in sorted(found, key=lambda k: -found[k][0][0])[:most] for f in found[k][:3]}
    best = {}
    for r, rgb, sharp in stream.pictures(sorted((f[1] for _, f in asked.values()), key=lambda r: r["t"]), rated=True):
        k, f = asked[id(r)]
        score = f[0] * sharp ** .25
        if k not in best or score > best[k][0]:
            best[k] = score, f, rgb
    return [(g, Shot(s, f"video {r['t']:.2f} s", r["t"], world, cam, fusion.turned(cam)), v, rgb) for _, (g, r, v, cam), rgb in best.values()]


def ringed(t, im, vx, vy, far):
    """1.6 m of an upright photo around a pixel of its view, with a ring there. far: metres"""
    r, cx, cy = min(.8 * t.cam.K[0, 0] / far, max(im.size)), (vx + .5) / t.scale, (vy + .5) / t.scale      # 1.6 m across
    box = [int(v) for v in (max(0, cx - r), max(0, cy - r), min(im.width, cx + r), min(im.height, cy + r))]
    im = im.crop(box)
    zoom = 640 / max(im.size)
    im = im.resize((max(1, round(im.width * zoom)), max(1, round(im.height * zoom))), Image.Resampling.LANCZOS)
    d, mx, my = ImageDraw.Draw(im), (cx - box[0]) * zoom, (cy - box[1]) * zoom
    for wide, colour in ((5, "black"), (2, (255, 235, 0))):
        d.ellipse([mx - 22, my - 22, mx + 22, my + 22], outline=colour, width=wide)
    return im


def sees(s, out, p, place, most=12):
    """The photos and pictures of the video that show a point, best first, each marked"""
    a = Axes(place)
    q, world, found = a.back(p), (place.world if place else None) or s.main_world(), []
    for t in s.stills.values():
        if t.world != world:
            continue
        got = t.depth()
        if got:
            d = t.row["depth"]
            v = shows(t.cam, q, np.where(got[1] >= 1, got[0], np.nan), rc.Camera(d["K"], t.fix @ np.array(d["T"], float), *got[0].shape[::-1]))
        else:
            v = shows(t.cam, q)
        if v:
            found.append((1.3 * good(t.cam, v), t, v, None))             # a photo is sharper than a picture of the video
    if any(n.startswith("video/") for n in s.names):
        found += film_of(s, q, world, most)
    print(f"the point {' '.join(f'{v:g}' for v in p)}; {a.units}")
    if not found:
        print("no photo and no picture of the video shows it")
        return
    found = sorted(found, key=lambda f: -f[0])[:most]
    os.makedirs(out, exist_ok=True)
    cells = []
    print(f"{'':16}{'pixel':>12}{'far':>10}")
    for i, (_, t, (x, y, far, before), rgb) in enumerate(found, 1):
        vx, vy = (float(v) for v in t.to_view(x, y))
        free = "nothing before it" if before == 0 else "no depth there: look" if before is None else f"SOMETHING IS {before * a.k:.1f} {a.short} BEFORE IT"
        print(f"{t.id:16}{vx:6.0f}{vy:6.0f}{far * a.k:7.1f} {a.short}   {free}" + (f"   `frames S OUT {t.t:.2f}` writes it" if rgb is not None else ""))
        im = t.upright(t.photo() if rgb is None else Image.fromarray(rgb))
        im = ringed(t, im, vx, vy, far)
        cells.append((im, f"{i}. {t.id}, {far * a.k:.1f} {a.short}" + ("" if before == 0 else ", depth?" if before is None else ", hidden?")))
    rc.write_sheets(os.path.join(out, "sheet.jpg"), cells)
