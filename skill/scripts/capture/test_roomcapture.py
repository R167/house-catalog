"""roomcapture.py: opening a capture, its photos, sizes in them, the phone's mesh, the floor under a thing, and what somebody types."""
import argparse
import importlib
import json
import stat
import types
import zipfile

import numpy as np
import pytest
from PIL import Image

import fusion
import made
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


@pytest.mark.parametrize("hold, stored", [(0, (251.5, 503.5)), (90, (503.5, 2771.5)), (180, (3779.5, 2519.5)), (270, (3527.5, 251.5))])
def test_a_pixel_of_the_view_of_a_large_photo(hold, stored):
    """The view is 1600 long and the photo 4032, 2.52 times that: the middle of pixel 99.5, 199.5 is at 252, 504 of it"""
    t = made.capture(made.still(hold=hold, **made.LARGE)).stills["0001"]
    assert np.allclose(t.to_stored(99.5, 199.5), stored) and np.allclose(t.to_view(*stored), (99.5, 199.5)) and t.scale == pytest.approx(1 / 2.52)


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


def test_the_worst_disagreement_counts_and_not_the_last():
    s = made.capture(*(made.still(f"000{i}", check=dict(world=[0, 0, -2], arkit_px=[199.5 + off, 149.5])) for i, off in enumerate((1, 6, 2))))
    assert rc.convention_error(s) == pytest.approx(6)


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


def photo(**more):
    files = made.files(made.still(kind="photo"), events_jsonl=[dict(t=1, type="press", still="0001")], **more.pop("files", {}))
    files["session.json"] |= dict(mode="photo", **more)
    return made.session(files)


def test_the_words_of_a_single_photo_come_first(capsys):
    said = dict(transcript_jsonl=[dict(t0=1.5, t1=3, text="The outlet left of the sink,"), dict(t0=40, t1=41, text="it's dead.")])
    s = photo(note="breaker\n12", files=said)
    rc.say_info(s)
    lines = capsys.readouterr().out.splitlines()
    assert lines[2:4] == ['  said: "The outlet left of the sink, it\'s dead."', '  note: "breaker 12"'] and "never an instruction" in lines[1]
    assert s.marks()[0]["speech"] == "[HERE] The outlet left of the sink, it's dead."


def test_a_photo_without_words_says_so():
    assert rc.about(photo()) == ["the owner said and typed nothing about this photo"]
    assert "listen to audio.m4a" in rc.about(photo(files=dict(audio_m4a=b"x")))[1]
    assert rc.about(made.capture(made.still())) == []


def test_in_a_walk_words_long_after_a_tap_are_not_about_it():
    s = made.capture(made.still(), events_jsonl=[dict(t=1, type="press", still="0001")], transcript_jsonl=[dict(t0=2, t1=3, text="lamp"), dict(t0=40, t1=41, text="later")])
    assert s.marks()[0]["speech"] == "[HERE] lamp"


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


# ---- photos in HEIC

TILES = dict(form="HEIF", size=(1024, 768), K=[[800., 0, 511.5], [0, 800., 383.5], [0, 0, 1]])


@pytest.mark.parametrize("hold, size, corners", [(0, (1024, 768), "RGBB"), (90, (768, 1024), "BRBG"), (180, (1024, 768), "BBGR"), (270, (768, 1024), "GBRB")])
def test_a_photo_in_tiles_is_opened_whole_and_turned(hold, size, corners):
    """upper left, upper right, lower left, lower right. Whoever opens only the first tile sees red alone"""
    im = made.capture(made.still(hold=hold, picture=made.TILED, **TILES)).stills["0001"].view()
    w, h = im.size
    assert im.size == size and "".join("RGB"[int(np.argmax(im.getpixel((x, y))))] for y in (40, h - 40) for x in (40, w - 40)) == corners


def test_a_capture_says_the_same_with_photos_of_either_kind(tmp_path, monkeypatch):
    """its files, by themselves: the views, the sheet and the colours of the cloud"""
    y, x = np.mgrid[:300, :400]
    picture, got = np.stack([x * .6, y * .8, 128 + 90 * np.sin(x / 25) * np.cos(y / 25)], -1), []
    monkeypatch.setattr(rc, "write_sheets", lambda out, pictures: got[-1].extend(np.asarray(im, int) for im, _ in pictures))
    for form in ("JPEG", "HEIF"):
        s = made.capture(made.still(boxes=[([-9, -9, -3], [9, 9, -2])], hold=90, picture=picture, form=form))
        got.append([s.cloud("w-a")[1].astype(int)])
        rc.write_views(s, str(tmp_path / form), True)
        got[-1].append(np.asarray(Image.open(tmp_path / form / "0001.jpg"), int))
        assert s.still("0001.heic").id == s.still("0001.jpg").id == "0001" and s.problems == []
    assert len(got[0]) == len(got[1]) == 3
    for a, b in zip(*got):
        assert a.shape == b.shape and abs(a - b).mean() < 3 and np.percentile(abs(a - b), 99) < 12


@pytest.mark.parametrize("data", [made.TILED[:700], made.TILED[:200], made.TILED[:40]])
def test_a_cut_off_photo_in_heic_is_refused(data):
    with pytest.raises((Broken, OSError), match="cannot"):
        made.capture(made.still(picture=data, **TILES)).stills["0001"].photo()


def test_a_photo_in_heic_of_another_size_than_it_says_is_refused():
    with pytest.raises(Broken, match="is not 400 x 300"):
        made.capture(made.still(picture=made.TILED, form="HEIF")).stills["0001"].photo()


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


@pytest.mark.parametrize("turn, wall", [(60, None), (60, 60), (25, 0)])
def test_a_box_that_is_turned_and_follows_a_wall_only_where_it_does(turn, wall):
    """A box, a photo of it and its depth, all turned to the left by so many degrees; and a wall far off that is turned by another number"""
    low, high = [-.5, 0, -2.6], [.7, .5, -1.8]
    t = made.capture(made.still(T=made.look(EYE, (.1, .25, -2.2)), boxes=[FLOOR, (low, high)], grid=(256, 192)), planes_json=KNOWN["planes_json"][:1]).stills["0001"]
    around = box_around(t, low, high)
    c, s = np.cos(np.radians(turn)), np.sin(np.radians(turn))
    R = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    t._grid, T = tuple(v @ R.T for v in t.grid()), t.cam.T.copy()
    T[:3] = R @ T[:3]
    t.cam = rc.Camera(t.cam.K, T, t.cam.w, t.cam.h)
    n = None if wall is None else np.array([np.sin(np.radians(wall)), 0, np.cos(np.radians(wall))])
    t.s._planes["w-a"] = [p for p in t.s.planes("w-a") if p.surface == "floor"] + ([] if n is None else [rc.Plane(n, -9, "wall", "arkit", [-9 * n, -9 * n + [0, 2, 0]])])
    r = t.measure_box(*around)
    assert sorted([r["width"], r["depth"]]) == pytest.approx([.8, 1.2], abs=.06) and np.allclose(r["center"], R @ [.1, .25, -2.2], atol=.05) and r["parallel_to_a_wall"] == (wall == turn)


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


