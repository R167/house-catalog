"""The model of the house seen from the camera of a photo: its edges over the photo, and what of it is behind a pixel. Commands over and point --model of roomcapture.py."""
import ctypes
import functools
import os
import sys

import numpy as np
from PIL import Image

import measure
import roomcapture as rc
from place import FT

sys.path.insert(1, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "model"))
import glb

NEAR = .2                                                                # feet: nothing nearer to the camera is drawn
SIDE = 1000                                                              # pixels along the longer side of a picture
FAR_OFF, MUCH = .25, .02                                                 # what is told: depth so many feet off the model, over so much of a photo


def parts(files):
    out = []
    for f in files:
        try:
            out += [p for p in glb.read(f) if len(p["tris"])]
        except FileNotFoundError:
            raise SystemExit(f"there is no file {f}")
        except (ValueError, KeyError, IndexError, TypeError, __import__("struct").error) as e:
            raise SystemExit(f"{f} is no model that can be read ({type(e).__name__} {e}): give the .glb that model/build.py writes")
    if not out:
        raise SystemExit(f"nothing is in {' '.join(files)}")
    return out


def left_out(files, model):
    """The models that lie beside the ones given and hold mostly other parts: the other layers of the house, as far as one can tell. A copy or another version of the same is none."""
    have = {p["name"] for p in model}
    given = {os.path.realpath(f) for f in files}
    out = []
    for folder in sorted({os.path.dirname(os.path.abspath(f)) for f in files}):
        for n in sorted(os.listdir(folder)):
            f = os.path.join(folder, n)
            if n.endswith((".glb", ".gltf")) and os.path.realpath(f) not in given:
                try:
                    its = {p["name"] for p in glb.read(f) if len(p["tris"])}
                except (OSError, ValueError, KeyError, IndexError, TypeError, __import__("struct").error):
                    continue
                if its and len(its & have) < len(its) / 2:
                    out.append(f)
    return out


def say_left_out(files, model):
    if other := left_out(files, model):
        print(f"ONLY {', '.join(os.path.basename(f) for f in files)} GIVEN. Beside it lies {', '.join(other)}. If that is a layer of the same house, give it too: "
              "what only it holds, such as railings or furniture, seems to be missing without it.")


@functools.lru_cache(1)
def opened(files):
    """A model and its sides, read once for all questions about it"""
    model = parts(files)
    say_left_out(files, model)
    return model, sides(model)


def named(part):
    """its name, and the level or group that it is in"""
    return part["name"] + "".join(f" in {c}" for c in part["chain"][1:-1][:1])


def sides(model):
    """All triangles of the model for behind: a corner, two sides, and the part that each is of"""
    tris = np.concatenate([p["tris"] for p in model])
    return tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0], np.repeat(np.arange(len(model)), [len(p["tris"]) for p in model])


def behind(model, tris, place, t, x, y, most=3):
    """What of the model the sight line of a pixel meets, the nearest first: (feet from the camera, part, point)"""
    o, d = place.points(t.cam.origin), place.ways(t.cam.ray(*t.to_stored(x, y)))
    a, u, v, of = tris
    h = np.cross(d, v)
    with np.errstate(divide="ignore", invalid="ignore"):
        k = 1 / np.einsum("ij,ij->i", u, h)
        s = o - a
        q = np.cross(s, u)
        b, c, far = k * np.einsum("ij,ij->i", s, h), k * (q @ d), k * np.einsum("ij,ij->i", v, q)
        hit = np.flatnonzero((b >= 0) & (c >= 0) & (b + c <= 1) & (far > NEAR))
    out = {}
    for i in hit[np.argsort(far[hit])]:
        out.setdefault(int(of[i]), (float(far[i]), model[of[i]], o + far[i] * d))
    return sorted(out.values(), key=lambda r: r[0])[:most]


