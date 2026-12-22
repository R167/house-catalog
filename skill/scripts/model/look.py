"""Pictures of house.glb itself.

usage: look.py HOUSE.glb OUTDIR                          the house from eight sides, and each level from above, open and cut 4 ft up
       look.py HOUSE.glb OUT.png --from X,Y,Z --to X,Y,Z [--level NAME] [--cut FT] [--fov DEG]   one picture from a place in the house's frame
       look.py HOUSE.glb --list [--in X0,X1,Y0,Y1,Z0,Z1] [--name REGEX] [--room SLUG]      text, no picture: the parts, and how far each reaches

HOUSE.glb may also be the layer of equipment or furniture of a house; it has no rooms, so no level is drawn by itself.
Magenta: the back of a face is seen, so a part is open or inside out. Red: two parts of different color lie in one plane, which would flicker.
With --level, the levels over it, the ceilings and the roof are left out. Pictures need a C compiler (cc).
--with LAYER.glb, as often as needed, adds a layer of the same house, such as its furniture, to any of these.
--list is in feet, in the house's frame: x and y as house.toml says, z up. --in lists what of the parts lies in a box, and --room what stands in a room, after the room's
outline, ceiling and openings from the house.json beside HOUSE.glb. Write --in=-1,2,3,4,5,6 when the first is negative."""
import argparse
import ctypes
import json
import pathlib
import re
import struct
import subprocess
import sys
import tempfile

import manifold3d as m3
import numpy as np
from PIL import Image
from shapely.geometry import Polygon

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import glb
import solids as S
from limits import level_name

FLICKER = .012  # feet


def read(path):
    try:
        return glb.read(path)
    except (ValueError, KeyError, IndexError, TypeError, struct.error) as e:
        sys.exit(f"{path} cannot be read: {type(e).__name__} {e}")


def rasterizer():
    out = pathlib.Path(tempfile.mkdtemp()) / "raster.so"
    subprocess.run(["cc", "-O3", "-shared", "-fPIC", "-o", out, HERE / "raster.c", "-lm"], check=True, timeout=120)
    return ctypes.CDLL(str(out))


def floors(parts):
    """the height of each level, lowest first: the middle of its rooms' floors"""
    z = {}
    for p in parts:
        level = next((c for c in p["chain"] if c.startswith("level_")), None)
        if level and p["name"].startswith("floor_"):
            z.setdefault(level_name(level[6:]), []).append(p["tris"][:, :, 2].max())
    return dict(sorted(((k, float(np.median(v))) for k, v in z.items()), key=lambda kv: kv[1]))


def only(parts, level):
    """a level and those under it, without ceilings and roof"""
    order = list(floors(parts))
    over = {f"level_{n}" for n in order[order.index(level) + 1:]}
    return [p for p in parts if not (p["name"].startswith("ceil_") or "roof" in p["chain"] or over & set(p["chain"]))]


def to_solid(part):
    m = m3.Mesh(part["tris"].reshape(-1, 3).astype(np.float32), np.arange(len(part["tris"]) * 3).reshape(-1, 3).astype(np.uint32))
    m.merge()
    return m3.Manifold(m)


def under(part, z):
    """the faces of a part cut off at z, with their places in its picture, and nothing to close the cut"""
    rows = np.concatenate([part["tris"], part["uv"]], 2) if "uv" in part else part["tris"]
    up, out = rows[:, :, 2] > z, []
    for t, above in zip(rows[up.any(1) & ~up.all(1)], up[up.any(1) & ~up.all(1)]):
        corners = []
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            if not above[i]:
                corners.append(a)
            if above[i] != above[(i + 1) % 3]:
                corners.append(a + (b - a) * (z - a[2]) / (b[2] - a[2]))
        out += [[corners[0], corners[i], corners[i + 1]] for i in range(1, len(corners) - 1)]
    rows = np.concatenate([rows[~up.any(1)], np.array(out).reshape(-1, 3, rows.shape[2])])
    return dict(part, tris=rows[:, :, :3]) | (dict(uv=rows[:, :, 3:]) if "uv" in part else {})