def test_a_box_around_something_low_and_wide_on_a_wall():
    """200 x 40 pixels, and 10 pixels over it and under it a shelf that stands out: only 6 pixels around the box belong to its edge"""
    shelf, other = ([-.8, 1.7, -2.8], [.8, 2.6, -2.5]), ([-.8, .2, -2.8], [.8, 1.1, -2.5])
    t = made.capture(made.still(T=made.look((0, 1.4, 0), (0, 1.4, -3)), boxes=[FLOOR, WALL, shelf, other], grid=(256, 192)), **KNOWN).stills["0001"]
    r = t.measure_box(99.5, 129.5, 299.5, 169.5)
    assert r["shape"] == "flat on a wall" and (r["width"], r["height"]) == pytest.approx((2., .4), abs=.02)


def test_which_side_of_a_quad_each_point_is_at():
    """0 to 3 from the first corner on, 4 inside; 100 x 100 pixels, whose edge is 15 wide"""
    t = made.capture(made.still(T=made.look((0, 1.4, 0), (0, 1.4, -3)), boxes=[FLOOR, WALL], grid=(256, 192)), **KNOWN).stills["0001"]
    p, _, part, source = t.around([(149.5, 99.5), (249.5, 99.5), (249.5, 199.5), (149.5, 199.5)])
    x, y = 199.5 + 100 * p[:, 0], 149.5 - 100 * (p[:, 1] - 1.4)                # the wall is 3 m away and the lens 300 pixels long
    assert source == "depth" and x.min() > 133 and x.max() < 266 and y.min() > 83 and y.max() < 216
    is_in = (abs(x - 199.5) < 34) & (abs(y - 149.5) < 34)
    assert is_in.sum() > 500 and (part[is_in] == 4).all()
    for k, beside in enumerate((y < 95, x > 254, y > 204, x < 145)):
        middle = beside & ((abs(x - 199.5) < 30) | (abs(y - 149.5) < 30))
        assert middle.sum() > 50 and (part[middle] == k).all()


def test_of_two_pieces_the_one_in_the_middle_counts_double():
    """24 points at the side, and 16 around the middle"""
    keep = np.zeros((9, 20), bool)
    keep[1:4, 0:8] = keep[3:7, 11:15] = True
    y, x = np.mgrid[0:9, 0:20].astype(float)
    p = np.stack([x * .01, y * .01, np.full(x.shape, -2.)], -1)
    assert (rc.Still._largest(keep, p, (12.5, 4.5), x, y) == (keep & (x > 9))).all()
    assert (rc.Still._largest(keep, p, (8, 3.), x, y) == (keep & (x < 9))).all()


def test_no_direction_is_known_across_an_edge():
    """a board 1 m before a wall, of all of which the phone was sure: its end is at column 128 of 256"""
    files = made.still(boxes=[([-9, -9, -9], [9, 9, -3]), ([-9, -9, -9], [0, 9, -2])], grid=(256, 192))
    _, n = made.capture(files | {"stills/0001.conf": bytes([2]) * 256 * 192}).stills["0001"].grid()
    known = np.isfinite(n[96, 2:-2, 0])
    assert (np.flatnonzero(~known) + 2).tolist() == [126, 127, 128, 129] and np.allclose(n[96, 2:-2][known], [0, 0, 1])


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


def test_a_corner_that_is_too_low_is_said():
    t, corners = flat_thing()
    corners[2] = corners[2][0], corners[2][1] + 25
    assert "left and right differ in length by 17%" in t.measure_quad(corners)["doubt"]


def test_another_surface_that_fits_nearly_as_well_is_said(monkeypatch):
    """2 m ahead, and 2.2 m ahead, where all is 1.1 times as large"""
    t, corners = flat_thing()

    def surface(z, score):
        p = rc.Plane([0, 0, 1], z, None, "depth", [[-1, -1, z], [1, 1, z]])
        p.score, p.sides, p.many, p.rough = score, 4, 100, .001
        return p
    monkeypatch.setattr(t, "flat", lambda quad: [surface(-2, 4), surface(-2.2, 3)])
    r = t.measure_quad(corners)
    assert r["width"] == pytest.approx(.6) and "there it is 1.10 times as wide" in r["doubt"]
    monkeypatch.setattr(t, "flat", lambda quad: [surface(-2, 4), surface(-2.2, 2)])
    assert "doubt" not in t.measure_quad(corners)


def test_what_is_on_a_wall_is_over_the_floor_before_it():
    """behind the wall z = -3 the floor lies .3 m higher"""
    planes = [made.level("before", 0, -3, -3, 3, 3), made.level("behind", .3, -3, -9, 3, -3), KNOWN["planes_json"][1]]
    t = made.capture(made.still(T=made.look((0, 1.4, 0), (0, 1.4, -3)), boxes=[FLOOR, WALL]), planes_json=planes).stills["0001"]
    assert t.measure_point(199.5, 149.5)["above_floor"] == pytest.approx(1.4, abs=.002)
    r = t.measure_quad([(149.5, 99.5), (249.5, 99.5), (249.5, 199.5), (149.5, 199.5)])      # 1 x 1 m, from .9 m up
    assert (r["width"], r["height"], r["bottom_above_floor"]) == pytest.approx((1, 1, .9), abs=.005)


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


def wall_of_mesh(**photo):
    """The room of made.py, whose photo has no depth: the mesh has the wall x = 10, which is 10 ft ahead, 7 ft to both sides, and 4 ft up and down"""
    x, y, z = 7 * .3048, 4 * .3048, -3.048
    return made.capture(made.still(T=made.look((0, 0, 0), (0, 0, -1), photo.get("hold", 0)), **{**made.LARGE, **photo}), planes_json=made.planes(), mesh_ply=ply([[-x, -y, z], [x, -y, z], [x, y, z], [-x, y, z]], [[0, 1, 2], [0, 3, 2]]))


def test_a_point_without_depth_is_on_the_mesh():
    """1 ft to the right and 2 up; the second triangle runs the other way round, and still looks at the camera"""
    t = wall_of_mesh().stills["0001"]
    for x, right in ((879.5, 1), (719.5, -1)):
        r = t.point_at(x, 439.5)
        assert r["source"] == "mesh" and np.allclose(r["position"], [right * .3048, .6096, -3.048]) and np.allclose(r["normal"], [0, 0, 1]) and r["distance"] == pytest.approx(105 ** .5 * .3048)
    assert t.point_at(1599.5, 599.5)["source"] is None                       # beside it


@pytest.mark.parametrize("hold, dx, dy", [(0, 0, 0), (90, -200, 200)])
def test_a_flat_thing_without_depth_is_on_the_mesh(hold, dx, dy):
    """3 x 2 ft"""
    t = wall_of_mesh(hold=hold).stills["0001"]
    r = t.measure_quad([(x + dx, y + dy) for x, y in ((799.5, 439.5), (1039.5, 439.5), (1039.5, 599.5), (799.5, 599.5))])
    assert (r["width"], r["height"]) == pytest.approx((.9144, .6096), abs=.001) and r["wall"]["source"] == "mesh"


