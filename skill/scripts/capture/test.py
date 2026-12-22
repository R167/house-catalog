"""Makes the invented capture and compares what the reader says of it with what is true: test.py [--keep FOLDER] [PART ...]

Without a PART all of them, in about three minutes. PARTS at the end has their names. --keep makes the capture once, in that folder, and uses it again."""
import argparse
import contextlib
import io
import json
import os
import pathlib
import re
import shutil
import sys
import types
import subprocess
import tempfile
import tomllib
import zipfile
import zlib

import numpy as np
from PIL import Image

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import checked
import depthview
import drift
import fusion
import measure
import place as places
import roomcapture as rc
import synth
import walls

bad = 0


def check(name, got, want, tol):
    global bad
    ok = got is not None and abs(got - want) <= tol
    bad += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {name:34} {'-' if got is None else format(got, '.3f')}  want {want:.3f} +-{tol}")


def yes(name, cond):
    global bad
    bad += not cond
    print(f"  {'ok  ' if cond else 'FAIL'} {name}")


# Worked by hand, so it does not share the generator's code: a camera at the origin looking along -z.
c = rc.Camera([[100, 0, 50], [0, 100, 40], [0, 0, 1]], np.eye(4), 101, 81)
yes("pixel right of centre is +x, below is -y", np.allclose(c.unproject(150, 140, 2.0), [2, -2, -2]))
yes("projection inverts it", np.allclose(c.project([2, -2, -2]), (150, 140, 2)))


def reads(path, truth):
    s = rc.Session(str(path))
    for id, st in s.stills.items():
        t = truth[id]
        what = t["what"]
        print(f"still {id}: {what}, turned {t['hold']}")
        px = np.array(t["px"])
        vx, vy = st.to_view(px[:, 0], px[:, 1])
        im = np.asarray(st.view()).astype(int)
        yes("view is upright (portrait shots are tall)", (im.shape[0] > im.shape[1]) == (t["hold"] in (90, 270)))
        x0, y0, x1, y1 = vx.min(), vy.min(), vx.max(), vy.max()
        h, w = im.shape[:2]
        if what == "window":
            yes("corners read top-left first in the view", vx[0] < vx[1] and vy[0] < vy[3])
            ctr = im[int(vy.mean()), int(vx.mean())]
            yes("window is blue where the box says it is", ctr[2] > ctr[0] + 60)
            for how, r in (("box", st.measure_box(x0, y0, x1, y1)), ("quad", st.measure_quad(list(zip(vx, vy))))):
                yes(f"{how}: seen as flat on a wall", r.get("shape") == "flat on a wall")
                check(f"{how} width", r.get("width"), 1.2, 0.04 if how == "quad" else 0.06)
                check(f"{how} height", r.get("height"), 1.0, 0.04 if how == "quad" else 0.10)
                check(f"{how} sill above floor", r.get("bottom_above_floor"), 0.9, 0.04 if how == "quad" else 0.06)
                if s.walls(st.world) and how == "quad":
                    d = min((v["distance"] for v in r["walls"]), default=None)
                    check("quad to the side wall", d, 1.4, 0.05)
            continue
        lo, hi = synth.BED if what == "bed" else synth.TABLE
        size = hi - lo
        r = st.measure_box(max(0, x0 - 20), max(0, y0 - 20), min(w, x1 + 20), min(h, y1 + 20))
        if "error" in r:
            yes(r["error"], False); continue
        got = sorted([r["width"], r["depth"]])
        check("long side", got[1], max(size[0], size[2]), 0.07)
        check("short side", got[0], min(size[0], size[2]), 0.07)
        check("top above floor", r.get("top_above_floor"), size[1], 0.04)
        if id == "0007":
            yes("flagged as not trusted for placement, other world", not r["placement_trusted"] and r["world"] == "w-b")
            continue
        check("gap to the wall at its head", min(v["distance"] for v in r["walls"]), lo[0], 0.06)
        off = np.linalg.norm((r["center"] - synth.world((lo + hi) / 2))[[0, 2]])
        check("centre, horizontal error", off, 0, 0.06)
        p = st.measure_point((w - 1) / 2, (h - 1) / 2)
        check("centre pixel to true surface point", float(np.linalg.norm(p["position"] - np.array(t["center_hit"]))), 0, 0.03)

    m = s.marks()
    yes("7 marks", len(m) == 7)
    yes("speech around the bed mark", "this here [HERE] is the bed" in m[0]["speech"].replace("so ", "") or "[HERE]" in m[0]["speech"] and "bed" in m[0]["speech"])
    yes("no speech leaks between marks", "window" in m[2]["speech"] and "bed" not in m[2]["speech"])
    print("   ", m[0]["speech"])
    e = rc.convention_error(s)
    if e is not None:
        check("axes check, px", e, 0, 1)

    if "frames.jsonl" in s.names:
        print("the recording of every frame")
        st = fusion.Stream(s)
        film, deep = [r for r in st.rows if r.get("video") is not None], [r for r in st.rows if r.get("depth")]
        yes(f"{len(st.rows)} rows, {len(film)} with video, {len(deep)} with depth", len(deep) == 340 and len(st.rows) == 1020 and len(film) in (0, 340))
        yes("K is written once, not in every row", sum("K" in json.loads(l) for l in s.read("frames.jsonl").splitlines() if l.endswith(b"}")) == 1)
        z, conf = st.depth(deep[0])
        r0 = deep[0]
        true, _, kind = synth.render(st.camera(r0, 256, 192).K, st.fix(r0) @ np.array(r0["T"]), 256, 192, [synth.visitor(r0["t"])])
        yes("a depth map comes back as it was, not a number included", np.isnan(z[0, 0]) and np.nanmedian(abs(z - true)[conf == 2]) < .01 and set(np.unique(conf)) <= {0, 1, 2})
        n = [len(list(fusion.stream_maps(s, "w-a", rate=k))) for k in (None, 5)]
        yes(f"half the maps on request ({n[1]} of {n[0]})", .4 < n[1] / n[0] < .6)
        if film:
            times = fusion.video_times(s.url("video/000.mov"))
            yes(f"every picture has its row, to the microsecond ({len(times)} pictures)", len(times) == len(film) and abs(times - [r["pts"] for r in film]).max() <= 1)
            off = [np.median(abs(rgb.astype(float) - synth.render(np.array(r["K"], float), st.camera(r).T, *r["size"], [synth.visitor(r["t"])])[1])) for r, rgb in st.pictures(film[::40])]
            yes(f"pictures show what their own pose sees (colour off by {max(off or [99]):.1f})", len(off) > 6 and max(off) < 12)
            with tempfile.TemporaryDirectory() as d:
                made = fusion.save_frames(s, d, [17.0, 18.5])
                yes("frames: two upright files near the times asked for", len(made) == 2 and all(abs(m["t"] - m["asked"]) <= .26 and Image.open(m["file"]).size == (240, 320) for m in made))
        c = fusion.fuse(s, "w-a", say=lambda *_: None)
        p, n = (c["p"] - synth.ORIGIN) @ synth.M, c["n"] @ synth.M
        name = "fused"
        for axis, length in ((0, 4.0), (1, 2.5), (2, 5.0)):
            o = [i for i in range(3) if i != axis]
            mid = (abs(n[:, axis]) > .97) & (p[:, o[0]] > .3) & (p[:, o[0]] < synth.ROOM[o[0]] - .3) & (p[:, o[1]] > .3) & (p[:, o[1]] < synth.ROOM[o[1]] - .3)
            lo, hi = p[mid & (abs(p[:, axis]) < .1)][:, axis], p[mid & (abs(p[:, axis] - length) < .1)][:, axis]
            check(f"{name}: {'length height width'.split()[axis]}", np.median(hi) - np.median(lo), length, .006)
        yes(f"{name}: walls are thin ({1000 * np.std(hi):.1f} mm)", np.std(hi) < .004)
        body = (p[:, 2] > 3.55) & (p[:, 2] < 4.0) & (p[:, 0] > .6) & (p[:, 0] < 3.9) & (p[:, 1] > .7) & (p[:, 1] < 1.65)
        yes(f"who walked through is gone ({body.sum()} points left of {len(p)})", body.sum() < .001 * len(p))
        bed = (abs(p[:, 1] - .55) < .02) & (p[:, 0] > .3) & (p[:, 0] < 1.9) & (p[:, 2] > 1.7) & (p[:, 2] < 2.8)
        yes("the bed is red and faces up", bed.sum() > 1000 and np.median(n[bed, 1]) > .98 and (np.median(c["c"][bed], 0) @ [1, -1, 0]) > 90)
    elif s.stills["0001"].row.get("depth"):
        c = fusion.fuse(s, "w-a", say=lambda *_: None)
        yes(f"fuse works on photos alone ({len(c['p'])} points)", len(c["p"]) > 20000)


