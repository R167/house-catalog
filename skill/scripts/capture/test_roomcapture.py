"""roomcapture.py: opening a capture, its photos, sizes in them, the phone's mesh, the floor under a thing, and what somebody types."""
import argparse
import json
import stat
import zipfile

import numpy as np
import pytest
from PIL import Image

import checked
import fusion
import made
import measure
import roomcapture as rc
from checked import Broken

NAN = float("nan")


# ---- cameras

def test_a_camera_by_hand():
    """At the origin, looking along -z: right of the centre is +x, below it is -y"""
    c = rc.Camera([[100, 0, 50], [0, 100, 40], [0, 0, 1]], np.eye(4), 101, 81)
    assert np.allclose(c.unproject(150, 140, 2.), [2, -2, -2])
    assert np.allclose(c.project([2, -2, -2]), (150, 140, 2))
    assert np.isnan(c.project([0, 0, 1])).all()


@pytest.mark.parametrize("hold, corner", [(0, (0, 0)), (90, (299, 0)), (180, (399, 299)), (270, (0, 399))])
def test_the_first_pixel_as_stored_in_the_upright_picture(hold, corner):
    t = made.capture(made.still(hold=hold)).stills["0001"]
    assert np.allclose(t.to_view(0, 0), corner) and np.allclose(t.to_stored(*t.to_view(30, 20)), (30, 20))


@pytest.mark.parametrize("hold", [0, 90, 180, 270])
def test_the_upright_picture_shows_a_thing_at_its_pixel(hold):
    """a red square up on the left in the room, and a large photo that is made smaller"""
    size, K = (2000, 1500), [[1500., 0, 999.5], [0, 1500., 749.5], [0, 0, 1]]
    T, p = made.look((0, 1.5, 0), (0, 1.5, -2), hold), [-.4, 1.9, -2]
    x, y, _ = rc.Camera(K, T, *size).project(p)
    im = np.full((1500, 2000, 3), 200, "u1")
    im[int(y) - 60:int(y) + 60, int(x) - 60:int(x) + 60] = 220, 20, 20
    t = made.capture(made.still(T=T, hold=hold, size=size, K=K, picture=im)).stills["0001"]
    view = np.asarray(t.view()).astype(int)
    vx, vy = t.to_view(x, y)
    assert max(view.shape) == 1600 and (view.shape[0] > view.shape[1]) == (hold in (90, 270))
    assert vx < view.shape[1] / 2 and vy < view.shape[0] / 2 and view[int(vy), int(vx), 0] - view[int(vy), int(vx), 1] > 150


def test_a_photo_turned_by_45_is_refused():
    with pytest.raises(Broken, match="turned by 45"):
        made.capture(made.still(hold=45))


def test_a_pixel_beside_the_photo_is_refused():
    with pytest.raises(SystemExit, match="300 x 400 pixels"):
        made.capture(made.still(hold=90)).stills["0001"].inside(350, 10)


@pytest.mark.parametrize("px, off", [([199.5, 149.5], 0), ([202.5, 153.5], 5)])
def test_the_phones_own_projection_is_compared(px, off):
    assert rc.convention_error(made.capture(made.still(check=dict(world=[0, 0, -2], arkit_px=px)))) == pytest.approx(off)
    assert rc.convention_error(made.capture(made.still())) is None