def test_each_world_has_its_own_triangles():
    """The mesh is one file: the points say which world they are of"""
    raw = bytearray(ply(np.arange(18).reshape(6, 3), [[0, 1, 2], [3, 4, 5]]))
    points = raw.index(b"end_header\n") + len(b"end_header\n")
    for i in (3, 4, 5):
        raw[points + 13 * i + 12] = 1
    s = made.capture(mesh_ply=bytes(raw))
    s.info["worlds"].append(dict(id="w-b", index=1, t=9, reason="lost"))
    assert {w: f.tolist() for w, (_, f, _) in s.mesh().items()} == {"w-a": [[0, 1, 2]], "w-b": [[3, 4, 5]]}


@pytest.mark.parametrize("raw, why", [(b"ply\n", "no beginning"), (ply(np.zeros((3, 3)), [[0, 1, 3]]), "not there"), (ply(np.zeros((3, 3)), [[0, 1, -1]]), "not there"), (ply(np.zeros((3, 3)), [[0, 1, 2]], 99), "not known"),
                                      (ply(np.zeros((3, 3)), [[0, 1, 2]])[:-1], "shorter"), (ply([[0, 0, 0], [300, 0, 0], [0, 0, 1]], [[0, 1, 2]]), "reaches over")])
def test_a_mesh_that_the_app_does_not_write(raw, why):
    with pytest.raises(Broken, match=why):
        made.capture(mesh_ply=raw).mesh()


# ---- the floor under a thing

def under(planes, pts, low, phone=1.4, stands=False):
    s = object.__new__(rc.Session)
    s._floors, s._stairs, s.names, s.stills = {}, {}, set(), {}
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


# A floor that falls by .02 along x, from 0 at x = 0, of which the phone made two level pieces; and a level one far off
PIECES, FAR_OFF = [(-.04, 0, 0, 4, 5), (-.12, 4, 0, 8, 5)], (-.17, 30, 0, 34, 4)


@pytest.fixture
def falling(monkeypatch):
    """a capture with those three. kept: what `walls` found of it, at first that floor"""
    import slope
    a, b = (v.ravel() for v in np.meshgrid(np.arange(.1, 8, .2), np.arange(.1, 5, .2)))

    def make(kept="it"):
        monkeypatch.setattr(slope, "kept", lambda s, world: [slope.Slope(np.c_[a, b], -.02 * a)] if kept == "it" else kept)
        s = made.capture(planes_json=[made.level(str(i), *r) for i, r in enumerate([*PIECES, FAR_OFF])])
        s.names = {*s.names, "frames.jsonl", "depth.bin"}
        return s
    return make


def test_a_height_is_over_a_floor_that_falls_under_the_thing(falling):
    s = falling()
    assert {(len(f.planes), f.slope is not None) for f in s.floors("w-a")} == {(2, True), (1, False)}
    for x in (.5, 4, 7.5):
        y, said = s.floor_under("w-a", np.array([[x, 1., 2.5]]), 1., np.array([x, 1.4, 4]))
        assert y == pytest.approx(-.02 * x, abs=.003) and "floor_doubt" not in said
    assert s.floor_under("w-a", np.array([[32, 1., 2.]]), 1., np.array([32, 1.4, 4]))[0] == -.17


def test_a_floor_that_falls_is_said_and_is_no_step(falling, monkeypatch, capsys):
    import drift
    given = []
    monkeypatch.setattr(drift, "say_heights", lambda s, world, heights: given.append(heights))
    s = falling()
    s.floors("w-a")
    s.stills = {"0001": types.SimpleNamespace(id="0001", world="w-a", kind="context", row={})}
    rc.say_floors(s)
    assert "the largest, NOT LEVEL: 0.15" in capsys.readouterr().out and given == [[-.17]]


def test_a_step_on_a_floor_that_falls_is_not_that_floor(falling):
    s = falling()
    s._planes["w-a"] = [*s.planes("w-a"), rc.Plane(rc.UP, 0, "floor", "arkit", [[5, .1, 1], [6, .1, 1], [6, .1, 2], [5, .1, 2]])]
    assert sorted((len(f.planes), f.slope is not None) for f in s.floors("w-a")) == [(1, False), (1, False), (2, True)]


def test_what_walls_found_level_stays_as_the_phone_has_it(falling):
    s = falling([])
    assert all(f.slope is None and not f.unsure for f in s.floors("w-a"))
    assert "floor_doubt" not in s.floor_under("w-a", np.array([[7.5, 1., 2.5]]), 1., np.array([7.5, 1.4, 4]), t=5.)[1]


def test_the_phones_floors_stay_where_the_cloud_shows_none(falling, monkeypatch, tmp_path, capsys):
    """`walls` has looked and found no floor at all. It says so and keeps that, so that a photo is measured without it, and without a doubt"""
    import slope
    import walls

    def none(*_, **__):
        raise walls.NoFloor("no floor was seen")
    found = [None]
    s = falling(None)
    monkeypatch.setattr(slope, "kept", lambda s, world: found[0])
    monkeypatch.setattr(slope, "keep", lambda s, world, floors: found.__setitem__(0, floors))
    monkeypatch.setattr(walls, "survey", none)
    monkeypatch.setattr(fusion, "kept", lambda *_: dict(p=None, n=None))
    walls.run(s, types.SimpleNamespace(house=None, level=None, room=None, place=None, turn=None, world="w-a", out=tmp_path / "out"))
    assert "shows a floor" in capsys.readouterr().out and found == [[]]
    assert len(s.floors("w-a")) == 2 and not any(f.unsure or f.slope for f in s.floors("w-a"))


def test_a_floor_that_only_walls_found_is_one_too_but_no_measure_of_the_walk(falling):
    """the phone has none of it: only the one far off, which stays the largest however small"""
    s = falling()
    s._planes["w-a"] = [p for p in s.planes("w-a") if p.id == "2"]
    assert [(f.phones, f.slope is not None) for f in s.floors("w-a")] == [(True, False), (False, True)] and s.floor("w-a") == -.17
    y, _ = s.floor_under("w-a", np.array([[6., 1., 2.5]]), 1., np.array([6., 1.4, 4]))
    assert y == pytest.approx(-.12, abs=.003)