HOUSE = """# the two rooms, with walls up to 3 in from where the capture has them, in a frame of its own
[house]
name = "Test house"
slug = "test"
origin = "nowhere"
[faces.main.x]
W = 10.0
E = 23.3
PW = 23.7
PE = 33.2
[faces.main.y]
S = -20.0
N = -3.8
[[level]]
name = "main"
floor = 0
top = 8.2
outline = [[9.5, -20.5], [33.7, -20.5], [33.7, -3.3], [9.5, -3.3]]
[[room]]
slug = "a"
name = "A"
conf = "assumed"
level = "main"
outline = [["W", "S"], ["E", "S"], ["E", "N"], ["W", "N"]]
[[room]]
slug = "b"
name = "B"
conf = "assumed"
level = "main"
outline = [["PW", "S"], ["PE", "S"], ["PE", "N"], ["PW", "N"]]
"""


def walls_of(zip_, tmp):
    """walls.py from end to end, with the names of a described house"""
    folder, out = pathlib.Path(tmp) / "house", pathlib.Path(tmp) / "walls"
    folder.mkdir()
    (folder / "house.toml").write_text(HOUSE)
    py, here = [sys.executable, "-B", "-I"], pathlib.Path(__file__).parent
    others = [subprocess.Popen([*py, str(here / "roomcapture.py"), "fuse", zip_, f"{tmp}/{n}.ply"], stdout=subprocess.PIPE, text=True) for n in "ab"]
    run = subprocess.run([*py, str(here / "walls.py"), zip_, str(out), "--house", str(folder), "--level", "main"], capture_output=True, text=True)
    yes("walls.py runs" + run.stderr[-300:], run.returncode == 0)
    said = [run.stdout] + [p.communicate()[0] for p in others]
    yes("of three processes at once one puts the cloud together, and the others take it", sum("cells, " in x for x in said) == 1 and sum("points, from " in x for x in said) == 2)
    kept = pathlib.Path(zip_).with_suffix(".cache")
    yes("both give the same file, and nothing half is left", pathlib.Path(f"{tmp}/a.ply").read_bytes() == pathlib.Path(f"{tmp}/b.ply").read_bytes() and sorted(p.suffix for p in kept.iterdir()) == [".lock", ".npz"])
    was, fusion.fuse, made = fusion.fuse, lambda *_, **__: made.append(1) or {"p": np.zeros((1, 3)), "n": np.zeros((1, 3)), "c": np.zeros((1, 3), "u1"), "maps": np.ones(1)}, []
    s = rc.Session(zip_)
    for a in (dict(), dict(rate=5), dict(stills=True), dict(world="w-b"), dict(rate=5)):
        fusion.kept(s, say=len, **a)
    yes("another rate, world or the photos alone make a cloud of their own, once", len(made) == 3)
    s._start = {n: i for n, i in s._start.items() if n != "events.jsonl"}
    fusion.kept(s, say=len)
    yes("so does a capture that was exported again", len(made) == 4)
    for f in kept.glob("*.npz"):
        f.write_bytes(b"half")
    fusion.kept(s, say=len)
    yes("a broken file is made again", len(made) == 5)
    mine = pathlib.Path(tmp) / "mine"
    mine.write_text("mine")
    for f in kept.glob("*.lock"):
        f.unlink()
        f.symlink_to(mine)
    fusion.kept(s, say=len)
    yes("a lock that is a link is not opened", len(made) == 6 and mine.read_text() == "mine")
    there = kept.rename(pathlib.Path(tmp) / "elsewhere")
    shutil.rmtree(there)
    there.mkdir()
    kept.symlink_to(there)
    fusion.kept(s, say=len)
    yes("and nothing is kept in a folder that is a link", len(made) == 7 and not list(there.iterdir()))
    kept.unlink()
    fusion.fuse = was
    if run.returncode:
        return
    yes("and is certain where the capture is in the house", "turned 90 degrees" in run.stdout and "NOT CERTAIN: compare" not in run.stdout)
    d = json.loads((out / "walls.json").read_text())
    at = {f["face"]: f["at"] * .3048 for f in d["faces"] if "face" in f}
    yes("finds the six walls and nothing else", len(d["faces"]) == 6 and set(at) == {"W", "E", "PW", "PE", "S", "N"})
    for a, b, true in (("W", "E", 4.0), ("E", "PW", synth.WALL), ("PW", "PE", 3.0), ("S", "N", 5.0)):
        check(f"{a} to {b}", at[b] - at[a], true, .012)
    check("height of the ceiling", d["ceilings"][0]["z"] * .3048, 2.5, .012)
    yes("finds the doorway from both sides and the window, and nothing else", sorted(o["kind"] for o in d["openings"]) == ["door or doorway"] * 2 + ["window or mirror"])
    for o in d["openings"]:
        door = o["kind"] == "door or doorway"
        check(f"{o['kind']}: width", o["width"] * .3048, .8 if door else 1.2, .01 if all(o["jambs_seen"]) else .06)
        check(f"{o['kind']}: head", o["head"] * .3048, 2.03 if door else 1.9, .05)
        check(f"{o['kind']}: sill", o["sill"] * .3048, 0 if door else .9, .05)
    turned = places.Place(synth.YAW + np.radians(24), [10., 20, 0])           # the same house drawn askew: no wall of it runs along an axis
    turned.move = turned.move - turned.points(synth.ORIGIN) + turned.move
    (folder / "askew.json").write_text(json.dumps(turned.fields()))
    run = subprocess.run([*py, str(here / "walls.py"), zip_, str(out / "askew"), "--place", str(folder / "askew.json")], capture_output=True, text=True)
    yes("walls.py runs on it askew" + run.stderr[-300:], run.returncode == 0)
    a = json.loads((out / "askew" / "walls.json").read_text())
    yes(f"and finds the same six walls, each as one line ({len(a['faces'])} along an axis, {len(a['slanted'])} askew)", not a["faces"] and len(a["slanted"]) == 6)
    true = lambda q: turned.points(synth.world(q))[:2]
    for name, line, looks in (("b = 0", [(0, 0, 0), (7.12, 0, 0)], (0, 0, 1)), ("a = 0", [(0, 0, 5), (0, 0, 0)], (1, 0, 0))):      # from the left, seen from inside
        way = turned.ways(synth.M @ looks)
        w = max((w for w in a["slanted"] if abs((w["looks_deg"] - np.degrees(np.arctan2(way[1], way[0])) + 180) % 360 - 180) < 2), key=lambda w: -abs((np.mean(w["line"], 0) - true(line[0])) @ way[:2]))
        off = [abs((np.array(e) - true(line[0])) @ way[:2]) for e in w["line"]]
        ahead = (true(line[1]) - true(line[0])) @ np.subtract(*w["line"][::-1])
        yes(f"wall {name} lies where it is, to {max(off):.3f} ft, from its left end", max(off) < .06 and ahead > 0)
    glass = [(w, o) for w in a["slanted"] for o in a["openings"] if o["face"] == w["name"] and "window" in o["kind"]]
    yes("and the doorway and the window in them", len(a["openings"]) == 3 and len(glass) == 1)
    if glass:
        w, o = glass[0]
        p, q = np.array(w["line"])
        at = [p + (q - p) * v / w["length"] for v in o["along"]]
        yes("the window is where it is, counted from the left", max(min(np.linalg.norm(v - true((x, 0, 0))) for x in synth.WINDOW[:2]) for v in at) < .25 and abs(o["width"] - 1.2 / .3048) < .2)
    rows = tomllib.loads((out / "distances.toml").read_text())["distance"]
    (folder / "fit.toml").write_text((out / "distances.toml").read_text())
    run = subprocess.run([sys.executable, "-B", "-I", str(pathlib.Path(__file__).resolve().parents[1] / "model" / "fit.py"), str(folder)], capture_output=True, text=True)
    yes("the fit takes them" + (run.stdout + run.stderr)[-300:] * bool(run.returncode), run.returncode == 0)
    if run.returncode == 0:
        v = json.loads((folder / "fitted.json").read_text())["faces"]
        for a, b, true in (("W", "E", 4.0), ("PW", "PE", 3.0), ("S", "N", 5.0)):
            check(f"{a} to {b}, after the fit on the scan alone", (v[b] - v[a]) * .3048, true, .04)
    yes("and gives a row for each pair of walls", {(r["from"], r["to"]) for r in rows} == {("W", "E"), ("E", "PW"), ("PW", "PE"), ("S", "N")})