def say_behind(s, seen, place, files):
    """Each pixel, of one photo or of several: the parts of the model behind it, and by how much the depth differs from the first"""
    shown, (model, tris) = measure.pictures(s, seen, place), opened(tuple(files))
    for id, x, y in seen:
        t = shown[id]
        seen, met = t.point_at(x, y).get("position"), behind(model, tris, place, t, x, y)
        print(f"pixel {x:g} {y:g} of photo {t.id}: " + ("the model has nothing there" if not met else ", then ".join(f"{named(p)}, {far:.1f} ft away at {' '.join(f'{v:.2f}' for v in at)}" for far, p, at in met)))
        if seen is None:
            print("  no depth there")
        elif met:
            off = np.linalg.norm(place.points(seen) - place.points(t.cam.origin)) - met[0][0]
            near = min(met, key=lambda m: abs(m[0] - met[0][0] - off))
            print("  the depth agrees" if abs(off) < max(.12, .03 * met[0][0]) else f"  the depth agrees with {near[1]['name']}" if near is not met[0] and abs(near[0] - met[0][0] - off) < max(.12, .03 * near[0])
                  else f"  THE DEPTH IS {abs(off) * 12:.0f} in {'NEARER' if off < 0 else 'FARTHER'} than {met[0][1]['name']}")


def view(lib, model, place, cam):
    """The model as the camera sees it: which part each pixel shows (-1: none), how far away (feet, along the camera's axis), a picture, and its edges"""
    k = SIDE / max(cam.w, cam.h)
    W, H, f = round(cam.w * k), round(cam.h * k), cam.K[0, 0] * k
    tris = np.concatenate([p["tris"] for p in model])
    of = np.repeat(np.arange(len(model)), [len(p["tris"]) for p in model])
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    size = np.linalg.norm(normal, axis=1)
    ok = size > 1e-9
    tris, of, normal = tris[ok], of[ok], normal[ok] / size[ok, None]
    eye = place.points(cam.origin)
    front = np.einsum("ij,ij->i", tris[:, 0] - eye, normal) < 0
    q = (tris - eye) @ (place.R @ cam.T[:3, :3]) * [1, -1, -1]              # right, down, away
    q[..., 1] *= cam.K[1, 1] / cam.K[0, 0]
    q[..., 0] += q[..., 2] * ((cam.K[0, 2] + .5) * k - W / 2) / f            # the rasterizer has the middle of the lens in the middle of the picture
    q[..., 1] += q[..., 2] * ((cam.K[1, 2] + .5) * k - H / 2) / f
    z = q[..., 2]
    keep = z.min(1) > NEAR
    flat, which = [q[keep]], [np.flatnonzero(keep)]
    for i in np.flatnonzero((z.min(1) <= NEAR) & (z.max(1) > NEAR)):         # cut off what reaches behind the camera
        c = []
        for a, b in zip(q[i], np.roll(q[i], -1, 0)):
            if a[2] > NEAR:
                c.append(a)
            if (a[2] > NEAR) != (b[2] > NEAR):
                c.append(a + (b - a) * (NEAR - a[2]) / (b[2] - a[2]))
        flat += [np.array([[c[0], c[j], c[j + 1]]]) for j in range(1, len(c) - 1)]
        which += [np.array([i])] * (len(c) - 2)
    flat, which = np.concatenate(flat).astype(np.float64), np.concatenate(which)
    glass = np.array([p["alpha"] < 1 for p in model], "u1")
    near, tri, panes, tie = np.zeros(W * H, "f4"), np.full(W * H, -1, "i4"), np.zeros(W * H, "u1"), np.zeros(W * H, "u1")
    given = [np.ascontiguousarray(g) for g in (flat, front[which].astype("u1"), glass[of[which]], np.zeros(len(which), "i4"), normal[which])]
    ptr = lambda a: a.ctypes.data_as(ctypes.c_void_p)
    lib.raster(len(flat), *map(ptr, given), ctypes.c_double(f), W, H, ctypes.c_double(0), ptr(near), ptr(tri), ptr(panes), ptr(tie))
    hit = tri >= 0
    n, part, way, away = which[tri[hit]], np.full(W * H, -1), np.zeros((W * H, 3)), np.full(W * H, np.inf)
    part[hit], way[hit], away[hit] = of[n], normal[n], 1 / near[hit]
    light = .62 + .36 * np.clip((way[hit] * np.where(front[n], 1, -1)[:, None]) @ [.37, .47, .8], 0, 1)
    im = np.full((W * H, 3), (.72, .84, .95))
    im[hit] = np.array([p["rgb"] for p in model])[of[n]] * light[:, None]
    im[panes > 0] = im[panes > 0] * .7 + np.array([.5, .68, .85]) * .3
    part, way, line = part.reshape(H, W), way.reshape(H, W, 3), np.zeros((H, W), bool)
    for v in (part[..., None], way):
        line[:, :-1] |= abs(np.diff(v, axis=1)).sum(-1) > .3
        line[:-1] |= abs(np.diff(v, axis=0)).sum(-1) > .3
    pane = panes.reshape(H, W) > 0
    line[:, :-1] |= pane[:, 1:] != pane[:, :-1]
    line[:-1] |= pane[1:] != pane[:-1]
    return part, away.reshape(H, W), Image.fromarray((np.clip(im.reshape(H, W, 3), 0, 1) * 255).astype("u1")), line