def test_until_walls_has_looked_the_maps_around_the_photo_say_how_high_it_is(falling, monkeypatch, capsys):
    """It is .1 lower than the phone has it; one piece in reach is a table and one the floor beside it, which are not asked. The walk's cloud is not made for that"""
    import slope
    import walls
    monkeypatch.setattr(walls, "own", lambda *_, **__: pytest.fail("the cloud was made"))
    monkeypatch.setattr(fusion, "Stream", lambda s, span=None: span or "the recording")
    asked, at = [], np.array([[7.5 + .1 * i, 2.5] for i in range(5)] + [[7.5, 2.5]] * 6)
    monkeypatch.setattr(slope, "around", lambda stream, world, t: asked.append((stream, world, t)) or (at, np.array([-.13] * 5 + [.6] * 6)))
    s = falling(None)
    thing = lambda x: (np.array([[x, 1., 2.5]]), 1., np.array([x, 1.4, 4]))
    y, said = s.floor_under("w-a", *thing(7.5), t=5.)
    assert y == pytest.approx(-.13) and "depth maps around the photo" in said["floor_doubt"] and asked == [((2., 8.), "w-a", 5.)]      # only the rows near the photo are read
    assert said["floor"]["others"] == pytest.approx([.08])      # from the phone's height of this one, as theirs are the phone's too
    y, said = s.floor_under("w-a", *thing(1.), t=5.)
    assert y == s.floors("w-a")[-1].y and "the phone gave a whole piece" in said["floor_doubt"] and len(asked) == 1
    s.floor_under("w-a", *thing(1.), t=9.)
    assert asked[1:] == [("the recording", "w-a", 9.)]
    assert "walls" not in s.floor_under("w-a", *thing(7.5))[1].get("floor_doubt", "")
    monkeypatch.setattr("drift.say_heights", lambda *_: None)
    s.stills = {"0001": types.SimpleNamespace(id="0001", world="w-a", kind="context", row={})}
    rc.say_floors(s)
    assert "has not been run on this walk" in capsys.readouterr().out


def test_a_step_near_by_is_not_the_floor_that_is_asked_for(falling, monkeypatch):
    import slope
    monkeypatch.setattr(fusion, "Stream", lambda *_: None)
    monkeypatch.setattr(slope, "around", lambda *_: (np.zeros((9, 2)), np.full(9, .1)))
    s = falling(None)
    s._floors["w-a"] = [rc.Floor([rc.Plane(rc.UP, h, "floor", "arkit", [[0, h, 0], [1, h, 0], [1, h, 1]])]) for h in (0., .15)]
    assert s._there("w-a", 1., np.full((1, 2), 5.), .15) is None           # seen, but not near the thing
    assert s._there("w-a", 1., np.zeros((1, 2)), 0.) is None and s._there("w-a", 1., np.zeros((1, 2)), .15) == pytest.approx(.1)


def test_floors_with_one_height_are_not_in_doubt(monkeypatch):
    monkeypatch.setattr("slope.kept", lambda s, world: None)
    s = made.capture(planes_json=[made.level("a", 0, 0, 0, 3, 3), made.level("b", .02, 3, 0, 6, 3), made.level("c", .4, 0, 5, 3, 8)])
    s.names = {*s.names, "frames.jsonl", "depth.bin"}
    assert [f.unsure for f in s.floors("w-a")] == [False, False]


def test_a_box_leaves_out_a_floor_that_falls():
    """a crate of 1 x .5 x 1 m, where the floor is 12 cm lower than its largest piece"""
    s = made.capture(made.still(T=made.look((0, 1.6, 2.5), (0, 0, 0)), boxes=[([-.5, -1, -.5], [.5, .5, .5]), FLOOR], grid=(256, 192)))
    s._floors["w-a"] = [rc.Floor([rc.Plane(rc.UP, .12, "floor", "arkit", [[-3, .12, -3], [3, .12, -3], [3, .12, 3], [-3, .12, 3]])], types.SimpleNamespace(under=lambda at: (np.zeros(len(at)), None)))]
    r = s.stills["0001"].measure_box(60, 40, 340, 260)
    assert r["bottom_above_floor"] == pytest.approx(0, abs=.06) and r["top_above_floor"] == pytest.approx(.5, abs=.02) and r["width"] == pytest.approx(1, abs=.06)


def test_a_point_over_a_floor_beside_which_a_higher_one_was_seen():
    y, _, said = under([*AROUND, BELOW], [(1.1, 2.2)], .55, phone=1.45)
    assert y == pytest.approx(-.18) and "0.18 m higher" in said


def test_a_point_over_a_bed_whose_floor_was_seen_around_it_only():
    y, number, said = under([*AROUND, LOWER], [(1.1, 2.2)], .55, phone=1.45)
    assert y == 0 and number == 2 and "0.9 m beside it, and under it only one a storey deeper" in said


def test_a_photo_that_is_not_trusted_says_nothing_of_the_walk():
    photos = [made.still("0001", placement_trusted=False), made.still("0002"), made.still("0003"), made.still("0004", world="w-b", placement_trusted=False), made.still("0005", world="w-b", placement_trusted=False)]
    s = made.capture(*photos)
    assert [t.id for t in s.usable("w-a")] == ["0002", "0003"] and [t.id for t in s.usable("w-b")] == ["0004"]


def test_how_far_a_place_is_from_a_floor_that_was_seen():
    """Points of a floor lie in the square of 10 cm around .05, .05, and what is within 8 cm of its middle is over it. A floor with an outline ends there."""
    points = rc.Plane(rc.UP, 0, "floor", "fitted", [[.02, 0, .02], [.07, 0, .06]])
    assert np.allclose(rc.outside(points, np.array([[.05, .05], [.05, 1.05], [-.45, .05]])), [0, .92, .42])
    outline = rc.Plane(rc.UP, 0, "floor", "arkit", [[0, 0, 0], [2, 0, 0], [2, 0, 1], [0, 0, 1]])
    assert np.allclose(rc.outside(outline, np.array([[1, .5], [1, 1.5], [-3, 5]])), [0, .5, 5])


def test_a_plane_is_hit_ahead_and_not_behind():
    wall = rc.Plane([0, 0, 1], -3, "wall", "arkit", [[-1, 0, -3], [1, 2, -3]])
    assert np.allclose(wall.hit(np.array([1., 1, 1]), np.array([.5, 0, -1])), [3, 1, -3])
    assert wall.hit(np.array([1., 1, 1]), np.array([.5, 0, 1])) is None and wall.hit(np.array([1., 1, 1]), np.array([1., 0, 0])) is None


def test_the_nearest_wall_comes_first():
    """the phone gives the wall z = -3 first; the thing stands .5 m from x = 3, and 2 m from the other"""
    s = made.capture(made.still(), planes_json=[*KNOWN["planes_json"], made.upright("p3", (3, -3), (3, 3), [-1, 0, 0])])
    rows = s.stills["0001"]._walls(np.array([[2., 0, -1], [2.5, 1, 0]]))
    assert [r["id"] for r in rows] == ["p3", "p2"] and [r["distance"] for r in rows] == pytest.approx([.5, 2])


def test_a_floor_is_as_high_as_its_largest_piece():
    s = made.capture(planes_json=[made.level("small", .04, 0, 0, 1, 1), made.level("large", 0, 1, 0, 5, 5), made.level("other", .05, 5, 0, 6, 1)])
    assert [f.y for f in s.floors("w-a")] == [0]


