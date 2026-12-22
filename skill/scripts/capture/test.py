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
import video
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
            times = video.times(s.url("video/000.mov"))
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
    was, fusion.fuse, made = fusion.fuse, lambda *_, colours, **__: made.append(1) or {"p": np.zeros((1, 3)), "n": np.zeros((1, 3)), "maps": np.ones(1), **({"c": np.zeros((1, 3), "u1")} if colours else {})}, []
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
    had = ["c" in fusion.kept(s, say=len, colours=k) for k in (False, True, False)]
    yes("the colours are made when somebody asks for them, and stay", had == [False, True, True] and len(made) == 6)
    mine = pathlib.Path(tmp) / "mine"
    mine.write_text("mine")
    for f in kept.glob("*.lock"):
        f.unlink()
        f.symlink_to(mine)
    fusion.kept(s, say=len)
    yes("a lock that is a link is not opened", len(made) == 7 and mine.read_text() == "mine")
    there = kept.rename(pathlib.Path(tmp) / "elsewhere")
    shutil.rmtree(there)
    there.mkdir()
    kept.symlink_to(there)
    fusion.kept(s, say=len)
    yes("and nothing is kept in a folder that is a link", len(made) == 8 and not list(there.iterdir()))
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


def depth_of(path, out, streamed):
    """roomcapture.py depth on the two rooms"""
    run = subprocess.run([sys.executable, "-B", "-I", str(pathlib.Path(__file__).with_name("roomcapture.py")), "depth", str(path), str(out)], capture_output=True, text=True)
    yes("depth runs" + run.stderr[-300:], run.returncode == 0)
    if run.returncode:
        return
    d = json.loads((out / "depth.json").read_text())
    yes("every picture is there, and the overview is small enough to look at", {"overview.png", "raw.png", "above-1.png", "ceiling-1.png", "section-A.png", "section-B.png"} <= set(d["files"]) and max(Image.open(out / "overview.png").size) <= 2010)
    yes("and the words say the same", f"ceiling mostly {d['parts'][0]['ceiling_over_floor']:.2f} (8'" in (out / "depth.txt").read_text())
    s = rc.Session(str(path))
    frame, _, _ = walls.own(s, s.main_world(), say=len)
    q = np.random.default_rng(0).uniform(-3, 3, (5, 3))
    yes("it draws in the frame of the walls", np.abs((np.c_[frame.points(q) * walls.FT, np.ones(5)] @ np.array(d["plan_to_world"]).T)[:, :3] - q).max() < 1e-4)
    first = d["parts"][0]
    check("height of the ceiling", first["ceiling_over_floor"] * .3048, 2.5, .03)
    to = np.array(d["plan_to_world"])
    p = (to @ [7, 3, 0, 1])[:3]
    check("plan_to_world puts z 0 on the floor", p[1], synth.FLOOR, .02)
    if not streamed:
        return yes("what only the mesh shows is told apart", first["cover"]["ceiling"]["mesh"] > .5 and first["cover"]["floor"]["sure"] > .2)
    yes("the doorway parts the two rooms", len(d["parts"]) == 2 and not any(x["stairs"] for x in d["parts"]))
    yes("each has a section along and one across", all({s["along"] for s in x["sections"]} == {"x", "y"} for x in d["parts"]))
    check("free ground of the two, m2", sum(x["free_ground_square_ft"] for x in d["parts"]) * .3048 ** 2, 35, 6)
    yes("sure depth covers nearly all of the walls", all(x["cover"]["walls"]["sure"] > .75 for x in d["parts"]))
    panes = [h for x in d["parts"] for h in x["holes"] if h["covered_by"] == "only unsure depth" and h["in"] == "walls"]
    yes("the window is the place that only unsure depth shows", len(panes) == 1)
    for h in panes:
        check("its size, m2", h["square_ft"] * .3048 ** 2, .9, .3)          # 1.2 less its edge, where the wall beside it is sure
        check("its sill", h["above_floor"][0] * .3048, .9, .15)
        mid = (np.array([*h["middle"], 4.6, 1]) @ to.T)[:3]
        check("how far it is from where the window is", abs(((mid - synth.ORIGIN) @ synth.M)[2]), 0, .3)