def test_what_the_phone_corrected_later_moves_a_photo_and_its_depth():
    row = made.still(boxes=[([-9, -9, -3], [9, 9, -2])])
    row["stills/0001.json"]["photo"]["T_refined"] = [[1, 0, 0, .5], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
    t = made.capture(row).stills["0001"]
    assert np.allclose(t.cam.origin, [.5, 0, 0]) and np.allclose(t.point_at(199.5, 149.5)["position"], [.5, 0, -2], atol=1e-3)


# ---- a capture and what is left out of it

def test_only_the_photo_whose_camera_is_no_number_is_left_out():
    bad = made.still("0001", hit=dict(position=["nan"] * 3))
    s = made.capture(bad, made.still("0002"), events_jsonl=[dict(t=1, type="press", still="0001"), dict(t=2, type="press", still="0002")])
    assert set(s.stills) == {"0002"} and any("photo 0001 is left out" in p for p in s.problems)
    first, second = s.marks()
    assert "left out" in first["problem"] and "problem" not in second
    with pytest.raises(SystemExit, match="photo 0001 is left out"):
        s.still("1")


def test_a_tap_takes_the_aim_of_its_photo():
    hit = dict(position=[0, 0, -2.], distance=2.)
    s = made.capture(made.still(hit=hit), events_jsonl=[dict(t=1, type="press", still="0001", hit=dict(position=["nan"] * 3))])
    assert s.marks()[0]["hit"] == hit


def test_a_line_that_was_cut_off_is_skipped_and_said():
    s = made.capture(poses_jsonl=b'{"t": 1}\n{"t": 2}\n{"t"')
    assert len(s.poses) == 2 and "1 cut-off line was skipped" in s.problems[0]


def test_files_that_are_missing_are_said():
    files = made.files(made.still())
    files["session.json"] |= dict(files=[dict(name="mesh.ply")], ended_cleanly=False)
    del files["stills/0001.jpg"]
    problems = "\n".join(made.session(files).problems)
    assert "missing mesh.ply" in problems and "killed" in problems and "has no photo" in problems


def test_depth_of_an_impossible_size_is_refused_before_it_is_read():
    row = made.still(boxes=[])
    row["stills/0001.json"]["depth"]["shape"] = [6000, 6000]
    s = made.capture(row)
    s._read = lambda n: pytest.fail(f"{n} was read")
    with pytest.raises(Broken, match="cannot be 6000 x 6000"):
        s.stills["0001"].depth()


def test_depth_that_is_shorter_than_it_says_is_refused():
    row = made.still(boxes=[])
    row["stills/0001.json"]["depth"]["shape"] = [96, 120]
    with pytest.raises(Broken, match="is not 120 x 96"):
        made.capture(row).stills["0001"].depth()


def test_a_photo_of_another_size_than_it_says_is_refused():
    s = made.capture(made.still(picture=np.zeros((30, 40, 3))))
    with pytest.raises(Broken, match="is not 400 x 300"):
        s.stills["0001"].photo()


def test_speech_goes_to_the_mark_that_it_is_around():
    word = lambda t, w: dict(t0=t, t1=t + .2, w=w)
    s = made.capture(events_jsonl=[dict(t=t, type="press", still=f"000{i}") for i, t in ((1, 10), (2, 14), (3, 50))],
                     transcript_jsonl=[dict(t0=0, t1=30, text="", words=[word(1, "early"), word(9, "the"), word(10.1, "bed"), word(13, "and"), word(14.5, "window"), word(27, "late")])])
    assert [m["speech"] for m in s.marks()] == ["the [HERE] bed and", "bed and [HERE] window", "[HERE]"]


def test_photos_by_a_short_number_and_the_worlds():
    s = made.capture(made.still("0001"), made.still("0012", world="w-b"), made.still("0013", world="w-b"))
    assert s.still("12").id == s.still("out/0012.jpg").id == "0012" and s.world() == "w-b" and s.world("w-a") == "w-a"
    with pytest.raises(SystemExit, match="it has 0001, 0012, 0013"):
        s.still("0099")
    with pytest.raises(SystemExit, match="it has w-a, w-b"):
        s.world("w-q")


# ---- files. These tests write one, as where a file lies in a zip or a folder is what they are about.

def pack(path, how=zipfile.ZIP_STORED, **more):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("walk/session.json", json.dumps(made.files()["session.json"]))
        for n, v in more.items():
            m = zipfile.ZipInfo(f"walk/{n.replace('_', '.')}")
            m.compress_type, m.extra = how, b"\x99\x99\x02\x00ab"           # some zips say more before a file begins
            z.writestr(m, v)
    return str(path)


def test_paths_out_of_the_zip_and_links_are_left_out(tmp_path):
    path = pack(tmp_path / "a.zip")
    with zipfile.ZipFile(path, "a") as z:
        z.writestr("walk/../../evil.json", "{}")
        z.writestr("/evil.json", "{}")
        z.writestr("another/events.jsonl", "{}")
        link = zipfile.ZipInfo("walk/stills/9999.json")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(link, "/etc/hosts")
    s = rc.Session(path)
    assert s.names == {"session.json"} and sum("left out" in p for p in s.problems) == 4


def test_a_link_in_a_folder_is_left_out(tmp_path):
    (tmp_path / "secret").write_text("x")
    walk = tmp_path / "walk"
    walk.mkdir()
    (walk / "session.json").write_text(json.dumps(made.files()["session.json"]))
    (walk / "events.jsonl").symlink_to(tmp_path / "secret")
    s = rc.Session(str(walk))
    for name in ("events.jsonl", "../secret"):
        with pytest.raises(Broken, match="the capture has no"):
            s.read(name)
        with pytest.raises(Broken, match="the capture has no"):
            s.span(name)
    assert s.url("session.json") == f"file:{walk}/session.json" and s.part("session.json", 0, 1) == b"{"


def member(path, name="walk/mesh.ply"):
    z = zipfile.ZipFile(path)
    return z, z.getinfo(name)


def test_unpack_takes_no_more_than_was_said(tmp_path, monkeypatch):
    body = bytes(3_000_000)
    with member(pack(tmp_path / "a.zip", zipfile.ZIP_DEFLATED, mesh_ply=body))[0] as z:
        m = z.getinfo("walk/mesh.ply")
        assert rc.unpack(z, m) == body
        for said in (1000, 4_000_000):
            m.file_size = said
            with pytest.raises(Broken, match="not as large|cannot be unpacked"):
                rc.unpack(z, m)
        m.file_size = len(body)
        monkeypatch.setattr(rc, "WHOLE", 1_000_000)
        with pytest.raises(Broken):
            rc.unpack(z, m)


@pytest.mark.parametrize("how", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_a_file_packed_in_a_way_without_a_limit_is_refused(tmp_path, how):
    with member(pack(tmp_path / "a.zip", how, mesh_ply=b"x" * 100))[0] as z, pytest.raises(Broken, match="does not use"):
        rc.unpack(z, z.getinfo("walk/mesh.ply"))


def test_a_part_of_a_file_in_the_zip(tmp_path):
    path = pack(tmp_path / "a.zip", depth_bin=b"0123456789")
    s = rc.Session(path)
    assert s.part("depth.bin", 3, 4) == b"3456" and s.part("depth.bin", 8, 100) == b"89"
    for at, size in ((-100, 50), (11, 1), (0, -1)):
        with pytest.raises(Broken):
            s.part("depth.bin", at, size)
    url, (_, start, n) = s.url("depth.bin"), s.span("depth.bin")
    assert url == f"subfile,,start,{start},end,{start + n},,:file:{path}" and n == 10


def test_a_packed_file_has_no_place_in_the_zip(tmp_path):
    with pytest.raises(SystemExit, match="unpack it"):
        rc.Session(pack(tmp_path / "a.zip", zipfile.ZIP_DEFLATED, depth_bin=bytes(1000))).span("depth.bin")


def test_what_is_no_capture_is_one_line(tmp_path):
    (tmp_path / "text.zip").write_text("no zip")
    zipfile.ZipFile(tmp_path / "empty.zip", "w").close()
    for name, why in (("CP-0.zip", "the zips there are empty.zip, text.zip"), ("text.zip", "no zip"), ("empty.zip", "no session.json")):
        with pytest.raises(SystemExit, match=why):
            rc.Session(str(tmp_path / name))


# ---- sizes

FLOOR = [-9, -1, -9], [9, 0, 9]
WALL = [-9, 0, -9], [9, 3, -3]                                             # its face is z = -3
EYE = (.8, 1.6, .2)
KNOWN = dict(planes_json=[made.level("p1", 0, -3, -3, 3, 3), made.upright("p2", (-3, -3), (3, -3), [0, 0, 1])])


def box_around(t, low, high, more=8):
    x, y, _ = t.cam.project([(a, b, c) for a in (low[0], high[0]) for b in (low[1], high[1]) for c in (low[2], high[2])])
    x, y = t.to_view(x, y)
    return max(0, x.min() - more), max(0, y.min() - more), min(t.vw, x.max() + more), min(t.vh, y.max() + more)


@pytest.mark.parametrize("hold", [0, 90, 180, 270])
def test_the_size_of_a_box_and_where_it_stands(hold):
    low, high = [-.5, 0, -2.6], [.7, .5, -1.8]
    t = made.capture(made.still(T=made.look(EYE, (.1, .25, -2.2), hold), boxes=[FLOOR, WALL, (low, high)], hold=hold, grid=(256, 192)), **KNOWN).stills["0001"]
    r = t.measure_box(*box_around(t, low, high))
    assert r["shape"] == "box" and sorted([r["width"], r["depth"]]) == pytest.approx([.8, 1.2], abs=.06)
    assert r["top_above_floor"] == pytest.approx(.5, abs=.03) and r["stands_on_floor"] and r["placement_trusted"]
    assert r["walls"][0]["distance"] == pytest.approx(.4, abs=.05)
    assert np.linalg.norm((r["center"] - np.add(low, high) / 2)[[0, 2]]) < .06


def test_a_box_against_the_wall_seen_from_its_end():
    """what is measured ends where the wall begins, and the width goes across the view"""
    low, high = [-.5, 0, -3], [.7, .5, -2.2]
    t = made.capture(made.still(T=made.look((2.9, 1.6, -1.9), (.1, .25, -2.6)), boxes=[FLOOR, WALL, (low, high)], grid=(256, 192)), **KNOWN).stills["0001"]
    r = t.measure_box(*box_around(t, low, high, 25))
    assert (r["width"], r["depth"], r["height"]) == pytest.approx((.8, 1.2, .5), abs=.07)


def test_a_photo_that_is_alone_in_its_world_is_not_trusted_for_places():
    low, high = [-.5, 0, -2.6], [.7, .5, -1.8]
    t = made.capture(made.still(T=made.look(EYE, (.1, .25, -2.2)), boxes=[FLOOR, WALL, (low, high)], placement_trusted=False)).stills["0001"]
    r = t.measure_box(*box_around(t, low, high))
    assert not r["placement_trusted"] and r["top_above_floor"] == pytest.approx(.5, abs=.04)      # by the floor that its own depth shows


def test_a_box_beside_a_step_keeps_what_is_as_high_as_the_step():
    """The upper floor ends at x = -1 and lies .2 m higher, which is where a low box on the lower one has its top"""
    low, high = [-.4, 0, -2.5], [.4, .2, -1.7]
    step = [-9, 0, -9], [-1, .2, 9]
    s = made.capture(made.still(T=made.look(EYE, (0, .1, -2.1)), boxes=[FLOOR, WALL, step, (low, high)], grid=(256, 192)), planes_json=[made.level("p1", 0, -1, -3, 3, 3), made.level("p2", .2, -3, -3, -1, 3), KNOWN["planes_json"][1]])
    t = s.stills["0001"]
    r = t.measure_box(*box_around(t, low, high))
    assert r["top_above_floor"] == pytest.approx(.2, abs=.03) and (r["width"], r["depth"]) == pytest.approx((.8, .8), abs=.06) and r["floor"]["number"] == 1


def test_a_box_around_something_flat_on_a_wall():
    t = made.capture(made.still(T=made.look((0, 1.4, 0), (0, 1.4, -3)), boxes=[FLOOR, WALL]), **KNOWN).stills["0001"]
    r = t.measure_box(*box_around(t, (-.6, .9, -3), (.6, 1.9, -3), 0))
    assert r["shape"] == "flat on a wall" and (r["width"], r["height"], r["bottom_above_floor"]) == pytest.approx((1.2, 1., .9), abs=.02)


def test_a_box_without_depth_gives_no_size():
    t = made.capture(made.still()).stills["0001"]
    assert "0 usable depth points" in t.measure_box(10, 10, 200, 200)["error"]


# quad: the corners of something flat, on the surface that the depth shows there

def flat_thing(turn=0, lean=0, noise=.003):
    """A photo of a surface 2 m ahead that is turned and leans, and the pixels of a thing of .6 x .8 m on it"""
    t = made.capture(made.still(boxes=[], grid=(256, 192))).stills["0001"]
    a, b, mid = np.radians(turn), np.radians(lean), np.array([0, 0, -2.])
    along = np.array([np.cos(a), 0, -np.sin(a)])
    up = np.cos(b) * rc.UP + np.sin(b) * np.cross(rc.UP, along)
    n = np.cross(along, up)
    rays = t.cam.unproject(*np.meshgrid(np.linspace(0, 399, 128), np.linspace(0, 299, 96)), 1.)
    far = (mid @ n / (rays @ n))[..., None]
    rng = np.random.default_rng(1)
    p = np.where((far > 0) & (far < 6), far * rays * (1 + rng.normal(0, noise, far.shape)), np.nan)
    t._grid = p, np.where(np.isfinite(p), n + rng.normal(0, .05, p.shape), np.nan)
    q = np.array([mid + u * .3 * along + v * .4 * up for u, v in ((-1, 1), (1, 1), (1, -1), (-1, -1))])
    return t, list(zip(*(v.tolist() for v in t.to_view(*t.cam.project(q)[:2]))))


@pytest.mark.parametrize("turn, lean", [(0, 0), (24, 0), (-50, 0), (10, 30), (0, 60)])
def test_a_flat_thing_at_any_angle(turn, lean):
    t, corners = flat_thing(turn, lean)
    r = t.measure_quad(corners)
    assert (r["width"], r["height"]) == pytest.approx((.6, .8), abs=.02) and "doubt" not in r
    if not lean:
        assert t.flat(corners)[0].n[1] == 0                                # a wall is upright, whatever the noise says


def test_a_nearer_wall_that_the_phone_knew_is_not_taken():
    t, corners = flat_thing()
    t.s._planes["w-a"] = [rc.Plane([0, 0, 1], 0, "wall", "arkit", [[-1, -1, -.5], [1, -1, -.5], [1, 1, -.5], [-1, 1, -.5]])]
    assert t.measure_quad(corners)["width"] == pytest.approx(.6, abs=.02)


def test_a_corner_that_is_wrong_is_said():
    t, corners = flat_thing()
    corners[2] = corners[2][0] + 25, corners[2][1]
    assert "a corner is wrong" in t.measure_quad(corners)["doubt"]


def test_corners_that_give_no_size():
    t, corners = flat_thing()
    assert "same pixel" in t.measure_quad([corners[0], corners[0], *corners[2:]])["error"]
    t._grid = tuple(np.full((2, 2, 3), np.nan) for _ in range(2))
    assert "no flat surface" in t.measure_quad(corners)["error"]


def test_the_point_behind_a_pixel():
    t = made.capture(made.still(T=made.look((0, 1.4, 0), (0, 1.4, -3)), boxes=[FLOOR, WALL]), **KNOWN).stills["0001"]
    r = t.measure_point(199.5, 149.5)
    assert np.allclose(r["position"], [0, 1.4, -3], atol=.002) and r["above_floor"] == pytest.approx(1.4, abs=.002) and r["surface_is"] == "wall" and r["normal"][2] > .99
    assert t.measure_point(199.5, 299)["surface_is"] == "floor"
    assert made.capture(made.still()).stills["0001"].point_at(5, 5)["source"] is None


# ---- the phone's mesh

def ply(v, f, surface=1, head=None):
    a = np.zeros(len(v), [("p", "<f4", 3), ("w", "u1")])
    a["p"] = v
    b = np.zeros(len(f), [("n", "u1"), ("i", "<i4", 3), ("s", "u1")])
    b["n"], b["i"], b["s"] = 3, f, surface
    return (head or f"ply\nelement vertex {len(v)}\nelement face {len(f)}\nend_header\n").encode() + a.tobytes() + b.tobytes()


def lumps(n=400):
    """n triangles of all sizes, all around"""
    rng = np.random.default_rng(2)
    v = (rng.normal(0, 2, (n, 1, 3)) + rng.normal(0, 1, (n, 3, 3)) * rng.uniform(.05, .8, (n, 1, 1))).reshape(-1, 3)
    return v, np.arange(3 * n).reshape(-1, 3)


def nearest(p, d):
    """by all triangles, one after the other"""
    k = np.linalg.solve(np.stack([p[:, 0] - p[:, 1], p[:, 0] - p[:, 2], np.broadcast_to(d, (len(p), 3))], -1), p[:, 0][..., None])[..., 0]
    k = k[(k[:, 0] >= 0) & (k[:, 1] >= 0) & (k[:, 0] + k[:, 1] <= 1) & (k[:, 2] > .05), 2]
    return k.min() if len(k) else 0


def test_a_sight_line_meets_the_nearest_triangle():
    v, f = lumps()
    s = made.capture(mesh_ply=ply(v, f))
    rays = [rc.unit(d) for d in np.random.default_rng(3).normal(size=(60, 3))]
    got = [(s.mesh_hit("w-a", np.zeros(3), d) or dict(distance=0))["distance"] for d in rays]
    assert sum(d > 0 for d in got) > 20 and np.allclose(got, [nearest(v.astype("f4").astype(float)[f], d) for d in rays], atol=1e-4)


def test_lines_from_one_place_meet_the_same_among_fewer_triangles():
    s, o = made.capture(mesh_ply=ply(*lumps())), np.zeros(3)
    rays = [rc.unit(np.array([x, y, -1])) for x in np.linspace(-.4, .4, 7) for y in np.linspace(-.4, .4, 7)]
    some = s.mesh_near("w-a", o, rays)
    hits = [[(s.mesh_hit("w-a", o, d, among) or dict(distance=0))["distance"] for d in rays] for among in (None, some)]
    assert hits[0] == hits[1] and any(hits[0]) and len(some) < 200


@pytest.mark.parametrize("raw, why", [(b"ply\n", "no beginning"), (ply(np.zeros((3, 3)), [[0, 1, 3]]), "not there"), (ply(np.zeros((3, 3)), [[0, 1, -1]]), "not there"), (ply(np.zeros((3, 3)), [[0, 1, 2]], 99), "not known"),
                                      (ply(np.zeros((3, 3)), [[0, 1, 2]])[:-1], "shorter"), (ply([[0, 0, 0], [300, 0, 0], [0, 0, 1]], [[0, 1, 2]]), "reaches over")])
def test_a_mesh_that_the_app_does_not_write(raw, why):
    with pytest.raises(Broken, match=why):
        made.capture(mesh_ply=raw).mesh()


# ---- the floor under a thing

def under(planes, pts, low, phone=1.4, stands=False):
    s = object.__new__(rc.Session)
    s._floors, s._stairs = {}, {}
    s._planes = {"w-a": [rc.Plane(p["normal"], p["center"][1], p["surface"], "arkit", p["boundary"], p["id"]) for p in (made.level(str(i), *r) for i, r in enumerate(planes))]}
    y, said = s.floor_under("w-a", np.array([[a, low, b] for a, b in pts], float), low, np.array([pts[0][0], phone, pts[0][1] + 1.]), stands)
    return y, (said.get("floor") or {}).get("number"), said.get("floor_doubt", "")


PATH, BED_FAR, YARD = (0., 0, 0, 5, 5), (-.45, 14, 0, 15, 1), (0., 0, 0, 6, 6)
FLIGHT = [(.18 * n, 1 + .27 * n, 1, 1.27 + .27 * n, 2.3, None) for n in (1, 2, 4, 5, 7)]


@pytest.mark.parametrize("planes, at, low, stands, y, doubt", [
    ([PATH, BED_FAR], (2, 2), -.15, False, 0, "0.15 m lower than this floor, which was seen around it"),                      # a drain in a path, and not over what is 12 m off
    ([PATH, BED_FAR], (5.4, 2), -.15, False, 0, "0.4 m beside it"),
    ([PATH, (.5, 14, 0, 18, 3)], (2, 2), -.15, False, 0, "lower than this floor"),                                           # also where it is lower than all floors
    ([PATH, (-2.7, 6.5, 0, 12, 5)], (5.4, 2), -2.5, False, -2.7, "nearest is 1.1 m away"),                                    # a storey lower
    ([YARD, (.2, 6, 2, 7, 3)], (6.5, 2.5), 1.2, False, .2, "0.20 m lower"),                                                 # over a small step
    ([YARD, (.4, 6, 2, 9, 5)], (7.5, 3.5), 1.2, False, .4, None),                                                          # over a large deck
    ([YARD, (.2, 6, 2, 7, 3)], (6.5, 2.5), .21, True, .2, None),                                                            # what stands on the step
    ([YARD, (.2, 2, 2, 5, 5, None)], (3, 3), 1.2, False, 0, "0.20 m over this floor"),                                       # a step that nothing calls a floor
    ([PATH, *FLIGHT], (2.4, 1.5), 1.9, False, 0, "over stairs: the step nearest under it is 0.90 m higher"),
    ([PATH, *FLIGHT], (4.4, 4), 1.2, False, 0, None),                                                                      # in the hall beside them
    ([PATH, *[(*f[:5], "floor") for f in FLIGHT]], (2.5, 1.5), 1.9, False, .9, "one step of stairs"),
    ([PATH, (.45, 1, 1, 1.5, 1.5, None), (.75, 1.6, 1, 2.6, 2, None), (.9, 2, 3, 2.6, 4, None)], (2, 1.5), 1.2, False, 0, None),      # a stool, a table and a counter are no stairs
    ([PATH, (.4, 1, 1, 1.6, 1.6, None), (.75, 1.6, 1, 2.2, 1.6, None), (1.1, 2.2, 1, 2.8, 1.6, None)], (1.9, 1.3), 1.9, False, 0, None)])      # nor are three that stand side by side
def test_where_the_floor_is_not_clear(planes, at, low, stands, y, doubt):
    got, _, said = under(planes, [at], low, stands=stands)
    assert got == pytest.approx(y) and (doubt in said if doubt else not said)


# Things with corners on floors of several heights: a room, the storey under it, a landing between, or a larger floor one step lower.
ROOM, LOWER, LANDING, SIDE, BELOW = (0., 0, 0, 4, 5), (-2.9, 0, 0, 12, 6), (-1.45, 4, 0, 5.4, 1.4), (-.18, 4, 0, 12, 6), (-.18, 0, 0, 12, 6)
AROUND = [(0., 0, 0, 4, 1.3), (0., 2.3, 1.3, 4, 3.2), (0., 0, 3.2, 4, 5)]       # the room's floor, seen around a bed only
BED, CELLAR, ON_LANDING, BESIDE = (.1, 1.5, 2.1, 3.), (1., 1.5, 2., 2.7), (4.4, .3, 5., .8), (4.5, 2., 5.3, 3.)


@pytest.mark.parametrize("planes, box, low, number, doubt", [
    ([ROOM], BED, 0, None, None),
    ([ROOM, LOWER], BED, 0, 2, None),
    ([*AROUND, LOWER], BED, 0, 2, None),
    ([ROOM, LOWER], CELLAR, -2.9, 1, None),
    ([ROOM, LOWER, LANDING], ON_LANDING, -1.45, 2, None),
    ([ROOM, LOWER, (*LANDING, None)], ON_LANDING, -1.45, 1, "or a landing"),
    ([ROOM, SIDE], BED, 0, 2, None),
    ([ROOM, BELOW], BED, 0, 2, None),
    ([*AROUND, BELOW], BED, 0, 2, "seen beside it only"),
    ([ROOM, SIDE], BESIDE, -.18, 1, None)])
def test_what_stands_on_one_of_several_floors(planes, box, low, number, doubt):
    a0, b0, a1, b1 = box
    y, got, said = under(planes, [(a, b) for a in np.linspace(a0, a1, 9) for b in np.linspace(b0, b1, 9)], low, phone=low + 1.45, stands=True)
    assert got == number and (doubt in said if doubt else not said) and (doubt == "or a landing" or y == pytest.approx(low))


def test_a_point_over_a_floor_beside_which_a_higher_one_was_seen():
    y, _, said = under([*AROUND, BELOW], [(1.1, 2.2)], .55, phone=1.45)
    assert y == pytest.approx(-.18) and "0.18 m higher" in said


def test_a_point_over_a_bed_whose_floor_was_seen_around_it_only():
    y, number, said = under([*AROUND, LOWER], [(1.1, 2.2)], .55, phone=1.45)
    assert y == 0 and number == 2 and "0.9 m beside it, and under it only one a storey deeper" in said


def test_floors_are_put_together_by_their_height():
    s = made.capture(planes_json=[made.level("a", 0, 0, 0, 3, 3), made.level("b", .03, 3, 0, 6, 3), made.level("c", -.5, 0, 5, 1, 6), made.level("d", .7, 0, 0, 3, 3, "table")])
    assert [len(f.planes) for f in s.floors("w-a")] == [1, 2] and s.floor("w-a") in (0, .03)


def test_floor_and_walls_out_of_the_depth_alone():
    """where the phone gave no planes"""
    s = made.capture(made.still("0001", T=made.look((0, 1.4, 0), (-.6, .9, -3)), boxes=[FLOOR, WALL]), made.still("0002", T=made.look((0, 1.4, 0), (.6, .9, -3)), boxes=[FLOOR, WALL]))
    assert s.floor("w-a") == pytest.approx(0, abs=.005)
    wall, = s.walls("w-a")
    assert abs(wall.n[2]) > .999 and abs(wall.dist([0, 1, -3])) < .01


# ---- pictures. The sheets are files, as they are only written.

@pytest.mark.parametrize("size", [(20000, 16), (16, 20000), (1, 3000), (6000, 1)])
def test_a_sheet_of_a_strip_ends_and_stays_small(tmp_path, size):
    rc.write_sheets(str(tmp_path), [(Image.new("RGB", size), "a strip")])
    assert max(Image.open(tmp_path / "sheet.jpg").size) <= 2030


def test_many_photos_get_a_second_sheet(tmp_path):
    rc.write_sheets(str(tmp_path / "all.jpg"), [(Image.new("RGB", (300, 400)), str(i)) for i in range(150)])
    assert {p.name for p in tmp_path.iterdir()} >= {"all.jpg", "all-2.jpg"} and all(max(Image.open(p).size) <= 2000 for p in tmp_path.iterdir())


# ---- what somebody types

def test_seconds():
    assert rc.times("7.5") == [7.5] and rc.times("18-19/0.5") == [18, 18.5, 19] and rc.times("5-7") == [5, 6, 7]


@pytest.mark.parametrize("word", ["5-x", "x", "", "1-5/0", "1-5/-1"])
def test_a_time_that_is_none(word):
    with pytest.raises(argparse.ArgumentTypeError):
        rc.times(word)


@pytest.fixture
def typed(monkeypatch, capsys):
    """Runs a command on the capture that is given, and gives what it printed, or the line that it ended with"""
    def run(s, command, *words):
        monkeypatch.setattr(rc, "Session", lambda path: s)
        try:
            rc.main([command, "walk.zip", *map(str, words)])
        except SystemExit as e:
            out = capsys.readouterr()
            return (out.out + (e.code if isinstance(e.code, str) else out.err)).strip()
        return capsys.readouterr().out
    return run


@pytest.mark.parametrize("words, names", [
    (("point", "0001"), "X Y"), (("point", "0001", 3, "x"), "X Y"), (("point", "0001", 3, 4, 5), "without its Y"), (("box", "0099", 1, 2, 3, 4), "it has 0001, 0002"), (("point", "0001", 5000, 3), "400 x 300"),
    (("depth", "x", "w-q"), "it has w-a"), (("frames", "x", "5-x"), "FROM-TO/STEP"), (("look",), "'start'"), (("fuse", "x.ply", "rate=no"), "rate=5"), (("fuse", "x.ply", "rate=0"), "rate=5"),
    (("walls", "x", "--house", "none", "--level", "main"), "house.toml"), (("box", "0001", 1, 2, 3), "Y1"), (("point", "--join", "0001", 3, 4), "two photos"), (("point", "--each", "0001", 3, 4, "0002", 5), "ID X Y"),
    (("point", "--each", "none.txt"), "none.txt"), (("point", "0001", 3, 4, "--model", "x.glb"), "--place"), (("crop", "x.png", "0001", 1, 2, 3, 4), ".jpg")])
def test_what_is_wrong_is_one_line_that_says_what_to_give(typed, tmp_path, monkeypatch, words, names):
    monkeypatch.chdir(tmp_path)
    said = typed(made.capture(made.still("0001"), made.still("0002")), *words)
    assert names in said and "\n" not in said


def test_help(capsys):
    top = rc.parser().format_help()
    assert top.index("roomcapture.py start") == top.index("roomcapture.py ")
    names = next(a for a in rc.parser()._actions if a.dest == "command").choices
    assert {"start", "point", "frames", "walls"} <= set(names) and all(p.format_help() for p in names.values())


def test_a_point_as_json_with_its_units(typed):
    s = made.capture(made.still("0002", boxes=[WALL]))
    got = json.loads(typed(s, "point", "2", 200, 100))
    assert got["units"].startswith("metres") and np.allclose(got["position"], s.stills["0002"].measure_point(200, 100)["position"], atol=.001)


def test_the_words_of_fuse_in_any_order(typed, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(fusion, "kept", lambda s, world, **more: asked.append((world, more["rate"], more["stills"])))
    monkeypatch.setattr(fusion, "write_cloud", lambda *_: None)
    for words in (("stills", "w-a"), ("w-a", "rate=2.5"), ()):
        typed(made.capture(made.still()), "fuse", tmp_path / "new" / "c.ply", *words)
    assert asked == [("w-a", None, True), ("w-a", 2.5, False), ("w-a", None, False)] and (tmp_path / "new").is_dir()


@pytest.mark.parametrize("far, says", [(None, "no depth recorded"), (3.048, "the phone was unsure, about 10.0 ft"), (6.096, "too far for the phone to be sure, about 20 ft")])
def test_a_mark_without_a_distance_says_why(typed, far, says):
    boxes = None if far is None else [([-9, -9, -far - 1], [9, 9, -far])]
    said = typed(made.capture(made.still(boxes=boxes), events_jsonl=[dict(t=1, type="press", still="0001")]), "marks")
    assert f"no distance: {says}" in said and "0.00 ft" not in said


def test_frames_says_which_time_is_not_near(monkeypatch, capsys, tmp_path):
    """frames.json is a file, as measure.py reads it"""
    monkeypatch.setattr(fusion, "save_frames", lambda s, out, times: [dict(file="a.jpg", t=17.1, asked=17.), dict(file="b.jpg", t=34., asked=900.)])
    rc.write_frames(None, str(tmp_path), [17., 900.], False)
    first, second, _ = capsys.readouterr().out.splitlines()
    assert first.startswith("asked 17.00 s, got 17.10") and "NOT NEAR" not in first and "NOT NEAR" in second
    assert [m["asked"] for m in json.loads((tmp_path / "frames.json").read_text())] == [17, 900]


def walked():
    """Three seconds of a walk to +x that looks along -z, and a photo long after"""
    return made.capture(made.still("0001", t=17.1), made.still("0002", t=60., T=made.look((9, 0, 0), (10, 0, 0))), **made.frames(*[(17 + i / 2, made.look((i / 2, 0, 0), (i / 2, 0, -1)), None) for i in range(5)]))


def test_the_path_second_by_second(typed):
    said = typed(walked(), "path", "17-19", 900).splitlines()
    assert len(said) == 5 and "metres" in said[0] and "photo 0001" in said[1] and "no pose" in said[4]
    assert [float(v) for v in said[3].split()[:5]] == [19, 2, 0, 0, 90]


def test_the_path_without_times_has_every_photo(typed):
    said = typed(walked(), "path")
    assert "photo 0001" in said and "photo 0002" in said and [float(v) for v in said.splitlines()[-1].split()[:5]] == [60, 9, 0, 0, 0]


def test_a_capture_without_a_path(typed):
    assert "no record of where the camera was" in typed(made.capture(), "path").splitlines()[-1]