def differs(model, t, part, away):
    """Parts that the depth of the photo has elsewhere: (share of the depth, feet that it is farther, part)"""
    p = t.grid()[0].reshape(-1, 3)
    p = p[np.isfinite(p[:, 0])]
    if not len(p):
        return None
    x, y, far = t.cam.project(p)
    k = part.shape[1] / t.cam.w
    i, j = ((v + .5) * k for v in (y, x))
    ok = np.isfinite(far) & (i >= 0) & (j >= 0) & (i < part.shape[0]) & (j < part.shape[1])
    i, j, off = i[ok].astype(int), j[ok].astype(int), far[ok] * FT
    of, off = part[i, j], off - away[i, j]
    out = []
    for q in np.unique(of[of >= 0]):
        mine = off[of == q]
        bad = mine[abs(mine) > FAR_OFF]
        if len(bad) > MUCH * len(p):
            for side in (bad[bad < 0], bad[bad > 0]):
                if len(side) > MUCH * len(p):
                    out.append((len(side) / len(p), float(np.median(side)), model[q]))
    return sorted(out, key=lambda r: -r[0])


def over(s, out, words, place):
    """A sheet: each photo with the model's edges over it, and beside it the model from the same place"""
    files, ids = [w for w in words if w.endswith((".glb", ".gltf"))], [w for w in words if not w.endswith((".glb", ".gltf"))]
    if not files or not ids:
        raise SystemExit("over takes the model (.glb), more than one if it has layers, and the photos: over S OUT.jpg house.glb 0012 0014 --place walk.npz")
    if place is None or not {"x", "y"} <= set(place.held):
        raise SystemExit("over needs the walk's place in the house: --place FILE")
    import look
    try:
        lib = look.rasterizer()
    except (OSError, __import__("subprocess").CalledProcessError):
        raise SystemExit("over needs a C compiler, cc")
    (model, _), cells = opened(tuple(files)), []
    for id in ids:
        t = measure.picture(s, id)
        measure.fits(t, place)
        part, away, picture, line = view(lib, model, place, t.cam)
        photo = Image.open(id).convert("RGB") if isinstance(t, measure.Shot) else t.upright(t.photo())
        line = np.asarray(t.upright(Image.fromarray(line.astype("u1") * 255))) > 0
        picture = t.upright(picture)
        im = np.asarray(photo.resize(picture.size, Image.Resampling.LANCZOS)).copy()
        im[line] = (0, 255, 70)
        both = Image.new("RGB", (2 * picture.width + 4, picture.height), "white")
        both.paste(Image.fromarray(im), (0, 0))
        both.paste(picture, (picture.width + 4, 0))
        cells.append((both, f"{t.id}: photo with the model's edges, and the model"))
        off = differs(model, t, part, away)
        print(f"photo {t.id}: " + ("no depth to compare" if off is None else "its depth lies on the model" if not off else "its depth is not where the model has"))
        for share, by, p in (off or [])[:8]:
            print(f"  {named(p)}: {abs(by):.1f} ft {'farther' if by > 0 else 'NEARER: something is before it, or it is not there'}, over {100 * share:.0f}% of the depth")
    if len(cells) == 1:
        cells[0][0].save(out, quality=90)
        return print(out)
    rc.write_sheets(out, cells)