def refuses(what, do):
    try:
        do()
    except (rc.Broken, ValueError, SystemExit) as e:
        return yes(f"{what}: refused ({e})", True)
    yes(f"{what}: refused", False)


def commands(folder, tmp):
    """What somebody types: calls as they were before there were options, wrong ones, and start"""
    script, zip_, tmp = str(pathlib.Path(__file__).with_name("roomcapture.py")), f"{folder}.zip", pathlib.Path(tmp) / "commands"
    tmp.mkdir()

    def call(*a, python=sys.executable):
        r = subprocess.run([python, "-B", "-I", script, *map(str, a)], capture_output=True, text=True, cwd=tmp)
        return r.returncode, r.stdout, r.stderr
    code, said, _ = call("--help")
    yes("the help names start first", code == 0 and said.index("roomcapture.py start") == said.index("roomcapture.py "))
    yes("each command has its own help", all(call(c, "--help")[0] == 0 for c in ("start", "point", "frames", "walls")))
    for what, a, names in (("no pixel", ("point", zip_, "0001"), "X Y"), ("a word for a pixel", ("point", zip_, "0001", "3", "x"), "X Y"), ("a photo that is not there", ("box", zip_, "0099", 1, 2, 3, 4), "0001, 0002"),
                           ("a pixel beside the photo", ("point", zip_, "0001", 5000, 3), "1200 x 1600"), ("no such capture", ("info", folder.parent / "CP-0.zip"), folder.name), ("a file that is no zip", ("info", script), "no zip"),
                           ("no such world", ("depth", zip_, tmp / "x", "w-q"), "w-a, w-b"), ("a time that is none", ("frames", zip_, tmp / "x", "5-x"), "FROM-TO/STEP"), ("no such command", ("look", zip_), "'start', "),
                           ("a rate that is none", ("fuse", zip_, "x.ply", "rate=no"), "rate=5"), ("a house without its file", ("walls", zip_, tmp / "x", "--house", tmp, "--level", "main"), "house.toml")):
        code, said, wrong = call(*a)
        yes(f"{what}: {wrong.strip()[:110]}", code and not said and len(wrong.strip().splitlines()) == 1 and names in wrong)
    s = rc.Session(zip_)
    code, said, _ = call("point", zip_, "2", 600, 700)
    got = json.loads(said)
    yes("a photo by its bare number, and the units", code == 0 and got["units"].startswith("metres") and np.allclose(got["position"], s.stills["0002"].measure_point(600, 700)["position"], atol=.001))
    yes("fuse with its words in any order", call("fuse", zip_, tmp / "new" / "c.ply", "stills", "w-a")[0] == 0 and (tmp / "new" / "c.ply").stat().st_size > 1e6)
    yes("views with a sheet", call("views", zip_, tmp / "v", "--sheet")[0] == 0 and len(list((tmp / "v").glob("000?.jpg"))) == 7 and max(Image.open(tmp / "v" / "sheet.jpg").size) <= 2000)
    rc.write_sheets(str(tmp), [(Image.new("RGB", (300, 400)), str(i)) for i in range(150)])
    yes("many photos get a second sheet, none too large", (tmp / "sheet-2.jpg").exists() and all(max(Image.open(p).size) <= 2000 for p in tmp.glob("sheet*.jpg")))
    rows = [json.loads(x) for x in (folder / "events.jsonl").read_text().splitlines()]
    for r in rows:
        r.pop("hit", None)
    bare = tmp / "bare" / folder.name
    shutil.copytree(folder, bare)
    (bare / "events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    for f in (bare / "stills").glob("*.json"):
        r = json.loads(f.read_text())
        r.pop("hit", None)
        f.write_text(json.dumps(r))
    said = call("marks", bare)[1]
    yes("a mark without a distance says so", "no distance: " in said and "0.00 ft" not in said)
    code, said, wrong = call("start", zip_, tmp / "start")
    yes("start runs" + wrong[-300:], code == 0 and "NOT MADE" not in said)
    order = [said.find(x) for x in ("7 stills", "s  and this is the window", "[HERE]", "being made now", "depth.txt has the same text")]
    yes("what takes no time comes first", -1 not in order and order == sorted(order))
    yes("and all its pictures are there", all((tmp / "start" / x).exists() for x in ("views/0001.jpg", "views/sheet.jpg", "depth/overview.png", "walls/walls.png")))
    if shutil.which("ffmpeg"):
        code, said, _ = call("frames", zip_, tmp / "f", "17", "18-19/0.5", "900", "--sheet")
        lines = said.splitlines()
        yes("frames says which file is which time, and which is not near", code == 0 and lines[0].startswith("asked 17.00 s, got 1") and "NOT NEAR" in lines[4] and "NOT NEAR" not in "".join(lines[:4]) and (tmp / "f" / "sheet.jpg").exists())
    code, said, _ = call("path", zip_, "17-19", "900")
    lines = said.splitlines()
    yes("path: a line for each second, and which one has no pose", code == 0 and len(lines) == 5 and "metres" in lines[0] and "no pose" not in "".join(lines[1:4]) and "no pose" in lines[4])
    code, said, _ = call("path", zip_)
    yes("path: without times, every second of the walk, with all its photos", code == 0 and len(said.splitlines()) > 50 and all(f"photo {i}" in said for i in s.stills))
    import over
    layers = tmp / "layers"
    layers.mkdir()
    for name, parts in (("house.glb", "walls floor roof"), ("older.glb", "walls floor"), ("furnishings.glb", "table chair floor_x")):
        (layers / name).write_text(parts)
    real, over.glb.read = over.glb.read, lambda f: [dict(name=n, tris=[0]) for n in pathlib.Path(f).read_text().split()]      # the names of parts are all that counts
    try:
        got = over.left_out([str(layers / "house.glb")], over.parts([str(layers / "house.glb")]))
        both = [str(layers / n) for n in ("house.glb", "furnishings.glb")]
        yes("a layer left beside the model is named, another version of the house is not", got == [str(layers / "furnishings.glb")] and not over.left_out(both, over.parts(both)))
    finally:
        over.glb.read = real
    skill = tmp / "skill"
    shutil.copytree(pathlib.Path(__file__).parent, skill / "scripts" / "capture", ignore=shutil.ignore_patterns("__pycache__"))
    script = str(skill / "scripts" / "capture" / "roomcapture.py")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(tmp / "empty")], check=True)
    empty = str(tmp / "empty" / "bin" / "python")
    code, _, wrong = call("info", zip_, python=empty)
    yes("without numpy it says how to set it up", code and "-m venv" in wrong and "requirements.txt" in wrong and "Traceback" not in wrong)
    (skill / "venv" / "bin").mkdir(parents=True)
    (skill / "venv" / "bin" / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    (skill / "venv" / "bin" / "python").chmod(0o755)
    yes("and with the skill's environment there it runs in that", call("info", zip_, python=empty)[:2] == call("info", zip_)[:2] and call("info", zip_, python=empty)[0] == 0)


def photos_only(folder, truth):
    for name in ("planes.json", "mesh.ply", "frames.jsonl", "depth.bin"):
        os.remove(folder / name)
    reads(folder, truth)


def said_by(*a):
    """What a command prints; a refusal comes back as its one line"""
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            rc.main([*map(str, a)])
    except SystemExit as e:
        return str(e.code)
    return out.getvalue()


def slid(folder, tmp):
    """A walk that slides away on its way: each few seconds are laid back onto another walk that is placed, and all commands then see the true place"""
    to = pathlib.Path(tmp) / "slid" / folder.name
    shutil.copytree(folder, to)
    good, ft = rc.Session(str(folder)), 1 / .3048
    home = places.Place(-synth.YAW, [10., 5., -synth.FLOOR * ft], world="w-a")
    lost = np.array([[0, 0, 0, 0, 0], [20, 0, 0, 0, 0], [30, .9, -.4, .1, np.radians(2)], [40, 1.3, .3, .1, np.radians(-1)], [60, 1.3, .3, .1, np.radians(-1)]], float)
    stream, rows = fusion.Stream(good), [json.loads(r) for r in (folder / "frames.jsonl").read_text().splitlines()]
    for r, row in zip(stream.rows, rows):                               # where the phone would think it was, so that the moves of `lost` bring it home
        x, y, z, turn = (np.interp(r["t"], lost[:, 0], lost[:, i]) for i in range(1, 5))
        fix, c, s_ = stream.fix(r), np.cos(turn), np.sin(turn)
        T = fix @ np.array(r["T"])
        T[:3, :3] = np.array([[c, 0, s_], [0, 1, 0], [-s_, 0, c]]).T @ T[:3, :3]
        T[:3, 3] -= home.back_ways([x, y, z]) / ft
        row["T"] = (np.linalg.inv(fix) @ T).tolist()
    (to / "frames.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    s, c = rc.Session(str(to)), fusion.kept(good, "w-a", say=len)
    maps = drift.looks(s, "w-a", home)
    moves, _, before, after, strong = drift.find(maps, home.points(c["p"][::9]), home.ways(c["n"][::9]))
    yes(f"of a walk that slid, what lies on the other walk: {np.nanmean(before):.2f} before, {np.nanmean(after):.2f} after", np.nanmean(before) < .6 and np.nanmean(after) > .85)
    true = np.stack([np.interp(moves[:, 0], lost[:, 0], lost[:, i]) for i in range(1, 5)], 1)
    off = abs(moves[:, 1:] - true) * [12, 12, 12, 180 / np.pi]
    check("the moves are off by at most, in", off[:, :3].max(), 0, 1.5)
    check("and the turns, degrees", off[:, 3].max(), 0, .7)
    np.savez(pathlib.Path(tmp) / "slid.npz", th=home.turn, t=home.move, world="w-a", drift=moves)
    r = next(r for r in fusion.Stream(s).rows if r["t"] > 45)
    was = fusion.Stream(s).camera(r).origin
    places.load(str(pathlib.Path(tmp) / "slid.npz"), s)
    want = next(q for q in stream.rows if q["t"] == r["t"])
    now, true = fusion.Stream(s).camera(r).origin, stream.camera(want).origin
    yes("a camera is where it was, by the file that keeps the moves", np.linalg.norm(was - true) > .35 and np.linalg.norm(now - true) < .05)
    kept = pathlib.Path(tmp) / "slid.json"
    kept.write_text(json.dumps({"attrs": places.Place(home.turn, home.move, drift=moves).fields()}))
    back, rows = places.load(str(kept)).drift, json.loads(kept.read_text())["attrs"]["frame_moves"]
    off = max(abs((np.interp(moves[:, 0], back[:, 0], back[:, i]) - moves[:, i]) * u).max() for i, u in ((1, 1), (2, 1), (3, 1), (4, 36 / np.pi)))
    yes(f"the record of the catalog says the same moves to 0.11 ft ({off:.2f}), in {len(rows)} rows for {len(moves)}", off < .11 and len(rows) <= len(moves))
    long = np.c_[np.arange(400.), np.random.default_rng(1).normal(0, 1, (400, 4))]
    yes("a wild drift comes down to 50 rows", len(places.Place(0, [0, 0, 0], drift=long).fields()["frame_moves"]) <= 50)
    # The same camera and moves are in shots.test.ts of the catalog's web page.
    kept.write_text(json.dumps(dict(frame_x=10, frame_y=20, frame_z=4, frame_rotation=0, frame_moves=[dict(second=10, x=1, y=2, z=.5, turn=90), dict(second=20, x=3)])))
    pl, T = places.load(str(kept)), np.eye(4)
    T[:3, 3] = 1, 1.5, -2
    for t, at, ahead in ((0, (1, 2, .5), (1, 0, 0)), (15, (2, 1, .25), (.5 ** .5, .5 ** .5, 0)), (99, (3, 0, 0), (0, 1, 0))):
        B = pl.bent(T, t) @ T
        yes(f"a camera of second {t} is where the 3D view has it", np.allclose(pl.points(B[:3, 3]), np.add((10 + ft, 20 + 2 * ft, 4 + 1.5 * ft), at)) and np.allclose(pl.ways(-B[:3, 2]), ahead))
    np.savez(pathlib.Path(tmp) / "bad.npz", th=0., t=home.move, drift=moves[::-1])
    refuses("a drift that runs backwards", lambda: places.load(str(pathlib.Path(tmp) / "bad.npz")))


    for name, far in (("a huge span", 1e6), ("a second that is no number", np.nan)):
        refuses(f"drift over {name}", lambda: drift.find([maps[0], maps[1], (far, *maps[2][1:])], c["p"], c["n"]))
    looks = drift.level_looks(good, "w-a")
    later = [(t, p + [0, .12 * (t > 30), 0]) for t, p in looks]
    j = drift.jumped(later)
    yes(f"a phone whose height jumps by 0.12 m at second 30: {j and np.round(j, 2)}", j is not None and abs(j[0] - 30) < 3 and abs(j[1] - .12) < .02)
    yes("one that does not", drift.jumped(looks) is None)
    y, side = float(np.median(looks[0][1][:, 1])), [p[:, 0] > np.median(p[:, 0]) for _, p in looks]
    steps = [(t, p + np.outer(k, [0, .12, 0])) for (t, p), k in zip(looks, side)]
    yes("a step in the floor is seen in one depth map, a jump in none", drift.both(steps, y, y + .12) and not drift.both(later, y, y + .12))


def in_feet(zip_, tmp, truth):
    """Places, and what is measured with them: against where things are true in a house whose corner a=0, b=0 is at x 10, y 20"""
    ft, tmp, s = places.FT, pathlib.Path(tmp), rc.Session(zip_)
    true = lambda q: np.array([10 + q[0] * ft, 20 - q[2] * ft, q[1] * ft])
    pl = places.Place(synth.YAW, 0, world="w-a")
    pl.move = np.array([10., 20, 0]) - pl.points(synth.ORIGIN)
    yes("a place puts the invented room where it is", all(abs(pl.points(synth.world(q)) - true(q)).max() < 1e-9 for q in ([1, 2, 3], [4, 0, .5])))
    yes("and back", abs(pl.back(pl.points([1, 2, 3])) - [1, 2, 3]).max() < 1e-9 and abs(pl.back_ways(pl.ways([0, .6, .8])) - [0, .6, .8]).max() < 1e-9)
    record = tmp / "record.json"
    record.write_text(json.dumps({"entities": [{"code": "CP-1", "attrs": {"session": "x", **pl.fields()}}]}))
    got = places.load(record, s)
    yes("the four numbers of the catalog say the same", abs(got.points([3, 1, -4]) - pl.points([3, 1, -4])).max() < 2e-3)
    # The same photo, place and pixel are in shots.test.ts of the catalog's web page, so that both mean the same by the four numbers.
    down, side = np.radians(20), np.radians(35)
    T = np.eye(4)
    T[:3, :3] = np.array([[np.cos(side), 0, np.sin(side)], [0, 1, 0], [-np.sin(side), 0, np.cos(side)]]) @ np.array([[1, 0, 0], [0, np.cos(down), np.sin(down)], [0, -np.sin(down), np.cos(down)]])
    T[:3, 3] = 1, 1.5, -2
    record.write_text(json.dumps(dict(frame_x=10, frame_y=20, frame_z=4, frame_rotation=30)))
    x, y, _ = rc.Camera([[300, 0, 209.5], [0, 300, 139.5], [0, 0, 1]], T, 400, 300).project(places.load(record).back([12, 32, 5]))
    yes(f"a point of the house is at the pixel where the 3D view has it ({x:.3f} {y:.3f})", abs(x - PIXEL[0]) < .001 and abs(y - PIXEL[1]) < .001)
    walk = tmp / "walk.npz"
    places.save(walk, pl, s, np.zeros((1, 3)), np.array([[0, 1., 0]]), np.zeros((1, 3), "u1"))
    by = ("--place", walk)

    view = lambda id, i: [round(float(v), 1) for v in s.stills[id].to_view(*truth[id]["px"][i])]
    window = next(k for k, v in truth.items() if v["what"] == "window")
    corners = [v for i in range(4) for v in view(window, i)]
    said = said_by("point", zip_, window, *corners, "--on", "y=20", *by)
    rows = [[float(v) for v in l.split()[2:5]] for l in said.splitlines()[2:]]
    a0, a1, y0, y1 = synth.WINDOW
    want = [true(q) for q in ((a0, y1, 0), (a1, y1, 0), (a1, y0, 0), (a0, y0, 0))]
    yes("point --on: the corners of the window on its wall", len(rows) == 4 and np.abs(np.array(rows) - want).max() < .03)
    yes("and how far apart they are", [round(float(m), 1) for m in re.findall(r"(\d+\.\d\d) ft(?!.*NEARER.*\d ft)", said)][:3] == [3.9, 3.3, 3.9])
    turned = places.Place(synth.YAW + np.radians(24), 0, world="w-a")     # the same house, drawn askew: that wall runs along neither axis
    turned.move = np.array([10., 20, 0]) - turned.points(synth.ORIGIN)
    askew = tmp / "askew.npz"
    places.save(askew, turned, s, np.zeros((1, 3)), np.array([[0, 1., 0]]), np.zeros((1, 3), "u1"))
    want, (ax, ay, _), (bx, by_, _) = turned.points([synth.world(q) for q in ((a0, y1, 0), (a1, y1, 0), (a1, y0, 0), (a0, y0, 0))]), *turned.points([synth.world((0, 0, 0)), synth.world((3, 0, 0))])
    for on in (f"{ax},{ay},{bx},{by_}", "depth"):
        said = said_by("point", zip_, window, *corners, "--on", on, "--place", askew)
        rows = [[float(v) for v in l.split()[2:5]] for l in said.splitlines() if re.match(r" *\d+\.\d +\d+\.\d ", l)]
        yes(f"point --on {on[:5]}: the same on a wall that runs askew", len(rows) == 4 and np.abs(np.array(rows) - want).max() < .06 and "THE DEPTH" not in "".join(said.splitlines()[-4:]).replace("FARTHER", ""))
    yes("and it says which way that wall runs", re.search(r"its wall runs (23|24|25)\.\d degrees", said) is not None)
    frame = min(truth, key=lambda k: truth[k]["what"] != "bed")
    top = s.stills[frame].to_view(*s.stills[frame].cam.project(synth.world((1.1, .55, 2.2)))[:2])
    yes("a plane that is not there is said to be wrong", "THE DEPTH IS" in said_by("point", zip_, frame, *top, "--on", "z=0", *by) and "THE DEPTH IS" not in said_by("point", zip_, frame, *top, "--on", f"z={.55 * ft}", *by))
    d = json.loads(said_by("point", zip_, frame, *top, *by))
    yes("point --place: the top of the bed, in feet", np.abs(np.array(d["position"]) - true((1.1, .55, 2.2))).max() < .08 and d["units"].startswith("feet") and abs(d["above_floor"] - .55 * ft) < .1 and d["normal"][2] > .98)
    d = json.loads(said_by("quad", zip_, window, *corners, *by))
    yes("quad --place", abs(d["width"] - 1.2 * ft) < .13 and abs(d["bottom_above_floor"] - .9 * ft) < .13 and abs(d["center"][1] - 20) < .05)
    beds = [k for k, v in truth.items() if v["what"] == "bed" and s.stills[k].world == "w-a"][:2]
    at = lambda id: [v for v in (id, *view(id, 7))]
    said = said_by("point", zip_, "--join", *at(beds[0]), *at(beds[1]), *by)
    p = [float(v) for v in re.search(r"the point: +(\S+) +(\S+) +(\S+)", said).groups()]
    yes("point --join: a corner of the bed out of two photos", np.abs(np.array(p) - true(synth.BED[1])).max() < .03 and said.count("misses it by 0.") == 2)
    yes("and how far the two sight lines miss each other", float(re.search(r"pass each other at (\S+) in", said)[1]) < .5)
    said = said_by("point", zip_, "--each", *at(beds[0]), window, *corners[:2], *at(beds[1]), *by)
    rows = [[float(v) for v in l.split()[3:6]] for l in said.splitlines()[2:]]
    yes("point --each: points of several photos in one start", len(rows) == 3 and np.abs(np.array(rows[1]) - true((a0, y1, 0))).max() < .1 and [l.split()[0] for l in said.splitlines()[2:]] == [beds[0], window, beds[1]])
    (tmp / "pts.txt").write_text(f"{' '.join(map(str, at(beds[0])))}\n{window} {corners[0]} {corners[1]}\n{' '.join(map(str, at(beds[1])))}\n")
    yes("and the same out of a file", said_by("point", zip_, "--each", tmp / "pts.txt", *by) == said)
    yes("an edge is said to be one, a flat place not", "SPREADS" in said and "SPREADS" not in said_by("point", zip_, frame, *top, *top, *by))
    third = at(beds[1])
    third[2] += 60
    said = said_by("point", zip_, "--join", *at(beds[0]), *third, *by)
    yes("and a pixel that is wrong shows as a miss", max(float(m) for m in re.findall(r"misses it by (\S+) in", said)) > .3)
    other = next(k for k, v in s.stills.items() if v.world == "w-b")
    yes("a photo of another world is refused", "not joined" in said_by("point", zip_, other, 100, 100, *by) and "not joined" in said_by("point", zip_, "--join", *at(beds[0]), other, 100, 100))
    walk2 = tmp / "own.npz"
    places.save(walk2, places.Place(0, np.zeros(3), "z", "w-a"), s, np.zeros((1, 3)), np.array([[0, 1., 0]]), np.zeros((1, 3), "u1"))
    yes("a walk that nothing holds in the house says so", "NOT those of the house" in said_by("point", zip_, frame, *top, "--place", walk2) and not places.record(places.load(walk2), ""))
    for what, a, names in (("half a pixel", ("point", zip_, frame, 3, 4, 5), "without its Y"), ("no plane", ("point", zip_, frame, 3, 4, "--on", "w=3"), "z=4"), ("a wall through one point", ("point", zip_, frame, 3, 4, "--on", "1,2,1,2"), "two points of the plan"), ("one photo to join", ("point", zip_, "--join", frame, 3, 4), "two photos"), ("no file of points", ("point", zip_, "--each", tmp / "none.txt"), "none.txt"), ("a photo without a pixel", ("point", zip_, frame), "ID X Y"), ("half a point of several", ("point", zip_, "--each", frame, 3, 4, frame, 5), "ID X Y"),
                           ("a record without a place", ("point", zip_, frame, 3, 4, "--place", pathlib.Path(__file__).with_name("none.json")), "none.json"), ("a file that is no place", ("point", zip_, frame, 3, 4, "--place", __file__), "is no place of a walk"),
                           ("a crop outside the photo", ("crop", zip_, tmp / "c.jpg", frame, 5000, 0, 6000, 9), "is no box"), ("half a crop", ("crop", zip_, tmp / "c.jpg", frame, 5), "ID X0 Y0 X1 Y1"), ("a picture that frames did not write", ("crop", zip_, tmp / "c.jpg", tmp / "t0001.000.jpg", 1, 2, 3, 4), "frames.json")):
        try:
            said = said_by(*a)
        except OSError as e:
            said = str(e)
        yes(f"{what}: {said.strip()[-110:]}", names in said and "\n" not in said.strip())

    x, y = np.mean([corners[::2], corners[1::2]], 1)
    said_by("crop", zip_, tmp / "one.jpg", window, x - 40, y - 40, x + 40, y + 40)
    im = Image.open(tmp / "one.jpg")
    c = np.asarray(im).astype(int)[im.height // 2, im.width // 2]
    yes("crop: the window, large enough to look at", max(im.size) >= 899 and c[2] > c[0] + 60)
    said_by("crop", zip_, tmp / "grid.jpg", window, x - 40, y - 40, x + 40, y + 40, "--grid")
    yes("with lines over it", ((np.asarray(Image.open(tmp / "grid.jpg")).astype(int) @ [1, 1, -2]) > 0).mean() > .01)
    yes("several go on one sheet", "two.jpg" in said_by("crop", zip_, tmp / "two.jpg", window, x - 40, y - 40, x + 40, y + 40, frame, 10, 10, 300, 200) and (tmp / "two.jpg").exists())

    many = [v for _ in range(7) for v in (window, x - 40, y - 40, x + 40, y + 40)]
    said = said_by("crop", zip_, tmp / "many.jpg", *many)
    yes("seven crops go on two sheets, none made small", "many-2.jpg" in said and all(max(Image.open(tmp / f).size) <= 2000 for f in ("many.jpg", "many-2.jpg")) and Image.open(tmp / "many.jpg").width >= 1800)

    q = (1.1, .55, 2.2)
    said = said_by("sees", zip_, tmp / "sees", *true(q), *by)
    rows = {l[:16].strip(): l for l in said.splitlines()[2:] if " ft " in l}
    yes("sees: photos of the bed show the middle of it, with nothing before it", sum(k in rows and "nothing before it" in rows[k] for k in beds) == 2)
    x, y = (float(v) for v in rows[beds[0]][16:].split()[:2])
    vx, vy = s.stills[beds[0]].to_view(*s.stills[beds[0]].cam.project(synth.world(q))[:2])
    yes("at its pixel", abs(x - vx) < 1 and abs(y - vy) < 1 and (tmp / "sees" / "sheet.jpg").exists())
    said = said_by("sees", zip_, tmp / "behind", *true((-1, .5, 2.2)), *by)
    yes("behind a wall something is before it", "SOMETHING IS" in said and "nothing before it" not in said)
    if "frames.jsonl" in s.names and any(n.startswith("video/") for n in s.names):
        yes("seconds of the video show it too", any(k.startswith("video") for k in rows))
        said_by("frames", zip_, tmp / "film", 17.0)
        m = json.loads((tmp / "film" / "frames.json").read_text())[0]
        t = measure.picture(s, m["file"])
        q = next(q for q in ((a, h, b) for h in (.0, .55, 1.2, 2.5) for a in np.arange(.3, 4, .3) for b in np.arange(.3, 5, .3)) if (v := measure.shows(t.cam, synth.world(q))) and abs(v[0] / t.cam.w - .5) < .2 and abs(v[1] / t.cam.h - .5) < .2)
        x, y = t.to_view(*t.cam.project(synth.world(q))[:2])
        said = said_by("point", zip_, m["file"], x, y, "--on", f"z={q[1] * ft}", *by)
        yes("point in a picture that frames wrote", np.abs(np.array([float(v) for v in said.splitlines()[2].split()[2:5]]) - true(q)).max() < .03)
        z = json.loads(said_by("point", zip_, m["file"], x, y, *by))
        yes("and by its depth", z.get("source") == "depth")


PIXEL = 97.335, 167.452
PARTS = {
    "zip": ("the zip", lambda f, tmp, truth: reads(f"{f}.zip", truth)),
    "commands": ("what somebody types", lambda f, tmp, truth: commands(f, tmp)),
    "walls": ("walls and openings", lambda f, tmp, truth: walls_of(f"{f}.zip", tmp)),
    "photos": ("photos and depth only", lambda f, tmp, truth: photos_only(f, truth)),
    "slid": ("a walk that slides away", lambda f, tmp, truth: slid(f, tmp)),
    "measure": ("in the feet of a house", lambda f, tmp, truth: in_feet(f"{f}.zip", tmp, truth)),
}

if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--keep", type=pathlib.Path)
    a.add_argument("part", nargs="*", metavar="PART", help=", ".join(PARTS))
    a = a.parse_args()
    if wrong := set(a.part) - set(PARTS):
        sys.exit(f"no part {', '.join(wrong)}; there are {', '.join(PARTS)}")
    with tempfile.TemporaryDirectory() as tmp:
        made = (a.keep or pathlib.Path(tmp) / "made") / "2030-01-01_100000-walk"
        if not made.with_name("truth.json").exists():
            shutil.rmtree(made, ignore_errors=True)
            made.with_name("truth.json").write_text(json.dumps(synth.main(str(made))))
        truth = json.loads(made.with_name("truth.json").read_text())
        for part in a.part or PARTS:
            print("==", PARTS[part][0])
            own = pathlib.Path(tmp) / part
            shutil.copytree(made, own / made.name)                          # some parts change it
            shutil.copy(f"{made}.zip", own)
            PARTS[part][1](own / made.name, str(own), truth)
    print("FAILED" if bad else "all ok", bad)
    sys.exit(bad > 0)
