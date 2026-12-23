"""Runs the reader on a synthetic session and compares with the known geometry: test_reader.py SESSION TRUTH.json"""
import json, sys
import numpy as np
import synth                    # the app's own generator: before the reader, whose folder has another synth.py
import roomcapture as rc

path, truth = sys.argv[1], json.load(open(sys.argv[2]))
s, bad = rc.Session(path), 0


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
    import tempfile, fusion
    from PIL import Image
    killed = "killed" in path
    print("the recording of every frame", "(cut off by a kill)" if killed else "")
    st = fusion.Stream(s)
    film, deep = [r for r in st.rows if r.get("video") is not None], [r for r in st.rows if r.get("depth")]
    yes(f"{len(st.rows)} rows, {len(film)} with video, {len(deep)} with depth", len(film) > (50 if killed else 127) and len(deep) > (35 if killed else 85) and len(st.rows) > 3.7 * len(film))
    yes("K is written once, not in every row", sum("K" in json.loads(l) for l in s.read("frames.jsonl").splitlines() if l.endswith(b"}")) == 1)
    z, conf = st.depth(deep[0])
    r0 = deep[0]
    true, _, kind = synth.render(st.camera(r0, 256, 192).K, st.fix(r0) @ np.array(r0["T"]), 256, 192, [synth.visitor(r0["t"])])
    yes("a depth map comes back as it was, not a number included", np.isnan(z[0, 0]) and np.nanmedian(abs(z - true)[conf == 2]) < .01 and set(np.unique(conf)) <= {0, 1, 2})
    from types import SimpleNamespace
    alone = fusion.Stream(SimpleNamespace(rows=s.rows, events=s.events, stills={}, names=s.names, read=s.read, json=getattr(s, "json", None)))
    yes("a pin corrects the path as photos do", np.allclose(alone.fix(r0), st.fix(r0), atol=2e-3) and not np.allclose(alone.fix(r0), np.eye(4), atol=2e-2))
    n = [len(list(fusion.stream_maps(s, "w-a", rate=k))) for k in (None, 5)]
    yes(f"half the maps on request ({n[1]} of {n[0]})", .4 < n[1] / n[0] < .6)
    times = fusion.video.times(s.url("video/000.mov"))
    here = np.array([r["pts"] for r in film if r["video"] == 0])
    inside = here[here <= times[-1]]
    yes(f"every picture has its row, to the microsecond ({len(times)} pictures)", len(times) == len(inside) and abs(times - inside).max() <= 1)
    if killed:
        yes(f"a kill costs at most 2.5 s of video ({(here[-1] - times[-1]) / 1e6:.1f} s)", here[-1] - times[-1] < 2.5e6)
    off = []
    for r, rgb in st.pictures(film[::13]):
        want = synth.render(np.array(r["K"], float), st.camera(r).T, *r["size"], [synth.visitor(r["t"])])[1]
        off.append(np.median(abs(rgb.astype(float) - want)))
    yes(f"pictures show what their own pose sees (colour off by {max(off or [99]):.1f})", len(off) >= (2 if killed else 6) and max(off) < 12)
    with tempfile.TemporaryDirectory() as d:
        made = fusion.save_frames(s, d, [17.0, 18.5])
        yes("frames: two upright files near the times asked for", len(made) == 2 and all(abs(m["t"] - m["asked"]) <= .26 and Image.open(m["file"]).size == (240, 320) for m in made))
    if not killed:
        for name in ("fused",):
            c = fusion.fuse(s, "w-a", say=lambda *_: None)
            p, n = (c["p"] - synth.ORIGIN) @ synth.M, c["n"] @ synth.M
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
    import fusion
    c = fusion.fuse(s, "w-a", say=lambda *_: None)
    yes(f"fuse works on photos alone ({len(c['p'])} points)", len(c["p"]) > 20000)
print("FAILED" if bad else "all ok", bad)
sys.exit(bad > 0)