def several_floors(tmp):
    """Things on floors of other heights: each is measured from the one under it, whatever else the walk saw."""
    grey, red = [150, 150, 150], [200, 60, 70]
    room = lambda a0, b0, a1, b1: [(a0, b0), (a1, b0), (a1, b1), (a0, b1)]
    bed, table = (synth.BED[0], synth.BED[1]), (synth.TABLE[0], synth.TABLE[1])
    U = [(0, 0), (4, 0), (4, 5), (0, 5), (0, 3.2), (2.3, 3.2), (2.3, 1.3), (0, 1.3)]          # an outline that goes around the bed
    walls_ = [((-.2, -4, -.2), (0, 2.5, 6), grey, 0), ((0, -4, -.2), (12, 2.5, 0), grey, 0)]
    upper, lower, landing = ((0, -.2, 0), (4, 0, 5), grey, 0), ((0, -3.1, 0), (12, -2.9, 6), grey, 0), ((4, -1.65, 0), (5.4, -1.45, 1.4), grey, 0)
    beside = ((4, -.4, 0), (12, -.18, 6), grey, 0)
    under, on_landing, next_to = ((1.0, -2.9, 1.5), (2.0, -2.3, 2.7)), ((4.4, -1.45, .3), (5.0, -.95, .8)), ((4.5, -.18, 2.0), (5.3, .42, 3.0))
    from_up, from_down = ((3.4, 1.45, 4.5), (1.1, .3, 2.3)), ((3.6, -1.45, 4.8), (1.5, -2.6, 2.1))
    storeys, step = [upper, lower, landing], [upper, beside]
    p_up, p_low, p_land, p_step = (0, room(0, 0, 4, 5)), (-2.9, room(0, 0, 12, 6)), (-1.45, room(4, 0, 5.4, 1.4)), (-.18, room(4, 0, 12, 6))
    #        what, solids, floors seen (height, outline), the thing, eye and target, the number of its floor, whether that is in doubt
    cases = [("one floor", [upper], [p_up], bed, from_up, None, False),
             ("a bed, a larger floor 2.9 m under it", storeys, [p_up, p_low], bed, from_up, 2, False),
             ("the same, its floor seen around it only", storeys, [(0, U), p_low], bed, from_up, 2, False),
             ("a box on the lower floor", storeys, [p_up, p_low], under, from_down, 1, False),
             ("a box on a landing", storeys, [p_up, p_low, p_land], on_landing, ((6.6, -.1, 3.0), (4.7, -1.2, .5)), 2, False),
             ("a landing that nothing calls a floor", storeys, [p_up, p_low, (*p_land, None)], on_landing, ((6.6, -.1, 3.0), (4.7, -1.2, .5)), None, True),
             ("a bed, a larger floor one step lower", step, [p_up, p_step], bed, from_up, 2, False),
             ("the same, the lower one said to go on under it", step, [p_up, (-.18, room(0, 0, 12, 6))], bed, from_up, 2, False),
             ("the same, and its own seen around it only", step, [(0, U), (-.18, room(0, 0, 12, 6))], bed, from_up, 2, True),
             ("a box on the lower side of a step", step, [p_up, p_step], next_to, ((7.6, 1.3, 4.8), (4.9, .1, 2.5)), 1, False)]
    W, H, w, h = 640, 480, 256, 192
    K = np.array([[470., 0, 319.5], [0, 470., 239.5], [0, 0, 1]])
    k = np.array([[188., 0, 127.5], [0, 188., 95.5], [0, 0, 1]])
    seen, was = {}, synth.SOLIDS
    for n, (what, solids, floors, thing, look, number, doubt) in enumerate(cases):
        print(what)
        to = pathlib.Path(tmp) / f"floors-{n}"
        (to / "stills").mkdir(parents=True)
        lo, hi = (np.array(x, float) for x in thing)
        synth.SOLIDS = [(np.array(a, float), np.array(b, float), c, q) for a, b, c, q in (*walls_, *solids, (lo, hi, red, 1))]
        T = synth.pose(*look, 0)
        Image.fromarray(np.clip(synth.render(K, T, W, H)[1], 0, 255).astype("u1")).save(to / "stills/0001.jpg")
        z = synth.render(k, T, w, h)[0]
        synth.SOLIDS = was
        bend = lambda ax: abs(np.roll(z, 1, ax) + np.roll(z, -1, ax) - 2 * z) > .08
        np.where(bend(0) | bend(1) | (z > 7), 0, 2).astype("u1").tofile(to / "stills/0001.conf")
        z = z * (1 + np.random.default_rng(1).normal(0, .003, z.shape))
        z.astype("<f4").tofile(to / "stills/0001.depth")
        (to / "stills/0001.json").write_text(json.dumps(dict(
            id="0001", kind="mark", t=1., world="w-a", placement_trusted=True, tracking=dict(state="normal"), turn_rps=0, upright_cw_deg=0,
            hit=dict(position=synth.world(((lo + hi) / 2 * [1, 0, 1]) + [0, hi[1], 0]).tolist(), distance=2.),
            photo=dict(file="stills/0001.jpg", width=W, height=H, source="highres", K=K.tolist(), T=T.tolist()),
            depth=dict(file="stills/0001.depth", confidence="stills/0001.conf", shape=[h, w], K=k.tolist(), T=T.tolist()))))
        rows = [(y, line, *(name or ["floor"]), (0, 1, 0)) for y, line, *name in floors]
        planes = [dict(id=f"p{i}", world="w-a", surface=name, center=synth.world((*line[0][:1], y, line[0][1])).tolist(), normal=[0, 1, 0],
                       boundary=[synth.world((a, y, b)).tolist() for a, b in line]) for i, (y, line, name, _) in enumerate(rows)]
        for i, (axis, line) in enumerate(((0, [(0, -3, 0), (0, 2.5, 0), (0, 2.5, 5), (0, -3, 5)]), (2, [(0, -3, 0), (12, -3, 0), (12, 2.5, 0), (0, 2.5, 0)]))):
            planes.append(dict(id=f"w{i}", world="w-a", surface="wall", center=synth.world(line[0]).tolist(), normal=(synth.M @ np.eye(3)[axis]).tolist(), boundary=[synth.world(q).tolist() for q in line]))
        (to / "planes.json").write_text(json.dumps(planes))
        (to / "session.json").write_text(json.dumps(dict(format=1, id=to.name, mode="walk", device="synthetic", os="0", worlds=[dict(index=0, id="w-a", t=0, reason="app_start")], files=[])))
        s = rc.Session(str(to))
        st = s.stills["0001"]
        x, y, _ = st.cam.project(synth.world([(a, b, c) for a in (lo[0], hi[0]) for b in (lo[1], hi[1]) for c in (lo[2], hi[2])]))
        r = st.measure_box(max(0, x.min() - 12), max(0, y.min() - 12), min(W, x.max() + 12), min(H, y.max() + 12))
        if "error" in r:
            yes(r["error"], False)
            continue
        if what.startswith("a landing"):
            yes(f"said: {r.get('floor_doubt')}", "landing" in r.get("floor_doubt", ""))
            continue
        got, want = sorted([r["width"], r["depth"]]), sorted((hi - lo)[[0, 2]])
        check("long side", got[1], want[1], .07)
        check("short side", got[0], want[0], .07)
        check("top above its floor", r["top_above_floor"], hi[1] - lo[1], .04)
        check("bottom above its floor", r["bottom_above_floor"], 0, .06)
        yes(f"stands on floor {r.get('floor')}", r["stands_on_floor"] and (r.get("floor") or {}).get("number") == number)
        yes(f"doubt: {r.get('floor_doubt')}", ("floor_doubt" in r) == doubt)
        x, y, _ = st.cam.project(synth.world([((lo + hi) / 2 * [1, 0, 1]) + [0, hi[1], 0]]))
        p = st.measure_point(x[0], y[0])
        if doubt:                                               # a point on its top says nothing of where the thing stands
            yes(f"a point on it: {p.get('floor_doubt')}", "0.18 m higher" in p.get("floor_doubt", ""))
        else:
            check("a point on it above its floor", p["above_floor"], hi[1] - lo[1], .03)
        seen[what] = r
    a, b = (seen.get(x[0]) for x in cases[:2])
    yes("another floor changes no number of what is on this one", a and b and all(abs(a[x] - b[x]) < 1e-9 for x in ("width", "depth", "height", "top_above_floor", "bottom_above_floor")))