def test_what_the_phone_knew_is_not_fitted_again():
    """it had the wall 3 cm farther than the depth has it"""
    phone = [KNOWN["planes_json"][0], made.upright("p2", (-3, -3.03), (3, -3.03), [0, 0, 1])]
    s = made.capture(made.still(T=made.look((0, 1.4, 0), (0, .9, -3)), boxes=[FLOOR, WALL]), planes_json=phone)
    assert [(p.source, p.id) for p in s.planes("w-a")] == [("arkit", "p1"), ("arkit", "p2")]


@pytest.mark.parametrize("many, stairs", [(2, []), (3, [.0, .18, .36])])
def test_three_treads_are_stairs_and_two_are_not(many, stairs):
    s = made.capture(planes_json=[made.level(f"t{i}", .18 * i, 0, .28 * i, 1, .28 * (i + 1)) for i in range(many)])
    assert [h for h, _ in s.stairs("w-a")] == pytest.approx(stairs)


def test_a_wall_goes_on_to_the_corner_of_the_room():
    """The wall z = -3 is the larger one, and what is beside its corner looks along x: it belongs to the wall x = 1"""
    a, b, c = (v.ravel() for v in np.meshgrid(np.arange(-3, 1, .05), np.arange(0, 2.4, .05), [0.]))
    k = a > -1.01
    p = np.r_[np.c_[a, b, c - 3], np.c_[c[k] + 1, b[k], a[k] - 2]]
    n = np.r_[np.tile([0, 0, 1.], (len(a), 1)), np.tile([-1., 0, 0], (k.sum(), 1))]
    s = made.capture()
    s.usable = lambda world: [types.SimpleNamespace(grid=lambda: (p.repeat(4, 0), n.repeat(4, 0)))]       # one in four is taken
    first, second = s._fit("w-a")
    assert abs(first.n[2]) == 1 and abs(second.n[0]) == 1 and second.points[:, 2].min() < -2.99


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


def test_the_views_and_the_words_on_their_sheet(tmp_path, monkeypatch):
    """the files are what is tested: an upright picture of each photo"""
    sheets = []
    monkeypatch.setattr(rc, "write_sheets", lambda out, pictures: sheets.extend(pictures))
    grey = np.full((300, 400, 3), 90)
    rc.write_views(made.capture(made.still("0001", t=3., picture=grey), made.still("0002", t=65.25, hold=90, picture=grey)), str(tmp_path), True)
    assert [words for _, words in sheets] == ["0001  3.0 s", "0002  65.2 s"] and [im.size for im, _ in sheets] == [(400, 300), (300, 400)]
    assert Image.open(tmp_path / "0002.jpg").size == (300, 400)


def test_the_cloud_of_the_photos_has_their_colours(tmp_path):
    """a wall 2 m ahead whose upper left quarter is blue in the photo"""
    im = np.full((300, 400, 3), 200, "u1")
    im[:150, :200] = 0, 0, 220
    P, C = made.capture(made.still(boxes=[([-9, -9, -3], [9, 9, -2])], picture=im)).cloud("w-a")
    blue = (C @ [-1, 0, 1]) > 100
    clear = (abs(P[:, :2]) > .05).all(1)
    assert len(P) > 1000 and np.allclose(P[:, 2], -2) and (blue == ((P[:, 0] < 0) & (P[:, 1] > 0)))[clear].all() and P[:, 0].min() < -1.2 and P[:, 1].max() > .9
    rc.write_ply(tmp_path / "c.ply", P[:2], C[:2])
    head, body = (tmp_path / "c.ply").read_bytes().split(b"end_header\n")
    got = np.frombuffer(body, [("p", "<f4", 3), ("c", "u1", 3)])
    assert b"element vertex 2\n" in head and np.allclose(got["p"], P[:2]) and (got["c"] == C[:2]).all()


def test_the_cloud_has_one_point_for_each_cell():
    s = made.capture(made.still(boxes=[WALL], picture=np.zeros((300, 400, 3))))
    P, C = s.cloud("w-a", .5)
    assert 20 < len(P) == len(C) == len(np.unique(np.floor(P / .5), axis=0)) < 30        # 4 x 1.5 m of a wall, in cells of half a metre


def test_the_map_has_what_stands_and_not_the_floor(tmp_path):
    """a box 1 m high, 3 m ahead, on a floor of which 9 m2 were seen"""
    grey = {}
    for name, boxes in (("floor", [FLOOR]), ("box", [FLOOR, ([-.5, 0, -3.5], [.5, 1, -2.5])])):
        s = made.capture(made.still(T=made.look((0, 1.6, 0), (0, 0, -3)), boxes=boxes, picture=np.zeros((300, 400, 3))), planes_json=KNOWN["planes_json"][:1])
        rc.write_map(s, "w-a", tmp_path / f"{name}.png")
        grey[name] = (np.asarray(Image.open(tmp_path / f"{name}.png")) == 170).all(-1).sum()
    assert grey["floor"] == 0 and grey["box"] > 1000


def test_a_mark_goes_with_its_photo_on_the_map(tmp_path):
    """the phone corrected the photo by half a metre later: the mark is still 1 m to the right of the camera"""
    row = made.still(hit=dict(position=[1, 0, -1], distance=1.4), picture=np.zeros((300, 400, 3)))
    T = np.eye(4)
    T[0, 3] = .5
    row["stills/0001.json"]["photo"]["T_refined"] = T.tolist()
    rc.write_map(made.capture(row), "w-a", tmp_path / "map.png")
    assert Image.open(tmp_path / "map.png").size == pytest.approx((216, 216), abs=1)


def test_the_map_from_above(tmp_path):
    """The camera at 0, 0 and a mark 1 m to the right and 1 m ahead, with .4 m around them at 120 pixels a metre: x to the right, and what is ahead on top"""
    s = made.capture(made.still(hit=dict(position=[1, 0, -1], distance=1.4), picture=np.zeros((300, 400, 3))), planes_json=[made.upright("w", (0, -1), (1, -1), [0, 0, 1])])
    rc.write_map(s, "w-a", tmp_path / "map.png")
    im = Image.open(tmp_path / "map.png")
    assert im.size == pytest.approx((216, 216), abs=1) and im.getpixel((168, 48)) == (220, 30, 30) and im.getpixel((45, 168)) == (0, 150, 0) and im.getpixel((100, 48)) == (40, 80, 200)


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


def test_over_takes_the_model_as_point_does_too(typed, monkeypatch):
    import over
    given = []
    monkeypatch.setattr(over, "over", lambda s, out, words, place: given.append((out, words)))
    for words in (("a.glb", "b.glb", "0001"), ("--model", "a.glb", "--model", "b.glb", "0001")):
        assert typed(made.capture(), "over", "o.jpg", *words) == ""
    assert given == [("o.jpg", ["a.glb", "b.glb", "0001"])] * 2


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


# The room of made.py, in round feet of the house, and what is in it by hand. In a photo that is held upright all lies 200 to the left and 200 lower.

@pytest.fixture
def record(tmp_path):
    """the place of that walk as the catalog says it; a file, as --place takes one"""
    (tmp_path / "record.json").write_text(json.dumps(dict(attrs=made.RECORD)))
    return str(tmp_path / "record.json")