def cut(parts, z):
    """what is under z, each cut solid closed with a dark face; an open part, as in the layer of furniture, stays open"""
    out = []
    for p in parts:
        low, high = p["tris"][:, :, 2].min(), p["tris"][:, :, 2].max()
        if low >= z:
            continue
        if high <= z:
            out.append(p)
            continue
        solid = to_solid(p)
        if solid.status() != m3.Error.NoError:
            out.append(under(p, z))
            continue
        m = solid.trim_by_plane((0, 0, -1), -z).to_mesh()
        t = np.array(m.vert_properties)[:, :3].astype(float)[np.array(m.tri_verts)]
        lid = (abs(t[:, :, 2] - z) < 1e-4).all(1)
        dark = dict(p, tris=t[lid], rgb=np.array([.17, .17, .19]), name="cut " + p["name"])
        out += [under(p, z) if "uv" in p else dict(p, tris=t[~lid]), {k: v for k, v in dark.items() if k != "uv"}]
    return out


def rays(hit, near, W, H, f):
    """where the pixels that show something are, from the camera: right, down, forward"""
    q = np.flatnonzero(hit)
    far = 1 / near[q].astype(float)
    return np.c_[(q % W + .5 - W / 2) / f * far, (q // W + .5 - H / 2) / f * far, far]


def paint(color, parts, owner, t, tris, uv, at):
    """puts the pictures of the parts that have one into the colors of the pixels; at is the place in the house that each pixel shows, on triangle t"""
    for i in np.unique(owner[t]):
        if "uv" not in parts[i]:
            continue
        here = np.flatnonzero(owner[t] == i)
        a, b, c = (tris[t[here], k] for k in range(3))
        n = np.cross(b - a, c - a)
        n /= (n ** 2).sum(1)[:, None]
        v, w = (np.cross(at[here] - a, c - a) * n).sum(1), (np.cross(b - a, at[here] - a) * n).sum(1)
        o, p, q = (uv[t[here], k] for k in range(3))
        color[here] = glb.texels(parts[i]["image"], o + v[:, None] * (p - o) + w[:, None] * (q - o), parts[i]["tint"]) ** (1 / 2.2)


def draw(lib, parts, eye, at, fov=45, width=1100, height=760, sharp=2):
    """a picture, and how many of its pixels are magenta and red, with the parts at fault"""
    eye, forward = np.array(eye, float), np.array(at, float) - np.array(eye, float)
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, [0, 0, 1.] if abs(forward[2]) < .999 else [0, 1., 0])
    right /= np.linalg.norm(right)
    turn = np.array([right, np.cross(forward, right), forward])
    W, H = width * sharp, height * sharp
    tris = np.concatenate([p["tris"] for p in parts])
    owner = np.repeat(np.arange(len(parts)), [len(p["tris"]) for p in parts])
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    size = np.linalg.norm(normal, axis=1)
    uv = np.concatenate([p.get("uv", np.zeros((len(p["tris"]), 3, 2))) for p in parts])[size > 1e-9]
    tris, owner, normal = tris[size > 1e-9], owner[size > 1e-9], normal[size > 1e-9] / size[size > 1e-9][:, None]
    front = ((tris[:, 0] - eye) * normal).sum(1) < 0
    seen, near = (tris - eye) @ turn.T, .2
    depth = seen[:, :, 2]
    keep = depth.min(1) > near
    flat, which = [seen[keep]], [np.flatnonzero(keep)]
    for k in np.flatnonzero((depth.min(1) <= near) & (depth.max(1) > near)):  # cut off what reaches behind the camera
        corners = []
        for a, b in zip(seen[k], np.roll(seen[k], -1, 0)):
            if a[2] > near:
                corners.append(a)
            if (a[2] > near) != (b[2] > near):
                corners.append(a + (b - a) * (near - a[2]) / (b[2] - a[2]))
        fan = [[corners[0], corners[i], corners[i + 1]] for i in range(1, len(corners) - 1)]
        flat.append(np.array(fan).reshape(-1, 3, 3))
        which.append(np.full(len(fan), k))
    flat, which = np.concatenate(flat).astype(np.float64).copy(), np.concatenate(which)
    colors = np.unique([np.round(p["rgb"], 2) for p in parts], axis=0, return_inverse=True)[1].ravel().astype(np.int32)
    glass = np.array([p["alpha"] < 1 for p in parts], np.uint8)
    z, tri, panes, tie = np.zeros(W * H, np.float32), np.full(W * H, -1, np.int32), np.zeros(W * H, np.uint8), np.zeros(W * H, np.uint8)
    ptr = lambda a: np.ascontiguousarray(a).ctypes.data_as(ctypes.c_void_p)
    given = [flat, front[which].astype(np.uint8), glass[owner[which]], colors[owner[which]], normal[which]]
    given = [np.ascontiguousarray(g) for g in given]
    lib.raster(len(flat), *map(ptr, given), ctypes.c_double(H / 2 / np.tan(np.radians(fov) / 2)), W, H, ctypes.c_double(FLICKER), ptr(z), ptr(tri), ptr(panes), ptr(tie))
    hit = tri >= 0
    t = which[tri[hit]]
    n = normal[t] * np.where(front[t], 1, -1)[:, None]
    sun = np.array([.35, .45, .82]) / np.linalg.norm([.35, .45, .82])
    light = .62 + .36 * np.clip(n @ sun, 0, 1) + .06 * n[:, 0] + .05 * n[:, 1]
    color = np.array([p["rgb"] for p in parts])[owner[t]]
    paint(color, parts, owner, t, tris, uv, eye + rays(hit, z, W, H, H / 2 / np.tan(np.radians(fov) / 2)) @ turn)
    color *= light[:, None]
    back, red = ~front[t] & ~np.array([p["double"] for p in parts])[owner[t]], tie[hit] > 0
    color[back], color[red] = (1, 0, 1), (1, 0, 0)
    img = np.full((W * H, 3), (.89, .91, .92))
    img[hit] = color
    img[panes > 0] = img[panes > 0] * .62 + np.array([.5, .68, .85]) * .38
    img = img.reshape(H, W, 3)
    part, way = np.full(W * H, -1), np.zeros((W * H, 3))
    part[hit], way[hit] = owner[t], normal[t]
    part, way, line = part.reshape(H, W), way.reshape(H, W, 3), np.zeros((H, W), bool)
    line[:, :-1] |= (part[:, :-1] != part[:, 1:]) | (abs(way[:, :-1] - way[:, 1:]).sum(-1) > .3)
    line[:-1] |= (part[:-1] != part[1:]) | (abs(way[:-1] - way[1:]).sum(-1) > .3)
    img[line] *= .72
    img = np.clip(img, 0, 1).reshape(height, sharp, width, sharp, 3).mean((1, 3))
    names = lambda which: sorted({parts[i]["name"] for i in np.unique(owner[t[which]])})
    return Image.fromarray((img * 255).astype(np.uint8)), dict(magenta=int(back.sum()), red=int(red.sum()), parts=names(back) + names(red))


def views(parts):
    """name, parts, eye, at, fov of the usual pictures"""
    house = np.concatenate([p["tris"].reshape(-1, 3) for p in [p for p in parts if "site" not in p["chain"]] or parts])
    low, high = house.min(0), house.max(0)
    middle, far = (low + high) / 2, np.linalg.norm(high - low) * 1.25
    for i in range(8):
        a = np.radians(22.5 + 45 * i)
        up = .12 if i % 2 else .6
        yield f"outside-{i}", parts, middle + far * np.array([np.cos(a), np.sin(a), up]), middle, 42
    for level, z in floors(parts).items():
        own = only(parts, level)
        rooms = np.concatenate([p["tris"].reshape(-1, 3) for p in own if p["name"].startswith("floor_") and f"level_{level}" in p["chain"]])
        c = (rooms.min(0) + rooms.max(0)) / 2
        wide = np.linalg.norm(rooms.max(0)[:2] - rooms.min(0)[:2]) * 1.15
        yield f"{level}-above", own, (c[0], c[1], z + wide), (c[0], c[1], z), 48
        yield f"{level}-open", own, (c[0] - .25 * wide, c[1] - .7 * wide, z + .8 * wide), (c[0], c[1], z), 48
        yield f"{level}-cut", cut(own, z + 4), (c[0] - .25 * wide, c[1] - .7 * wide, z + .8 * wide), (c[0], c[1], z), 48


def reach(part, *spaces):
    """the two far corners of what of a part lies in every space, or None"""
    corners = part["tris"].reshape(-1, 3)
    low, high = corners.min(0), corners.max(0)
    for s in spaces:
        box = np.array(s.bounding_box())
        if (low >= box[3:]).any() or (high <= box[:3]).any():
            return None
    if spaces:
        solid = to_solid(part)
        if solid.status() != m3.Error.NoError:  # an open mesh has no inside: all of it
            return low, high
        for s in spaces:
            solid ^= s
        if solid.is_empty():
            return None
        low, high = np.split(np.array(solid.bounding_box()), 2)
    return low, high


def room(document, slug):
    """prints a room of house.json; gives the space in it, and that space a hair smaller, which the walls around it do not touch"""
    if not document.is_file():
        sys.exit(f"--room needs {document}, which build.py writes beside the model")
    house = json.loads(document.read_text())
    places = {p["slug"]: p for p in house["places"]}
    if slug not in places:
        sys.exit(f"no room {slug}; there are {', '.join(places)}")
    p = places[slug]
    z, ceiling, outline = p["floor_z_ft"], p["ceiling"], Polygon(p["polygon_ft"])
    print(f"{slug}: {p['name']}, {p['kind']} on level {p['level']}, {p['area_sqft']} sq ft, floor at z {z:.2f} ft ({p['confidence']})")
    print("outline, x,y in ft:", " ".join(f"{x:.2f},{y:.2f}" for x, y in p["polygon_ft"]))
    high = 8.
    if not ceiling:
        print("ceiling: none")
    elif knots := next((v for k, v in ceiling.items() if k.startswith("profile_")), None):
        axis, high = "x" if "profile_x_height" in ceiling else "y", max(h for _, h in knots)
        print("ceiling, ft over the floor, sloped:", ", ".join(f"{h:.2f} at {axis} {at:.2f}" for at, h in knots), f"({ceiling['confidence']})")
    else:
        high = ceiling["height_ft"]
        print(f"ceiling: {high:.2f} ft over the floor ({ceiling['confidence']})")
    own = [o for o in house["openings"] if slug in o["connects"]]
    print("openings:" if own else "openings: none")
    for o in own:
        (x0, y0), (x1, y1), base = o["p0_ft"], o["p1_ft"], o["z_base_ft"]
        to = ", ".join(c for c in o["connects"] if c != slug) or "outside"
        print(f"  {o['slug']}: {o['kind']} to {to}, x,y {x0:.2f},{y0:.2f} to {x1:.2f},{y1:.2f}, {o['width_ft']:.2f} ft wide, z {base + o['sill_ft']:.2f} to {base + o['head_ft']:.2f} ({o['confidence']}, height {o['height_confidence']})")
    return S.prism(outline, z, z + high), S.prism(S.grow(outline, -.01), z + .01, z + high - .01)


def show(house, within, name, slug, more=()):
    """--list"""
    parts, spaces, inner = [p for f in (house, *more) for p in read(f)], [], []
    if name:
        try:
            parts = [p for p in parts if re.search(name, p["name"])]
        except re.error as e:
            sys.exit(f"--name {name}: not a regular expression: {e}")
    if within:
        try:
            x0, x1, y0, y1, z0, z1 = map(float, within.split(","))
        except ValueError:
            sys.exit("--in takes six numbers, in feet: X0,X1,Y0,Y1,Z0,Z1")
        if not (x0 < x1 and y0 < y1 and z0 < z1):
            sys.exit("--in: the first of each two numbers has to be the smaller one: X0,X1,Y0,Y1,Z0,Z1")
        spaces = inner = [S.block(x0, x1, y0, y1, z0, z1)]
    if slug:
        whole, less = room(house.with_name("house.json"), slug)
        spaces, inner = [*spaces, whole], [*inner, less]
    rows = [(p, reach(p, *spaces)) for p in parts if not inner or reach(p, *inner)]
    print(f"{len(rows)} parts" + (" in there. Of each, only what lies in there; from, to in ft:" if spaces else "; from, to in ft:"))
    wide = max((len(p["name"]) for p, _ in rows), default=0)
    print(f"{'part':{wide}} {'x':>16} {'y':>16} {'z':>16}  under, material")
    for p, (low, high) in rows:
        print(f"{p['name']:{wide}}", *(f"{a + 0.:7.2f} {b + 0.:8.2f}" for a, b in zip(low.round(2), high.round(2))), "", f"{''.join(p['chain'][-2:-1])}, {p['material']}")


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("house", type=pathlib.Path)
    a.add_argument("out", type=pathlib.Path, nargs="?")
    a.add_argument("--with", dest="more", type=pathlib.Path, action="append", default=[], metavar="LAYER.glb")
    a.add_argument("--from", dest="eye", help="write --from=-1,2,3 when the first is negative")
    a.add_argument("--to", dest="at")
    a.add_argument("--level")
    a.add_argument("--cut", type=float, help="cut the level this many feet over its floor")
    a.add_argument("--fov", type=float, default=60)
    a.add_argument("--list", action="store_true")
    a.add_argument("--in", dest="within", metavar="X0,X1,Y0,Y1,Z0,Z1")
    a.add_argument("--name", metavar="REGEX")
    a.add_argument("--room", metavar="SLUG")
    a = a.parse_args()
    if not a.house.is_file():
        sys.exit(f"there is no {a.house}: build.py makes it")
    if a.list:
        if a.out or a.eye or a.at or a.level or a.cut:
            sys.exit("--list draws nothing: it goes with --in, --name and --room only")
        return show(a.house, a.within, a.name, a.room, a.more)
    if a.within or a.name or a.room:
        sys.exit("--in, --name and --room go with --list")
    if not a.out:
        sys.exit("say where the pictures go, or --list for text")
    parts, lib = [p for f in (a.house, *a.more) for p in read(f)], rasterizer()
    if a.level and a.level not in floors(parts):
        sys.exit(f"no level {a.level}; there are {', '.join(floors(parts))}")
    if a.eye or a.at:
        if not (a.eye and a.at):
            sys.exit("--from and --to go together")
        if a.level:
            parts = only(parts, a.level)
            parts = cut(parts, floors(parts)[a.level] + a.cut) if a.cut else parts
        todo = [(a.out, parts, *([float(v) for v in p.split(",")] for p in (a.eye, a.at)), a.fov)]
    else:
        a.out.mkdir(parents=True, exist_ok=True)
        todo = [(a.out / f"{name}.png", *rest) for name, *rest in views(parts)]
    bad = 0
    for path, shown, eye, at, fov in todo:
        img, faults = draw(lib, shown, eye, at, fov)
        img.save(path)
        bad += faults["magenta"] > 20  # a pixel at an edge is rounding
        print(path, f"magenta {faults['magenta']} red {faults['red']}", *faults["parts"])
    sys.exit(bad > 0)


if __name__ == "__main__":
    main()