def hard_floors(tmp):
    """Where the floor is not clear: what is said of it, by the phone's surfaces alone."""
    def said(name, level, pts, low, phone=1.4, stands=False):
        """level: (height, a0, b0, a1, b1, surface); the answer is a height over the floor and the doubt"""
        to = pathlib.Path(tmp) / f"hard-{name}"
        to.mkdir()
        row = lambda i, y, a0, b0, a1, b1, surface="floor": dict(id=f"p{i}", world="w-a", surface=surface, center=[a0, y, b0], normal=[0, 1, 0], boundary=[[a0, y, b0], [a1, y, b0], [a1, y, b1], [a0, y, b1]])
        (to / "planes.json").write_text(json.dumps([row(i, *x) for i, x in enumerate(level)]))
        (to / "session.json").write_text(json.dumps(dict(format=1, id="hard", mode="walk", device="synthetic", os="0", worlds=[dict(index=0, id="w-a", t=0, reason="app_start")], files=[])))
        y, more = rc.Session(str(to)).floor_under("w-a", np.array([[a, low, b] for a, b in pts], float), low, np.array([pts[0][0], phone, pts[0][1] + 1.]), stands)
        print(f"{name}: {low - y:.2f} m over floor {(more.get('floor') or {}).get('number')}, {more.get('floor_doubt')}")
        return y, more.get("floor_doubt", "")
    path, bed_far = (0., 0, 0, 5, 5), (-.45, 14, 0, 15, 1)
    y, doubt = said("drain", [path, bed_far], [(2, 2)], -.15)
    yes("a drain is under the path that it lies in, not over a bed 12 m off", y == 0 and "0.15 m lower than this floor, which was seen around it" in doubt)
    y, doubt = said("drain-beside", [path, bed_far], [(5.4, 2)], -.15)
    yes("also just beside the path", y == 0 and "0.4 m beside it" in doubt)
    y, doubt = said("drain-lowest", [path, (.5, 14, 0, 18, 3)], [(2, 2)], -.15)
    yes("also where it is lower than all floors", y == 0 and "lower than this floor" in doubt)
    y, doubt = said("storey", [path, (-2.7, 6.5, 0, 12, 5)], [(5.4, 2)], -2.5)
    yes("what is a storey lower stays over the lower floor", y == -2.7 and "nearest is 1.1 m away" in doubt)
    y, doubt = said("step", [(0., 0, 0, 6, 6), (.2, 6, 2, 7, 3)], [(6.5, 2.5)], 1.2)
    yes("over a small step it is said how much lower the ground is", y == .2 and "0.20 m lower" in doubt)
    y, doubt = said("deck", [(0., 0, 0, 6, 6), (.4, 6, 2, 9, 5)], [(7.5, 3.5)], 1.2)
    yes("over a large deck there is nothing to say", y == .4 and not doubt)
    y, doubt = said("on-step", [(0., 0, 0, 6, 6), (.2, 6, 2, 7, 3)], [(6.5, 2.5)], .21, stands=True)
    yes("nor of what stands on the step", y == .2 and not doubt)
    y, doubt = said("unnamed", [(0., 0, 0, 6, 6), (.2, 2, 2, 5, 5, None)], [(3, 3)], 1.2)
    yes("a step that nothing calls a floor", y == 0 and "0.20 m over this floor" in doubt)
    hall, flight = (0., 0, 0, 5, 5), [(.18 * n, 1 + .27 * n, 1, 1.27 + .27 * n, 2.3, None) for n in (1, 2, 4, 5, 7)]
    y, doubt = said("stairs", [hall, *flight], [(2.4, 1.5)], 1.9)
    yes("over stairs", y == 0 and "over stairs" in doubt and "0.90 m higher" in doubt)
    y, doubt = said("stairs-beside", [hall, *flight], [(4.4, 4)], 1.2)
    yes("not in the hall beside them", y == 0 and not doubt)
    y, doubt = said("stairs-named", [hall, *[(*x[:5], "floor") for x in flight]], [(2.5, 1.5)], 1.9)
    yes("a step that is called a floor", y > .7 and "one step of stairs" in doubt)
    y, doubt = said("furniture", [hall, (.45, 1, 1, 1.5, 1.5, None), (.75, 1.6, 1, 2.6, 2, None), (.9, 2, 3, 2.6, 4, None)], [(2, 1.5)], 1.2)
    yes("a stool, a table and a counter are no stairs", y == 0 and not doubt)