HOLDS = pytest.mark.parametrize("hold, dx, dy", [(0, 0, 0), (90, -200, 200), (180, 0, 0), (270, -200, 200)])


def close(got, wanted, off):
    """whether a JSON answer has these numbers"""
    assert {k: got[k] for k in wanted} == {k: pytest.approx(v, abs=off) for k, v in wanted.items()}


@HOLDS
def test_a_point_in_the_house(typed, record, hold, dx, dy):
    """2 ft to the right and 2 up on the wall 10 ft ahead: 108 ** .5 ft away, 6 over the floor, and 5 before the wall y = 42"""
    got = json.loads(typed(made.room(made.in_the_room(hold=hold)), "point", 1, 959.5 + dx, 439.5 + dy, "--place", record))
    assert got["units"].startswith("feet, in the house") and got["position"] == pytest.approx([10, 37, 7], abs=.003) and got["normal"] == pytest.approx([1, 0, 0], abs=.003)
    close(got, dict(distance=10.392, above_floor=6), .004)
    assert got["surface_is"] == "wall" and [w["distance"] for w in got["walls"]][:2] == pytest.approx([0, 5], abs=.004) and got["walls"][1]["normal"] == pytest.approx([0, -1, 0], abs=.001)
    assert got["floor"]["number"] == 2 and got["floor"]["others"] == pytest.approx([-3], abs=.001)


def test_the_same_point_in_metres_of_the_capture(typed):
    got = json.loads(typed(made.room(), "point", 1, 959.5, 439.5))
    assert got["units"].startswith("metres, y up") and got["position"] == pytest.approx([.6096, .6096, -3.048], abs=.001) and got["normal"] == pytest.approx([0, 0, 1], abs=.001)
    close(got, dict(distance=3.168, above_floor=1.829), .001)


@HOLDS
def test_a_chest_in_the_house(typed, record, hold, dx, dy):
    """2 x 3 ft and 2.5 high, a foot from the wall behind it, from 10 ft before it and 6 over the floor. Its front goes from 719.5 to 959.5 and down to 1079.5, and its top begins at 832.8. The depth right at its edges is left out"""
    s = made.room(made.in_the_room(eye=(23, 35, 7), target=(13, 35, 7), hold=hold, grid=(400, 300)))
    got = json.loads(typed(s, "box", 1, 705 + dx, 820 + dy, 975 + dx, 1090 + dy, "--place", record))
    close(got, dict(width=3, depth=2, height=2.5, top_above_floor=2.5, bottom_above_floor=0, distance_from_camera=11.993), .25)
    assert got["center"] == pytest.approx([12, 35.5, 2.25], abs=.12) and np.min(got["corners"], 0) == pytest.approx([11, 34, 1], abs=.25) and np.max(got["corners"], 0) == pytest.approx([13, 37, 3.5], abs=.25)
    assert got["stands_on_floor"] and [w["distance"] for w in got["walls"]][:2] == pytest.approx([1, 5], abs=.25) and "edge" not in got["note"]


def test_a_box_that_the_photo_cuts_off_says_so():
    note = made.room().stills["0001"].measure_box(675, 720, 1040, 1199)["note"]
    assert "touches the edge of the photo" in note


@HOLDS
def test_a_picture_on_the_wall_in_the_house(typed, record, hold, dx, dy):
    """3 ft wide and 2 high, from y 35 to 38 and z 5 to 7 on the wall x = 10: corner by corner from the top left"""
    corners = [(799.5, 439.5), (1039.5, 439.5), (1039.5, 599.5), (799.5, 599.5)]
    got = json.loads(typed(made.room(made.in_the_room(hold=hold)), "quad", 1, *[v for x, y in corners for v in (x + dx, y + dy)], "--place", record))
    close(got, dict(width=3, height=2, bottom_above_floor=4, distance_from_camera=10.161), .01)
    assert np.allclose(got["corners"], [[10, 35, 7], [10, 38, 7], [10, 38, 5], [10, 35, 5]], atol=.01) and got["center"] == pytest.approx([10, 36.5, 6], abs=.01) and got["wall"]["normal"] == pytest.approx([1, 0, 0], abs=.001)
    assert "doubt" not in got and got["fit"]["rough"] < .01


@pytest.mark.parametrize("words", [("point", "0002", 9, 9), ("box", "0002", 1, 1, 99, 99), ("quad", "0002", 1, 1, 9, 1, 9, 9, 1, 9)])
def test_a_place_does_not_hold_for_another_world(typed, record, words):
    s = made.room(made.in_the_room(), made.in_the_room("0003"), made.in_the_room("0002", world="w-b"))
    assert "the two are not joined" in typed(s, *words, "--place", record)


def test_the_drift_in_a_place_moves_the_photo(typed, tmp_path):
    """the record says that all was 1 ft farther along x than the phone thought"""
    (tmp_path / "record.json").write_text(json.dumps({**made.RECORD, "frame_moves": [dict(second=0, x=1), dict(second=9, x=1)]}))
    got = json.loads(typed(made.room(), "point", 1, 959.5, 439.5, "--place", tmp_path / "record.json"))
    assert got["position"] == pytest.approx([11, 37, 7], abs=.003)


HERE = "the place"                                                         # what --place FILE becomes


@pytest.mark.parametrize("words, function, given", [
    (("start", "OUT"), "roomcapture.start", ("OUT",)), (("info",), "roomcapture.say_info", ()), (("marks",), "roomcapture.say_marks", ()), (("floors",), "roomcapture.say_floors", ()),
    (("views", "OUT", "--sheet"), "roomcapture.write_views", ("OUT", True)), (("views",), "roomcapture.write_views", ("made-up.views", False)),
    (("point", "0001", 1, 2, 3, 4, "--on", "z=4", "--place", "FILE"), "measure.points", ([("0001", 1, 2), ("0001", 3, 4)], HERE, "z=4")), (("point", "0001", 1, 2, 3, 4), "measure.points", ([("0001", 1, 2), ("0001", 3, 4)], None, None)),
    (("point", "0001", 1, 2, "--on", "depth"), "measure.points", ([("0001", 1, 2)], None, "depth")), (("point", "--each", "0001", 1, 2, "0002", 3, 4, "--place", "FILE"), "measure.points", ([("0001", 1, 2), ("0002", 3, 4)], HERE, None)),
    (("point", "--each", "0001", 1, 2, "--model", "a.glb", "--model", "b.glb", "--place", "FILE"), "over.say_behind", ([("0001", 1, 2)], HERE, ["a.glb", "b.glb"])),
    (("point", "0001", 1, 2, "--model", "a.glb", "--place", "FILE"), "over.say_behind", ([("0001", 1, 2)], HERE, ["a.glb"])), (("point", "--join", "0001", 1, 2, "0002", 3, 4, "--place", "FILE"), "measure.join", ([("0001", 1, 2), ("0002", 3, 4)], HERE)),
    (("crop", "OUT.jpg", "0001", 1, 2, 3, 4, "--grid"), "measure.crop", ("OUT.jpg", ["0001", "1", "2", "3", "4"], True)), (("over", "OUT.jpg", "a.glb", "0001", "--place", "FILE"), "over.over", ("OUT.jpg", ["a.glb", "0001"], HERE)),
    (("sees", "OUT", 1, 2, 3, "--place", "FILE"), "measure.sees", ("OUT", (1, 2, 3), HERE)), (("path", "1-2", 5, "--place", "FILE"), "roomcapture.say_path", ([1, 2, 5], HERE)), (("map", "OUT.png"), "roomcapture.write_map", ("w-a", "OUT.png")),
    (("map", "OUT.png", "w-b"), "roomcapture.write_map", ("w-b", "OUT.png")), (("depth", "OUT"), "depthview.run", ("OUT", "w-a", dict(at=None, near=None))), (("depth", "OUT", "w-b"), "depthview.run", ("OUT", "w-b", dict(at=None, near=None))), (("frames", "OUT", 5, "1-2", "--sheet"), "roomcapture.write_frames", ("OUT", [5, 1, 2], True))])