def stairwell(tmp):
    """Ten steps under a sloped ceiling that the phone is never sure of, with points in the air and a shiny floor that shows depth under it."""
    to = pathlib.Path(tmp) / "2030-01-02_100000-walk"
    to.mkdir()
    o, rise, run_, wide = .2, .18, .27, 1.
    top, long = 10 * rise, 1.2 + 10 * run_ + 1.2
    over = lambda a: 2.4 + np.clip(a - 1.2, 0, 10 * run_) * rise / run_                       # the ceiling over the lower floor
    rows = [((-o, -o, 0), (long + o, 0, wide), [99] * 3, 0), ((-o, 0, -o), (long + o, 6, 0), [99] * 3, 0), ((-o, 0, wide), (long + o, 6, wide + o), [99] * 3, 0),
            ((-o, 0, 0), (0, 6, wide), [99] * 3, 0), ((long, 0, 0), (long + o, 6, wide), [99] * 3, 0)]
    rows += [((1.2 + i * run_, 0, 0), (long, (i + 1) * rise, wide), [99] * 3, 0) for i in range(10)]
    rows += [((a, over(a + .015), 0), (a + .03, 7, wide), [99] * 3, 5) for a in np.arange(0, long, .03)]
    was, synth.SOLIDS = synth.SOLIDS, [(np.array(a, float), np.array(b, float), c, k) for a, b, c, k in rows]
    rng, lines, blocks, at = np.random.default_rng(5), [], [], 0
    k = np.array([[188., 0, 127.5], [0, 188., 95.5], [0, 0, 1]])
    for i in range(150):
        t = i / 10
        a = .6 + np.clip(t - 3, 0, 9) * (long - 1.2) / 9
        ground = np.ceil(np.clip((a - 1.2) / run_, 0, 10)) * rise
        eye = np.array([a, ground + 1.4, .5])
        T = synth.pose(eye, eye + [1, .9 * np.sin(1.7 * t), .5 * np.sin(t)] if i % 40 < 28 else eye + [-1, .5 * np.sin(1.7 * t), .3], 90)
        z, _, kind = synth.render(k, T, 256, 192)
        conf = np.where(kind == 5, 1, 2).astype("u1")
        p = rc.Camera(k, T, 256, 192).unproject(*np.meshgrid(np.arange(256), np.arange(192)), z)
        z = z * (1 + rng.normal(0, .003, z.shape))
        shiny = (abs(((p - synth.ORIGIN) @ synth.M)[..., 1]) < .01) & (i % 2 > 0)          # in every second map: the others are sure of the floor
        z[shiny] *= 1.4
        conf[shiny] = 1
        for _ in range(12):                                             # small things in the air, each time elsewhere
            v, u = rng.integers(0, 180), rng.integers(0, 240)
            z[v:v + 9, u:u + 9] *= rng.uniform(.4, .8)
            conf[v:v + 9, u:u + 9] = 0
        blocks.append(synth.pack(z, conf))
        lines.append({"t": t, "world": "w-a", "T": T.tolist(), "tracking": "normal", "depth": {"at": at, "bytes": len(blocks[-1])}, **({"K": k.tolist(), "size": [256, 192]} if not i else {})})
        at += len(blocks[-1])
    synth.SOLIDS = was
    (to / "depth.bin").write_bytes(b"".join(blocks))
    (to / "frames.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
    (to / "session.json").write_text(json.dumps(dict(format=1, id=to.name, mode="walk", device="synthetic", os="0", ended_t=15., worlds=[dict(index=0, id="w-a", t=0, reason="app_start")], files=[])))
    s = rc.Session(str(to))
    seen, plain = [], depthview.Cloud.ghosts

    def watched(cloud):
        gone = plain(cloud)
        seen.append(((cloud.p - synth.ORIGIN) @ synth.M, cloud.kind == depthview.UNSURE, gone))
        return gone
    depthview.Cloud.ghosts = watched
    try:
        c = depthview.run(s, str(to) + "-depth", say=lambda *_: None)
    finally:
        depthview.Cloud.ghosts = plain
    yes("stairs are known as stairs", [len(g.parts) for g in c.groups if g.stairs] == [1])
    stairs = next(g.parts[0] for g in c.groups if g.stairs)
    flight = stairs.g.stairs
    check("how far they rise", max(c.floor[b] for _, b in flight) - min(c.floor[a] for a, _ in flight), top, .25)
    q = (c.p - synth.ORIGIN) @ synth.M
    unsure = c.kind == depthview.UNSURE
    roof = unsure & (c.n[:, 1] < -.5)
    off = q[roof][:, 1] - over(q[roof][:, 0])
    yes(f"the sloped ceiling is there as unsure depth ({roof.sum()} points), and where it is ({100 * np.median(abs(off)):.1f} cm off)", roof.sum() > 3000 and np.median(abs(off)) < .03)
    ground = np.ceil(np.clip((q[:, 0] - 1.2) / run_, 0, 10)) * rise
    air = unsure & (q[:, 1] > ground + .25) & (q[:, 1] < over(q[:, 0]) - .15) & (q[:, 2] > .1) & (q[:, 2] < .9) & (q[:, 0] > .1) & (q[:, 0] < long - .1)
    yes(f"next to nothing hangs in the air ({air.sum()} points)", air.sum() < .03 * unsure.sum())
    b, mine, gone = seen[0]
    under, above = mine & (b[:, 1] < -.12), mine & (b[:, 1] > 2.3)
    yes(f"most of what a shiny floor shows under it goes ({(under & gone).sum()} of {under.sum()}; where the sure floor has gaps some stays)", under.sum() > 1000 and (under & gone).sum() > .5 * under.sum())
    yes(f"and none of the ceiling goes with it ({(above & gone).sum()} of {above.sum()})", not (above & gone).any())
    k = stairs.cover["ceiling"]
    yes(f"so the ceiling is said to be seen by unsure depth only ({100 * k['unsure']:.0f}%)", k["unsure"] > .6 and k["sure"] < .2)
    refuses("a world that is not there", lambda: depthview.run(s, str(to) + "-depth", "w-x"))
    sheet = np.array([[0, 0, 0], [1.3, 0, 0], [0, 0, 1.3]]), np.zeros((10_000, 3), int) + [0, 1, 2]
    huge = types.SimpleNamespace(s=types.SimpleNamespace(mesh=lambda: {"w": (*sheet, None)}), world="w")
    refuses("a mesh with more surface than a house", lambda: depthview.Cloud.mesh(huge))
    drawn = []
    wide = [types.SimpleNamespace(size=np.array([400., 300.]), draw=lambda ppm, text: drawn.append(ppm) or depthview.Image.new("RGB", (int(400 * ppm), int(300 * ppm)))) for _ in range(3)]
    depthview.overview(c, wide, [], [], "")
    yes("a place said to be huge is drawn no larger than the page", max(drawn) * 400 <= 2000)


def refuses(what, do):
    try:
        do()
    except (rc.Broken, ValueError, SystemExit) as e:
        return yes(f"{what}: refused ({e})", True)
    yes(f"{what}: refused", False)


def every_value(folder, tmp):
    """Every value of every JSON file in turn becomes something else. The reader may go on or refuse; it may not stumble."""
    to = pathlib.Path(tmp) / "small" / folder.name
    shutil.copytree(folder, to)
    for f in (to / "stills").iterdir():
        if f.stem != "0002":
            f.unlink()
    (to / "mesh.ply").unlink()
    for f in to.glob("*.jsonl"):
        rows = f.read_text().splitlines()
        some = [r for r in rows if '"still": "0002"' in r][:2] if f.stem == "events" else [r for r in rows if '"K"' in r or '"depth"' in r][:3] if f.stem == "frames" else rows[:2]
        f.write_text("\n".join(some) + "\n")
    first = json.loads((to / "frames.jsonl").read_text().splitlines()[0])
    (to / "pins.json").write_text(json.dumps([dict(id="p1", t=1.0, world="w-a", T=first["T"], T_refined=first["T"])]))

    def places(v, at=()):
        yield at
        if isinstance(v, (dict, list)):
            for k in v if isinstance(v, dict) else range(min(len(v), 2)):
                yield from places(v[k], (*at, k))

    def put(v, at, new):
        if not at:
            return new
        v = v.copy()
        v[at[0]] = put(v[at[0]], at[1:], new)
        return v
    tried, refused, stumbled = 0, 0, set()
    for f in sorted(to.rglob("*.json*")):
        was = f.read_text()
        lines = f.suffix == ".jsonl"
        doc = [json.loads(x) for x in was.splitlines()] if lines else json.loads(was)
        for at in places(doc):
            if lines and not at:
                continue
            for new in (None, True, -1, 0.5, 10 ** 30, float("nan"), float("inf"), "", "a\"\n/../b", [], {}, [[]]):
                v = put(doc, at, new)
                f.write_text("\n".join(map(json.dumps, v)) if lines else json.dumps(v))
                tried += 1
                try:
                    s = rc.Session(str(to))
                    s.marks(), s.floor("w-a"), s.main_world(), rc.convention_error(s)
                    st = fusion.Stream(s)
                    for r in st.rows:
                        st.depth(r), st.camera(r)
                except rc.Broken:
                    refused += 1
                except Exception as e:
                    stumbled.add(f"{f.name} {'.'.join(str(k) for k in at)} = {new!r}: {type(e).__name__} {e}"[:150])
        f.write_text(was)
    yes(f"{tried} values changed one at a time: {refused} refused, the rest of no matter, {len(stumbled)} stumbled over", refused > tried / 2 and not stumbled)
    for x in sorted(stumbled)[:20]:
        print("      ", x)


def hostile(folder, tmp):
    """Captures that the app would not write."""
    def changed(name, edit):
        """a copy of the photos' part with one file changed"""
        to = pathlib.Path(tmp) / "changed" / folder.name
        shutil.rmtree(to.parent, ignore_errors=True)
        shutil.copytree(folder, to)
        row = json.loads((to / name).read_text())
        edit(row)
        (to / name).write_text(json.dumps(row))
        return rc.Session(str(to))
    for id in ("../../out", "/tmp/out", "a b", "", "0001\n", 7):
        refuses(f"id {id!r}", lambda: changed("stills/0001.json", lambda r: r.update(id=id)))
    for name in ("../../secret", "/etc/hosts", "-i", "http://example.com/x"):
        refuses(f"photo {name!r}", lambda: changed("stills/0001.json", lambda r: r["photo"].update(file=name)))
        refuses(f"depth {name!r}", lambda: changed("stills/0001.json", lambda r: r["depth"].update(file=name)).stills["0001"].grid())
    refuses("depth of 40000 x 40000", lambda: changed("stills/0001.json", lambda r: r["depth"].update(shape=[40000, 40000])).stills["0001"].grid())
    refuses("depth of 300000 x 300000 without confidence", lambda: changed("stills/0001.json", lambda r: (r["depth"].update(shape=[300000, 300000]), r["depth"].pop("confidence"))))
    s = changed("stills/0001.json", lambda r: (r["depth"].update(shape=[6000, 6000]), r["depth"].pop("confidence")))
    s._read = lambda n: yes(f"{n} is not read before its size is checked", False)
    refuses("depth of 6000 x 6000 without confidence", lambda: s.stills["0001"].depth())
    refuses("a photo of 100 million pixels", lambda: changed("stills/0001.json", lambda r: r["photo"].update(width=10000, height=10000)))
    refuses("a photo that is a strip", lambda: changed("stills/0001.json", lambda r: r["photo"].update(width=20000, height=16)))
    refuses("depth that is a strip", lambda: changed("stills/0001.json", lambda r: r["depth"].update(shape=[8, 6000])))
    for size in ((20000, 16), (16, 20000), (1, 3000), (6000, 1)):
        rc.write_sheets(tmp, [(Image.new("RGB", size), "a strip")])
        yes(f"a sheet of one picture of {size[0]} x {size[1]} ends, and stays small", max(Image.open(f"{tmp}/sheet.jpg").size) <= 2030)
    refuses("a photo turned by 45", lambda: changed("stills/0001.json", lambda r: r.update(upright_cw_deg=45)))

    far = changed("stills/0001.json", lambda r: r.update(t=999999.0))
    yes("a photo a million seconds after the others: the path has a line for each second with a record, not for all between", len(list(rc.camera_path(far, [], None))) < 1000)

    # A photo whose camera is no number: the phone writes that. It is left out, and only it.
    eye, dark = np.eye(4).tolist(), np.zeros((4, 4)).tolist()
    rest = {p.stem for p in (folder / "stills").glob("*.json")} - {"0001"}
    for what, at, key, new in (("lens of nan, as the phone writes it", "photo", "K", [["nan", 0, "nan"], [0, "nan", "nan"], [0, 0, 1]]), ("lens of zeros", "photo", "K", np.zeros((3, 3)).tolist()),
                               ("place that is nan", "photo", "T", [[*r[:3], float("nan")] for r in eye]), ("place without end", "photo", "T", [[*r[:3], float("inf")] for r in eye]), ("turn of zeros", "photo", "T", dark),
                               ("place put right to nan", "photo", "T_refined", [[*r[:3], float("nan")] for r in eye]), ("depth turned by zeros", "depth", "T", dark), ("depth without a lens", "depth", "K", None),
                               ("aim that is nan", "hit", "position", ["nan"] * 3), ("check that is nan", "check", "world", ["nan"] * 3)):
        s = changed("stills/0001.json", lambda r: r.setdefault(at, dict(arkit_px=["nan"] * 2)).update({key: new}))
        yes(f"{what}: that photo is left out, and it is said", set(s.stills) == rest and any("photo 0001 is left out" in p for p in s.problems) and "left out" in s.marks()[0]["problem"] and s.floor("w-a") is not None)
    refuses("a photo outside, beside a good camera", lambda: changed("stills/0001.json", lambda r: r["photo"].update(file="../../secret")))
    changed("stills/0001.json", lambda r: None)
    to = pathlib.Path(tmp) / "changed" / folder.name
    rows = [json.loads(x) for x in (to / "events.jsonl").read_text().splitlines()]
    next(r for r in rows if r["type"] == "press")["hit"]["position"] = ["nan"] * 3
    (to / "events.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    s = rc.Session(str(to))
    yes("a tap whose aim is nan stays a tap, with the aim that its photo has", len(s.marks()) == sum(r["type"] == "press" for r in rows) and s.marks()[0]["hit"] == s.stills["0001"].row["hit"] and set(s.stills) == rest | {"0001"})

    path, secret = pathlib.Path(tmp) / "bad.zip", pathlib.Path(tmp) / "secret"
    secret.write_text("x")
    shutil.copy(f"{folder}.zip", path)
    with zipfile.ZipFile(path, "a") as z:
        z.writestr(f"{folder.name}/../../evil.json", "{}")
        z.writestr("/evil.json", "{}")
        link = zipfile.ZipInfo(f"{folder.name}/stills/9999.json")
        link.external_attr = 0o120777 << 16
        z.writestr(link, str(secret))
    s = rc.Session(str(path))
    yes("paths out of the zip and links in it are left out, and said", not any("evil" in n or "9999" in n for n in s.names) and sum("left out" in p for p in s.problems) == 3)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(folder.rglob("*.json*")):
            z.write(f, f"{folder.name}/{f.relative_to(folder)}")
        z.writestr(f"{folder.name}/mesh.ply", bytes(50_000_000))
    with zipfile.ZipFile(path) as z:
        yes("a file packed by somebody else is read", len(rc.unpack(z, z.getinfo(f"{folder.name}/mesh.ply"))) == 50_000_000)
        for said in (1000, 60_000_000):
            m = z.getinfo(f"{folder.name}/mesh.ply")
            m.file_size = said
            refuses(f"50 MB that are said to be {said}", lambda: rc.unpack(z, m))
        rc.WHOLE, was = 1_000_000, rc.WHOLE
        m.file_size = 50_000_000
        refuses("more than is ever read at once", lambda: rc.unpack(z, m))
        rc.WHOLE = was
    for how, what in ((zipfile.ZIP_BZIP2, "bzip2"), (zipfile.ZIP_LZMA, "LZMA")):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("a/session.json", b"{}" + bytes(5_000_000), how)
        refuses(f"a file packed with {what}", lambda: rc.Session(str(path)))
    (folder / "stills/9999.depth").symlink_to(secret)
    s = rc.Session(str(folder))
    refuses("a link in the folder", lambda: s.read("stills/9999.depth"))
    refuses("a file that was not listed", lambda: s.read("../secret"))
    (folder / "stills/9999.depth").unlink()

    good = synth.pack(np.full((192, 256), 2.0), np.full((192, 256), 2, "u1"))
    yes("a good depth block", np.allclose(fusion.unpack_depth(good)[0], 2))
    head = lambda w, h, body: b"RCD1" + np.array([w, h], "<u2").tobytes() + np.array([len(body)], "<u4").tobytes() + body
    refuses("a depth block of 60000 x 60000", lambda: fusion.unpack_depth(head(60000, 60000, good[12:])))
    refuses("a depth block that unpacks to 300 MB", lambda: fusion.unpack_depth(head(256, 192, zlib.compress(bytes(300_000_000)))))
    refuses("a depth block that is too short", lambda: fusion.unpack_depth(head(256, 192, zlib.compress(bytes(1000)))))
    refuses("a depth block that is cut off", lambda: fusion.unpack_depth(good[:-20]))
    for id in ('w"\nfeet = 3', "w\n[[distance]]", "w" * 100, None, 5):
        refuses(f"session id {str(id)[:20]!r}", lambda: changed("session.json", lambda r: r.update(id=id)))
    s = changed("session.json", lambda r: r.update(worlds=[{"index": 0, "id": "w-a", "t": 0, "reason": "app_start"}]))
    s.info["id"] = 'a"\n[[distance]]\nfeet = 3 \\ \x01'                 # even if an id got past the check
    face = lambda n, looks, at: dict(name=n, looks=looks, at=at, along=[0., 9.], square_feet=70.)
    toml = walls.rows_of([face("x1", "+x", 0.), face("x2", "-x", 10.)], {"x1": "W", "x2": 'E"'}, 1., s.info["id"])
    got = tomllib.loads(toml)["distance"]
    yes("what a capture says stays one string in distances.toml", len(got) == 1 and got[0]["to"] == 'E"' and got[0]["why"].endswith(s.info["id"]) and got[0]["feet"] == 10)
    cloud = pathlib.Path(tmp) / "cloud"
    cloud.mkdir()
    for what, p in (("that reaches over 300 m", [[0, 0, 0], [300, 0, 0]]), ("with a point that is no number", [[0, 0, 0], [np.nan, 0, 0]]), ("with a point without end", [[0, 0, 0], [np.inf, 0, 0]])):
        bad = {"p": np.array(p, "f4"), "n": np.array(p, "f4"), "c": np.zeros((2, 3), "u1"), "maps": np.ones(2, "<u2")}
        was, fusion.fuse = fusion.fuse, lambda *_, **__: bad
        fusion.kept(s, "w-a", say=len)                                 # fuse itself refuses it: this is somebody who writes to the folder
        refuses(f"a cloud {what}, kept from before", lambda: fusion.kept(s, "w-a", say=len))
        fusion.fuse = was
        refuses(f"a cloud {what}, fresh", lambda: checked.place(bad["p"]))
        refuses(f"a cloud {what}, looked at by a process beside this one", lambda: list(fusion.each(checked.place, [bad["p"]] * 3, fusion.processes(2))))
        shutil.rmtree(os.path.splitext(s.path)[0] + ".cache")
    walls.picture([], [], [], np.array([[0, 0, 1.5], [190, 190, 1.5]]), cloud / "large.png", scale=1000)
    yes("a picture of a large place stays small", np.prod(Image.open(cloud / "large.png").size) < 45e6)
    s = changed("stills/0001.json", lambda r: None)
    s.phrases[0]["words"] = checked.read(checked.PHRASE, dict(t0=0, t1=1, text="", words=[dict(t0=s.phrases[0]["t0"], t1=9, w="\x1b[2Jred\u202e\n")]), "words")["words"]
    yes("no control signs in what is printed", all(m["speech"].isprintable() for m in s.marks()))
    every_value(folder, tmp)
    st = fusion.Stream(rc.Session(f"{folder}.zip"))
    yes("ffmpeg gets a full path", st.s.url("depth.bin").startswith("subfile,,") and ",,:file:/" in st.s.url("depth.bin"))
    refuses("a video by a path for a number", lambda: st.video_file("../../x"))
    refuses("a depth block before the start of the file", lambda: st.s.part("depth.bin", -100, 50))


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
    heads = [call("fuse", zip_, tmp / "new" / "c.ply", *words)[0] or (tmp / "new" / "c.ply").read_bytes()[:400] for words in (("stills", "w-a"), ("w-a", "color", "stills"))]
    yes("fuse with its words in any order, and colours only when asked", [h and b"uchar red" in h for h in heads] == [False, True] and (tmp / "new" / "c.ply").stat().st_size > 1e6)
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
    yes("path: without times, every second that has a record, gaps in a line each, with all its photos", code == 0 and "no record" in said and "no pose" not in said and all(f"photo {i}" in said for i in s.stills))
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
    most, fusion.WRITTEN = fusion.WRITTEN, 10                            # what is written out has a limit, over all its stretches
    try:
        refuses("more surface than a house, written out in stretches", lambda: fusion.put_together(list(fusion.stream_maps(rc.Session(zip_), "w-a")), fusion.VOXEL, True))
    finally:
        fusion.WRITTEN = most
    import needs
    box = tmp / "box"                                                    # a computer of 16 GB, of which a container may use 6 and 4 processors
    for name, words in (("proc/self/cgroup", "0::/pod\n"), ("proc/meminfo", "MemAvailable:   12000000 kB\n"), ("sys/fs/cgroup/pod/memory.max", "6000000000\n"),
                        ("sys/fs/cgroup/pod/memory.current", "2000000000\n"), ("sys/fs/cgroup/pod/memory.stat", "anon 1\ninactive_file 500000000\n"), ("sys/fs/cgroup/pod/cpu.max", "400000 100000\n")):
        (box / name).parent.mkdir(parents=True, exist_ok=True)
        (box / name).write_text(words)
    yes("in a container its limits count, not the computer's", needs.memory(box) == min(4500000000, os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")) and needs.cores(box) == min(4, needs.cores(tmp / "none")))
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


def photos_and_mesh(folder, tmp):
    for name in ("frames.jsonl", "depth.bin"):
        os.remove(folder / name)
    depth_of(folder, pathlib.Path(tmp) / "depth-old", False)


def open_door():
    """A door that stands open before a wall is no second wall: a room of 4 x 3 m of which its wall x=0 was seen beside and over the door, and not the wall opposite"""
    rng, p, n = np.random.default_rng(3), [], []

    def patch(k, at, sign, along, up, askew=0.):
        m = int((along[1] - along[0]) * (up[1] - up[0]) * 6000)
        q = np.zeros((m, 3))
        q[:, 1 - k], q[:, 2] = rng.uniform(*along, m), rng.uniform(*up, m)
        q[:, k] = at + askew * (q[:, 1 - k] - along[0]) + rng.normal(0, .003, m)
        p.append(q)
        n.append(np.tile(np.eye(3)[k] * sign, (m, 1)))
    patch(0, 0, 1, (.2, .6), (0, 2.5))
    patch(0, 0, 1, (.6, 1.5), (2.05, 2.5))
    patch(0, .13, 1, (.6, 1.5), (.02, 2.03), .03)
    patch(1, 0, 1, (.3, 3.5), (0, 2.5))
    patch(1, 3, -1, (.3, 3.5), (0, 2.5))
    found = walls.faces(np.concatenate(p), np.concatenate(n), 2.5)
    ft = walls.FT
    side = lambda axis, value, sign, lo, hi, spec: types.SimpleNamespace(axis=axis, value=value, side=sign, lo=lo, hi=hi, spec=spec)
    edges = [side("x", 10, 1, 20, 20 + 3 * ft, "W"), side("x", 10 + 4 * ft, -1, 20, 20 + 3 * ft, "E"), side("y", 20, 1, 10, 10 + 4 * ft, "S"), side("y", 20 + 3 * ft, -1, 10, 10 + 4 * ft, "N")]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        q, move, _ = walls.place(found, edges, "main", None, (0, 0), 0, 2.5)
    walls.before(found, 2.5)
    check("an open door does not move the walk, ft", move[0], 10, .03)
    check("nor the other way, ft", move[1], 20, .03)
    yes("what rests on one wall is said to be unsure", "UNSURE ALONG x: it rests on one wall, W" in out.getvalue() and "ALONG y" not in out.getvalue())
    doors = [f for f in found if "before" in f]
    yes("and the door is said to stand before the wall", len(doors) == 1 and abs(doors[0]["at"] - .143) < .01 and abs(doors[0]["before"]["at"]) < .01)
    for f in found:
        f["seen"] = f["through"] = f["blind"] = np.zeros(f["grid"].shape, int)                       # nobody looked through them
    rows, _ = walls.report(found, np.concatenate(p), np.concatenate(n), [])
    yes("and measures nothing", len(rows) == 4 and all("before" not in a and "before" not in b for a, b, *_ in walls.pairs(rows, {})))


def tank():
    """A line laid on a round tank is said to be one, a wall seen a degree or two askew is not, and the tank measures nothing"""
    rng, m = np.random.default_rng(4), 60_000
    y, turn = rng.uniform(0, 4, m), np.radians(rng.normal(0, 1.5, m))
    wall = np.c_[rng.normal(0, .004, m), y, rng.uniform(0, 2.5, m)], np.c_[np.cos(turn), np.sin(turn), np.zeros(m)]
    a = np.pi + rng.uniform(-1, 1, m)
    ways = np.c_[np.cos(a + turn), np.sin(a + turn), np.zeros(m)]
    round_ = np.c_[4 + .9 * np.cos(a) + rng.normal(0, .004, m), 2 + .9 * np.sin(a), rng.uniform(0, 2.5, m)], ways
    found = [f for f in walls.faces(*(np.concatenate(x) for x in zip(wall, round_)), 2.5) if f["axis"] == 0]
    curved = [f for f in found if "not_flat" in f]
    yes("only the tank is said not to be flat", bool(curved) and all(f["sign"] == -1 for f in curved) and any("not_flat" not in f and f["sign"] == 1 for f in found))
    for f in found:
        f["seen"] = f["through"] = f["blind"] = np.zeros(f["grid"].shape, int)
    rows, _ = walls.report(found, *(np.concatenate(x) for x in zip(wall, round_)), [])
    yes("and no distance goes to it", not walls.pairs(rows, {}))


def steady():
    """One point less, or another order, does not turn the walls of a walk"""
    rng, m, turn = np.random.default_rng(5), 400_000, np.radians(23)
    k, u, w = rng.integers(0, 4, m), rng.uniform(0, 4, m), rng.normal(0, .02, m)
    out = np.array([[1, 0], [0, 1], [-1, 0], [0, -1]])[k]                 # four walls round a room, seen with a turn that is off by a degree or two
    flat = out * (2 + w)[:, None] + out[:, ::-1] * (u - 2)[:, None]
    a = turn + np.radians(rng.normal(0, 1.5, m))
    spin = lambda v: np.stack([v[:, 0] * np.cos(a) - v[:, 1] * np.sin(a), v[:, 0] * np.sin(a) + v[:, 1] * np.cos(a)], 1)
    p, n = spin(flat), spin(out.astype(float))
    p, n = np.c_[p[:, 0], rng.uniform(0, 2, m), -p[:, 1]].astype("f4"), np.c_[n[:, 0], np.zeros(m), -n[:, 1]].astype("f4")
    first = np.degrees(walls.heading(p, n))
    check("the turn of the walls, degrees", first, 23, .6)
    others = [np.degrees(walls.heading(p[i], n[i])) for i in (np.arange(1, m), np.delete(np.arange(m), np.argmin(p[:, 0])), rng.permutation(m))]
    check("and it stays with one point less and in another order", max(abs(v - first) for v in others), 0, .002)


def surface_of(zip_, truth):
    """quad lays its corners on the surface that the depth shows there, at any angle, whatever planes the phone knew, and says when it cannot"""
    s = rc.Session(zip_)
    st = next(s.stills[k] for k, v in truth.items() if v["what"] == "window")
    corners = list(zip(*(v.tolist() for v in st.to_view(*np.array(truth[st.id]["px"]).T))))
    ahead = st.cam.ray(st.cam.w / 2, st.cam.h / 2) * [1, 0, 1]
    near = rc.Plane(-ahead, 0, "wall", "arkit", st.cam.origin + .5 * ahead + np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]]))
    s._planes[st.world] = [near]
    check("quad: a nearer plane that the phone knew is not taken for the wall", st.measure_quad(corners).get("width"), 1.2, .04)
    d = st.measure_quad([corners[0], corners[1], (corners[2][0] + 150, corners[2][1]), corners[3]])
    yes("a corner that is wrong is said", "a corner is wrong" in d.get("doubt", ""))

    x, y = st.to_stored(*np.meshgrid(np.arange(0, st.vw * st.scale, 8), np.arange(0, st.vh * st.scale, 8)))
    o = st.cam.origin
    rays = st.cam.unproject(x, y, 1.) - o
    rays /= np.linalg.norm(rays, axis=-1, keepdims=True)
    side = np.cross(ahead / np.linalg.norm(ahead), rc.UP)
    for turn, lean in ((0, 0), (24, 0), (-50, 0), (10, 30), (0, 60)):
        a, b = np.radians(turn), np.radians(lean)
        along = np.cos(a) * side + np.sin(a) * ahead / np.linalg.norm(ahead)
        up = np.cos(b) * rc.UP + np.sin(b) * np.cross(rc.UP, along)
        n = np.cross(along, up)
        mid = o + 2 * st.cam.ray(st.cam.w / 2, st.cam.h / 2)
        far = ((mid - o) @ n / (rays @ n))[..., None]
        rng = np.random.default_rng(1)
        p = np.where((far > 0) & (far < 6), o + far * rays * (1 + rng.normal(0, .003, far.shape)), np.nan)
        st._grid = p, np.where(np.isfinite(p), n + rng.normal(0, .05, p.shape), np.nan)
        q = [mid + u * .3 * along + v * .4 * up for u, v in ((-1, 1), (1, 1), (1, -1), (-1, -1))]
        d = st.measure_quad(list(zip(*st.to_view(*st.cam.project(np.array(q))[:2]))))
        yes(f"a surface turned by {turn} and leaning by {lean} degrees: {d.get('width', 0):.3f} x {d.get('height', 0):.3f}", abs(d.get("width", 0) - .6) < .02 and abs(d.get("height", 0) - .8) < .02 and "doubt" not in d)
    yes("two equal corners are an answer, not a stop", "same pixel" in st.measure_quad([corners[0], corners[0], *corners[2:]])["error"])
    v, f, _ = s.mesh()[st.world]
    p, rng, off = v[f], np.random.default_rng(2), []
    for d in [st.cam.ray(*q) for q in rng.uniform(0, [st.cam.w, st.cam.h], (60, 2))] + [rc.unit(q) for q in rng.normal(size=(60, 3))]:
        k = np.linalg.solve(np.stack([p[:, 0] - p[:, 1], p[:, 0] - p[:, 2], np.broadcast_to(d, (len(p), 3))], -1) + 1e-15 * np.eye(3), (p[:, 0] - o)[..., None])[..., 0]
        k = k[(k[:, 0] >= 0) & (k[:, 1] >= 0) & (k[:, 0] + k[:, 1] <= 1) & (k[:, 2] > .05), 2]
        got = s.mesh_hit(st.world, o, d)
        off.append(0 if got is None and not len(k) else 9 if got is None or not len(k) else abs(got["distance"] - k.min()))
    rays = [st.cam.ray(*q) for q in rng.uniform([0, 0], [st.cam.w / 2, st.cam.h / 2], (60, 2))]
    some = s.mesh_near(st.world, o, rays)
    all_, few = ([(s.mesh_hit(st.world, o, d, k) or dict(distance=0))["distance"] for d in rays] for k in (None, some))
    yes(f"and the same among the {len(some)} of {len(f)} triangles around them", all_ == few and len(some) < len(f))
    yes(f"the mesh is hit where all of its triangles say, to {max(off):.6f} m", max(off) < 1e-4)
    st._grid, s.mesh_hit = tuple(np.full((2, 2, 3), np.nan) for _ in range(2)), lambda *_: None
    yes("without depth it gives no size", "error" in st.measure_quad(corners))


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
    "walls": ("walls and openings", lambda f, tmp, truth: (walls_of(f"{f}.zip", tmp), open_door(), tank(), steady())),
    "door": ("a door that stands open, a round tank", lambda f, tmp, truth: (open_door(), tank(), steady())),
    "depth": ("what the depth shows", lambda f, tmp, truth: depth_of(f"{f}.zip", pathlib.Path(tmp) / "depth", True)),
    "stairs": ("the depth over stairs", lambda f, tmp, truth: stairwell(tmp)),
    "floors": ("several floors", lambda f, tmp, truth: (several_floors(tmp), hard_floors(tmp))),
    "hostile": ("captures that somebody has tampered with", lambda f, tmp, truth: hostile(f, tmp)),
    "photos": ("photos and depth only", lambda f, tmp, truth: photos_only(f, truth)),
    "slid": ("a walk that slides away", lambda f, tmp, truth: slid(f, tmp)),
    "measure": ("in the feet of a house", lambda f, tmp, truth: (surface_of(f"{f}.zip", truth), in_feet(f"{f}.zip", tmp, truth))),
    "mesh": ("photos' depth and the mesh", lambda f, tmp, truth: photos_and_mesh(f, tmp)),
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
        for part in a.part or [p for p in PARTS if p != "door"]:
            print("==", PARTS[part][0])
            own = pathlib.Path(tmp) / part
            shutil.copytree(made, own / made.name)                          # some parts change it
            shutil.copy(f"{made}.zip", own)
            PARTS[part][1](own / made.name, str(own), truth)
    print("FAILED" if bad else "all ok", bad)
    sys.exit(bad > 0)