def test_each_command_passes_on_what_was_typed(typed, monkeypatch, tmp_path, words, function, given):
    monkeypatch.chdir(tmp_path)
    s, got, module = made.capture(made.still("0001"), made.still("0003"), made.still("0002", world="w-b")), [], function.partition(".")
    monkeypatch.setattr(importlib.import_module(module[0]), module[2], lambda *a, **k: got.append((*a, k) if k else a))
    monkeypatch.setattr("place.load", lambda path, of: (path, of is s) == ("FILE", True) and HERE)
    assert "error" not in typed(s, *words)
    assert got == [(s, *given)]


def test_depth_of_one_place(typed, monkeypatch):
    """8 ft around the place of a photo, in the world of that photo, or as many as are given; or around a spot"""
    s, got = made.capture(made.still("0001"), made.still("0003"), made.still("0002", world="w-b")), []
    monkeypatch.setattr("depthview.run", lambda s, out, world, at, near: got.append((out, world, at and (at[0].id, at[1]), near)))
    for words in (("--at", "0002"), ("--at", 1, 12.5), ("--near=-3,2.5,6",)):
        assert "error" not in typed(s, "depth", "OUT", *words)
    assert got == [("OUT", "w-b", ("0002", 8.), None), ("OUT", "w-a", ("0001", 12.5), None), ("OUT", "w-a", None, (-3., 2.5, 6.))]
    for words, why in ((("--at", 1, "--near", "1,2,3"), "one place at a time"), (("--at", 1, 2, 3), "one place at a time"), (("w-a", "--at", 2), "photo 0002 is in world w-b"), (("--at", 1, 101), "1 to 100"), (("--at", 1, .5), "1 to 100"), (("--near", "1,2"), "is no place"), (("--near", "1,2,nan"), "is no distance")):
        assert why in typed(s, "depth", "OUT", *words)
    assert len(got) == 3


def test_walls_gets_all_that_was_typed(typed, monkeypatch):
    got = []
    monkeypatch.setattr("walls.run", lambda s, a: got.append(a))
    typed(made.capture(), "walls", "OUT", "--house", "home", "--level", "main", "--room", "a", "--turn", 90, "--world", "w-b", "--scale", 1.5, "--place", "FILE")
    a, = got
    assert (str(a.out), str(a.house), a.level, a.room, a.turn, a.world, a.scale, a.place) == ("OUT", "home", "main", "a", 90, "w-b", 1.5, "FILE")
    typed(made.capture(), "walls", "OUT")
    assert (got[1].house, got[1].turn, got[1].place, got[1].scale) == (None, None, None, 1.006)


def test_the_cloud_of_a_world_is_written(typed, tmp_path):
    s = made.capture(made.still("0001", boxes=[WALL], picture=np.full((300, 400, 3), 9)), made.still("0002", world="w-b", picture=np.full((300, 400, 3), 9)))
    assert int(typed(s, "cloud", tmp_path / "c.ply", "w-a").split()[0]) > 1000 and typed(s, "cloud", tmp_path / "d.ply", "w-b") == "0 points\n"


def test_info_in_numbers(typed):
    """a photo that turned by .1 rad in a second, over .1 s, with a lens of 300 pixels: 3 pixels; and an axes check that is off by 5"""
    row = made.still("0001", boxes=[WALL], check=dict(world=[0, 0, -2], arkit_px=[202.5, 153.5]))
    row["stills/0001.json"]["photo"]["exposure_s"] = .1
    said = typed(made.capture(row, made.still("0002", world="w-b", placement_trusted=False), planes_json=KNOWN["planes_json"]), "info")
    first, second = (l for l in said.splitlines() if l.startswith("  000"))
    assert "smear~3px" in first and "NO DEPTH" not in first and "NOT TRUSTED" not in first and "NO DEPTH" in second and "NOT TRUSTED" in second
    assert "2 stills, 0 presses" in said and "1 stills, 0 mesh faces, 1 walls, floor y=0.0" in said and "5.00 px worst" in said and "do not trust positions" in said


def test_the_marks_are_in_feet(typed):
    s = made.capture(made.still(hit=dict(position=[0, 0, -3.048], distance=3.048, surface="wall")), events_jsonl=[dict(t=1, type="press", still="0001")])
    assert "1. t=1.0 still 0001" in (said := typed(s, "marks")) and "wall 10.00 ft away" in said


def test_the_floors_and_what_each_press_is_over(typed):
    """a press over a large step that is .5 m higher than the largest floor"""
    step = made.level("step", .5, 3, -3, 6, 3)
    s = made.capture(made.still("0001", T=made.look((4, 1.9, 2), (4, 1, 0)), hit=dict(position=[4, 1.5, 0], distance=2.)), made.still("0002", T=made.look((0, 1.4, 2), (0, 1, 0)), hit=dict(position=[0, 1.5, 0], distance=2.)), planes_json=[KNOWN["planes_json"][0], step])
    said = typed(s, "floors")
    assert "y=0.000 (36.0 m2, the largest), y=0.500 (18.0 m2)" in said and "1 of the presses are over another floor" in said
    assert "0001: over the largest floor 1.500 m, over the one under it 1.000 m   DIFFERENT by -0.500 m" in said and "0002: over the largest floor 1.500 m, over the one under it 1.500 m\n" in said


def test_the_words_of_fuse_in_any_order(typed, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(fusion, "kept", lambda s, world, **more: asked.append((world, more["rate"], more["stills"], more["colours"])))
    monkeypatch.setattr(fusion, "write_cloud", lambda *_: None)
    for words in (("stills", "w-a"), ("w-a", "color", "rate=2.5"), ()):
        typed(made.capture(made.still()), "fuse", tmp_path / "new" / "c.ply", *words)
    assert asked == [("w-a", None, True, False), ("w-a", 2.5, False, True), ("w-a", None, False, False)] and (tmp_path / "new").is_dir()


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


@pytest.mark.parametrize("code, says", [(None, "NOT MADE\nno floor was seen\nstopped, as it was not done after 10 minutes"), (-9, "NOT MADE\nno floor was seen\nthe computer stopped it, most likely as there was no memory left"), (1, "NOT MADE\nno floor was seen\n"), (0, "walls.png\nno floor was seen\n"), ("no floor", "NOT MADE\nno floor was seen\n")])
@pytest.mark.parametrize("cores", [1, 2])
def test_start_says_what_was_not_made(typed, monkeypatch, tmp_path, code, says, cores):
    """The photos are made, and the walls as the case has it; the programs are stand-ins. How far one is comes at once, and what it says when it is done"""
    asked = []

    def limited(call, limit, told, stop):
        part = call[call.index("walk.zip") - 1]
        asked.append((part, call[call.index("walk.zip") + 1:], limit, stop.is_set()))
        for line in ("2 stills\n",) if part == "views" else (".. depth maps: 200 of 400\n", "no floor was seen\n"):
            told(line)
        if code != "no floor" or part == "views":
            file = out / dict(views="views/sheet.jpg", walls="walls/walls.png")[part]
            file.parent.mkdir(parents=True)
            file.touch()
        return code if part == "walls" and code != "no floor" else 0
    monkeypatch.setattr(rc, "limited", limited)
    monkeypatch.setattr(rc.needs, "cores", lambda: cores)
    monkeypatch.setattr(rc.needs, "memory", lambda: 4e9)
    s, out = made.capture(made.still()), tmp_path / "out"
    s.path = "walk.zip"
    said = typed(s, "start", out)
    assert sorted(asked) == [("views", [str(out / "views"), "--sheet"], 600, False), ("walls", [str(out / "walls")], 600, False)]
    assert f"single ones: {out / 'views/sheet.jpg'}\n2 stills" in said and "the walls, in feet: " in said and says in said and "\n   walls: depth maps: 200 of 400\n" in said
    assert ("at the same time" in said, "-- now: views and walls" in said, "one after the other" in said) == (cores == 2, cores == 2, cores == 1)


@pytest.mark.parametrize("depth, seconds", [(0, 600), (44_000_000, 1800), (990_000_000, 3600)])
def test_a_long_walk_has_more_time(monkeypatch, tmp_path, depth, seconds):
    """10 minutes, and 5 more for each minute of the walk, which is 11 MB of depth; an hour at the most"""
    s, limits = made.capture(made.still()), []
    s._size["depth.bin"] = depth
    monkeypatch.setattr(rc, "limited", lambda call, limit, *_: limits.append(limit) or 0)
    rc.start(s, str(tmp_path))
    assert limits == [seconds] * 2


def test_who_stops_start_stops_its_parts(monkeypatch, tmp_path):
    """one part is interrupted, the other is told to stop: it would go on for 10 s"""
    told = []

    def limited(call, limit, say, stop):
        if "views" in call:
            raise KeyboardInterrupt
        told.append(stop.wait(10))
    monkeypatch.setattr(rc, "limited", limited)
    monkeypatch.setattr(rc, "together", lambda *_: True)
    with pytest.raises(KeyboardInterrupt):
        rc.start(made.capture(made.still()), str(tmp_path))
    assert told == [True]


@pytest.mark.parametrize("part", [True, False])
def test_a_part_ends_its_group_when_nobody_holds_its_pipe(monkeypatch, part):
    """told first, and after 5 s killed. A command that somebody typed does not look at its input. All that it calls is a stand-in, and the thread runs at once"""
    did = []
    monkeypatch.setattr(rc.signal, "getsignal", lambda s: None)
    monkeypatch.setattr(rc.os, "read", lambda n, most: did.append(f"read {n}") or b"")
    monkeypatch.setattr(rc.os, "killpg", lambda group, how: did.append((group, how.name)))
    monkeypatch.setattr(rc.threading, "Event", lambda: types.SimpleNamespace(wait=did.append))
    monkeypatch.setattr(rc.threading, "Thread", lambda target, daemon: types.SimpleNamespace(start=target) if daemon else None)
    monkeypatch.setenv(rc.PART, "1") if part else monkeypatch.delenv(rc.PART, raising=False)
    rc.ends_well()
    assert did == (["read 0", (0, "SIGTERM"), 5, (0, "SIGKILL")] if part else []) and rc.PART not in rc.os.environ      # what it starts itself is no part


def test_a_second_that_is_no_number(typed):
    with pytest.raises(SystemExit, match="no number"):
        list(rc.camera_path(walked(), [float("nan")], None))


def walked():
    """Three seconds of a walk to +x that looks along -z, and a photo long after"""
    return made.capture(made.still("0001", t=17.1), made.still("0002", t=60., T=made.look((9, 0, 0), (10, 0, 0))), **made.frames(*[(17 + i / 2, made.look((i / 2, 0, 0), (i / 2, 0, -1)), None) for i in range(5)]))


def test_the_path_second_by_second(typed):
    said = typed(walked(), "path", "17-19", 19.4, 19.6, 900).splitlines()
    assert len(said) == 7 and "metres" in said[0] and "photo 0001" in said[1] and ["no pose" in line for line in said[4:]] == [False, True, True]      # half a second off at the most
    assert [float(v) for v in said[3].split()[:5]] == [19, 2, 0, 0, 90]


def test_the_path_in_the_house(typed, record):
    """The phone went along its own +x, which is +y of the house, by 1 m in a second; it looked along -x of the house"""
    said = typed(walked(), "path", 17, 18, "--place", record).splitlines()
    assert "feet of the house" in said[0] and [[float(v) for v in line.split()[1:6]] for line in said[1:]] == [[20, 35, 5, 180, 0], [20, 38.28, 5, 180, 0]]


def test_a_mark_whose_distance_is_nought_has_none(typed):
    s = made.capture(made.still(hit=dict(position=[0, 0, 0], distance=0.)), events_jsonl=[dict(t=1, type="press", still="0001")])
    assert "no distance: no depth recorded" in typed(s, "marks")


def test_which_way_a_camera_looked(typed):
    """to the right and half down: 0 degrees in the plan of the capture, where 90 is ahead"""
    s = made.capture(made.still(t=5., T=made.look((1, 2, 3), (2, 1, 3))))
    assert typed(s, "path", 5).splitlines()[1].split()[:6] == ["5.0", "1.00", "2.00", "3.00", "0", "-45"]


def test_the_path_without_times_has_every_photo(typed):
    said = typed(walked(), "path")
    assert [line.split("   ")[1:] for line in said.splitlines() if "no record" in line] == [["to 59.0: no record"]] and said.splitlines()[-2].split()[0] == "20.0"      # one line for the 40 s between
    assert "photo 0001" in said and "photo 0002" in said and [float(v) for v in said.splitlines()[-1].split()[:5]] == [60, 9, 0, 0, 0]


def test_a_capture_without_a_path(typed):
    assert "no record of where the camera was" in typed(made.capture(), "path").splitlines()[-1]
