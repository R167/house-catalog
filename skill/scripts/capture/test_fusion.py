"""fusion.py: the recording of every frame, the depth maps put together, and the cloud that is kept beside the capture."""
import contextlib
import fcntl
import os
import tempfile
import types
import zipfile
import zlib

import numpy as np
import pytest
from PIL import Image

import fusion
import made
import synth
from checked import Broken
from roomcapture import Camera


# ---- a block of depth.bin

def block(w, h, body):
    return b"RCD1" + np.array([w, h], "<u2").tobytes() + np.array([len(body)], "<u4").tobytes() + body


def test_a_block_by_hand():
    """3 x 1 pixels: 2.000, 2.001 and 1.999 m, as steps of +2000, +1 and -2 that are kept as 4000, 2 and 3"""
    z, conf = fusion.unpack_depth(block(3, 1, zlib.compress(bytes([2, 1, 0, 4000 & 255, 2, 3, 4000 >> 8, 0, 0]))))
    assert np.allclose(z, [[2, 2.001, 1.999]]) and conf.tolist() == [[2, 1, 0]]


def test_depth_comes_back_as_it_was():
    z, conf = np.random.default_rng(1).uniform(.3, 6, (12, 16)), np.arange(192, dtype="u1").reshape(12, 16) % 3
    z[0, 0] = np.nan
    got, its = fusion.unpack_depth(synth.pack(z, conf))
    assert np.isnan(got[0, 0]) and np.nanmax(abs(got - z)) <= .00051 and (its == conf).all()


GOOD = zlib.compress(bytes(3 * 256 * 192))


@pytest.mark.parametrize("bad, why", [(block(60000, 60000, GOOD), "impossible size"), (block(0, 9, GOOD), "impossible size"), (block(256, 192, zlib.compress(bytes(1000))), "wrong size"),
                                      (block(256, 192, GOOD[:-5]), "wrong size"), (block(256, 191, GOOD), "wrong size"), (b"RCD2" + bytes(8) + GOOD, "not a depth block")])
def test_a_block_that_the_app_does_not_write(bad, why):
    with pytest.raises(ValueError, match=why):
        fusion.unpack_depth(bad)


def test_a_block_is_not_unpacked_beyond_its_size(monkeypatch):
    asked, real = [], zlib.decompressobj

    class Watched:
        def __init__(self):
            self.d = real()

        def decompress(self, data, most):
            asked.append(most)
            return self.d.decompress(data, most)
        eof = property(lambda self: self.d.eof)
    monkeypatch.setattr(fusion.zlib, "decompressobj", Watched)
    with pytest.raises(ValueError, match="wrong size"):
        fusion.unpack_depth(block(256, 192, zlib.compress(bytes(3_000_000))))
    assert asked == [3 * 256 * 192 + 1]


def test_a_broken_block_leaves_out_its_depth_and_says_so():
    files = made.files(**made.frames((1., np.eye(4), WALL), (2., np.eye(4), WALL)))
    files["depth.bin"] = bytes(20) + files["depth.bin"][20:]
    s = made.session(files)
    st = fusion.Stream(s)
    assert st.depth(st.rows[0]) is None and st.depth(st.rows[1]) is not None and "t=1.00 is cut off or broken" in s.problems[0]


# ---- the rows of the recording

WALL = [([-9, -9, -3], [9, 9, -2])]


def shifted(x):
    T = np.eye(4)
    T[0, 3] = x
    return T


def test_the_lens_is_written_once_and_known_in_every_row():
    s = made.capture(**made.frames((1., np.eye(4), WALL), (2., np.eye(4), None)))
    rows = fusion.Stream(s).rows
    assert sum(b'"K"' in line for line in s.read("frames.jsonl").splitlines()) == 1 and [r["K"] for r in rows] == [made.LENS] * 2
    cam = fusion.Stream(s).camera(rows[1], 200, 150)
    assert np.allclose(cam.K, [[150, 0, 99.5], [0, 150, 74.5], [0, 0, 1]])           # half the size: the middle stays the middle


def corrected(events=()):
    """The phone found out by the photo of second 3 that it was .1 m off, and not yet by that of second 1"""
    a, b = made.still("0001", t=1.), made.still("0002", t=3., T=np.eye(4))
    a["stills/0001.json"]["photo"]["T_refined"] = np.eye(4).tolist()
    b["stills/0002.json"]["photo"]["T_refined"] = shifted(.1).tolist()
    return fusion.Stream(made.capture(a, b, **made.frames(*[(t, np.eye(4), None) for t in np.arange(0, 4, .5)]), events_jsonl=list(events)))


def test_what_was_corrected_later_blends_in_between_two_photos():
    st = corrected()
    assert np.allclose([st.camera(r).origin[0] for r in st.rows], [0, 0, 0, .025, .05, .075, .1, .1])


def test_what_was_corrected_at_a_pin_counts_too():
    pins = [dict(t=1., world="w-a", T=np.eye(4).tolist(), T_refined=np.eye(4).tolist()), dict(t=3., world="w-a", T=np.eye(4).tolist(), T_refined=shifted(.1).tolist()), dict(t=3., world="w-a", T=np.eye(4).tolist(), T_refined=None)]
    st = fusion.Stream(made.capture(**made.frames(*[(t, np.eye(4), None) for t in (1., 2., 3.)]), pins_json=pins))
    assert np.allclose([st.camera(r).origin[0] for r in st.rows], [0, .05, .1])


def test_a_photo_that_was_taken_while_turning_counts_little():
    s = made.capture(made.still("0001", boxes=WALL, turn_rps=.1), made.still("0002", boxes=WALL, turn_rps=3.))
    still, turning = (m.points()[2].sum() for m in fusion.still_maps(s, "w-a"))
    assert turning / still == pytest.approx(.1)


def test_a_jump_belongs_to_one_side_only():
    st = corrected([dict(t=2.4, type="pose_jump", world="w-a")])
    assert np.allclose([st.camera(r).origin[0] for r in st.rows], [0, 0, 0, 0, 0, .1, .1, .1])


def test_a_jump_that_nobody_wrote_down_is_found_in_the_path():
    """the phone's own poses move by .1 m from second 2 to 2.5: before that the correction is that of the first photo"""
    a, b = made.still("0001", t=1.), made.still("0002", t=3.)
    a["stills/0001.json"]["photo"]["T_refined"] = np.eye(4).tolist()
    b["stills/0002.json"]["photo"]["T_refined"] = shifted(.1).tolist()
    s = made.capture(a, b, **made.frames(*[(t, shifted(0 if t < 2.4 else -.1), None) for t in np.arange(0, 4, .5)]))
    st = fusion.Stream(s)
    assert [st.camera(r).origin[0] for r in st.rows] == pytest.approx([0] * 8)


def test_maps_of_the_recording():
    """one a third of a second; what was seen while the phone was lost or turned fast is left out"""
    turned = made.look((0, 0, 0), (1, 0, -1))
    files = made.frames(*[(t / 3, turned if t == 9 else np.eye(4), WALL) for t in range(18)])
    files["frames.jsonl"][4]["tracking"] = "limited"
    s = made.capture(**files)
    every, half = (list(fusion.stream_maps(s, "w-a", rate=r)) for r in (None, 1.5))
    assert [round(3 * m.t) for m in every] == [t for t in range(18) if t not in (4, 9, 10)]
    assert .4 < len(half) / len(every) < .65 and np.nanmedian(every[0].z) == pytest.approx(2, abs=.001)
    assert not list(fusion.stream_maps(s, "w-b"))


def test_the_map_of_a_photo_that_was_corrected_later():
    """by half a metre; and its picture comes with a lens of its own size"""
    row = made.still(boxes=WALL, picture=np.full((300, 400, 3), 100))
    row["stills/0001.json"]["photo"]["T_refined"] = shifted(.5).tolist()
    m, = fusion.still_maps(made.capture(row), "w-a")
    im, cam = m.picture()
    assert np.allclose(m.cam.origin, [.5, 0, 0]) and np.allclose(cam.origin, [.5, 0, 0]) and im.shape == (300, 400, 3) and np.allclose(cam.K, made.LENS)


def test_the_picture_of_a_large_photo_is_read_smaller(monkeypatch):
    """a quarter of the size: the lens too, and the middle stays the middle"""
    m, = fusion.still_maps(made.capture(made.still(boxes=WALL, **{**made.LARGE, "picture": np.zeros((3024, 4032, 3))})), "w-a")
    im, cam = m.picture()
    assert im.shape == (1512, 2016, 3) and np.allclose(cam.K, [[1008, 0, 1007.5], [0, 1008, 755.5], [0, 0, 1]])


@pytest.mark.parametrize("n", ["../../x", -1, 1000, None])
def test_a_video_by_something_else_than_its_number(n):
    st = fusion.Stream(made.capture())
    assert st.video_file(7) == "video/007.mov"
    with pytest.raises(Broken):
        st.video_file(n)


@pytest.fixture
def filmed(monkeypatch):
    """A recording with a picture each .1 s, all grey but that of second 1.2, and the phone held upright"""
    s = made.capture(**made.frames(*[(t / 10, made.look((0, 0, 0), (0, 0, -1), 90), None) for t in range(40)], video=True))

    def pictures(self, rows, width=None):
        for r in rows:
            im = np.full((300, 400, 3), 120, "u1")
            if r["t"] == 1.2:
                im[::4] = 0
            yield r, im
    monkeypatch.setattr(fusion.Stream, "pictures", pictures)
    return s


def test_the_sharpest_picture_near_a_time_is_written_upright(filmed, tmp_path):
    a, b = fusion.save_frames(filmed, str(tmp_path), [1.1, 900.])
    assert (a["t"], a["asked"], a["turned_cw_deg"], b["t"]) == (1.2, 1.1, 90, 3.9) and Image.open(a["file"]).size == (300, 400)


@pytest.mark.parametrize("hold", [0, 90, 180, 270])
def test_how_a_picture_is_turned_to_be_upright(hold):
    assert fusion.turned(Camera(made.LENS, made.look((0, 0, 0), (3, .5, -1), hold), 400, 300)) == hold


def test_frames_have_the_pose_that_was_corrected(monkeypatch, tmp_path):
    """by the photos of seconds 1 and 3 it was .1 m off at the end, and half of that at second 2"""
    a, b = made.still("0001", t=1.), made.still("0002", t=3.)
    for i, (row, x) in enumerate(((a, 0), (b, .1)), 1):
        row[f"stills/000{i}.json"]["photo"]["T_refined"] = shifted(x).tolist()
    s = made.capture(a, b, **made.frames(*[(t, np.eye(4), None) for t in np.arange(0, 4, .5)], video=True))
    monkeypatch.setattr(fusion.Stream, "pictures", lambda self, rows, width=None: ((r, np.zeros((300, 400, 3), "u1")) for r in rows))
    got = fusion.save_frames(s, str(tmp_path), [1., 2., 3.])
    assert np.allclose([np.array(m["T"])[:3, 3] for m in got], [[0, 0, 0], [.05, 0, 0], [.1, 0, 0]]) and [m["K"] for m in got] == [made.LENS] * 3


def test_a_capture_without_a_video(tmp_path):
    with pytest.raises(SystemExit, match="no video"):
        fusion.save_frames(made.capture(), str(tmp_path), [1.])


def test_sharpness():
    sharp = np.random.default_rng(1).integers(0, 255, (480, 640, 3), "u1")
    soft = np.asarray(Image.fromarray(sharp).resize((80, 60)).resize((640, 480)))
    assert fusion.sharpness(sharp) > 5 * fusion.sharpness(soft)


# ---- one map

def depth_map(T, boxes, t=0., noise=0., picture=None, rng=np.random.default_rng(5)):
    K = made.small(made.LENS, (400, 300), 160, 120)
    z = made.seen(K, T, 160, 120, boxes)
    m = fusion.Map(t, Camera(K, T, 160, 120), z + rng.normal(0, noise, z.shape), np.full(z.shape, 2), None)
    m.picture = lambda: None if picture is None else (np.full((120, 160, 3), picture, "u1"), m.cam)
    return m


def test_the_points_of_a_map_face_it():
    m = depth_map(np.eye(4), WALL)
    p, n, w = m.points()
    assert len(p) > 15000 and np.allclose(p[:, 2], -2, atol=.001) and np.allclose(n, [0, 0, 1], atol=.01)
    slanted, _, v = depth_map(made.look((0, 0, 0), (1, 0, -1)), WALL).points()
    middle = lambda p, w: (w * (.004 + .002 * p[:, 2] ** 2) ** 2)[np.linalg.norm(p[:, :2], axis=1) < .1].mean()      # without what the distance does
    assert middle(slanted, v) / middle(p, w) == pytest.approx(.5 ** .5, abs=.02)                                  # what is seen square counts for more


def test_a_map_leaves_out_edges_and_what_is_far_or_unsure():
    z = np.full((48, 64), 2.)
    z[:, 32:], z[:, :8] = 2.15, 6.
    conf = np.full(z.shape, 2)
    conf[40:] = 1
    p, _, _ = fusion.Map(0, Camera([[50, 0, 31.5], [0, 50, 23.5], [0, 0, 1]], np.eye(4), 64, 48), z, conf, None).points()
    x, y = p[:, 0] / -p[:, 2] * 50 + 31.5, p[:, 1] / p[:, 2] * 50 + 23.5
    assert x.min() > 9.5 and y.max() < 38.5 and not (abs(x - 31.5) < 1.4).any() and np.unique(np.round(-p[:, 2].astype(float), 2)).tolist() == [2, 2.15]


# ---- cells

def test_the_mean_of_a_cell():
    c = fusion.Cells(.1)
    up, side = [0, 1., 0], [1., 0, 0]
    c.add(np.array([[.01, .01, .01], [.03, .05, .01], [.52, 0, 0]]), np.array([up, up, up]), np.array([1., 3., 1.]))
    c.add(np.array([[.01, .01, .01], [.01, .01, .01]]), np.array([up, side]), np.array([4., 1.]))
    p, n, w = c.means()
    assert sorted(w) == [1, 1, 8] and sorted(c.n) == [1, 1, 2]                # a corner's two directions stay apart, and maps are counted, not points
    i = int(np.argmax(w))
    assert np.allclose(p[i], [(.01 + .09 + .04) / 8, (.01 + .15 + .04) / 8, .01]) and np.allclose(n[i], up)


def test_the_direction_of_a_cell_is_the_weighted_mean():
    """(0, 1, 0) once and (0, .8, .6) three times: (0, 3.4, 1.8), which is 3.847 long"""
    c = fusion.Cells(.1)
    c.add(np.full((2, 3), .05), np.array([[0, 1., 0], [0, .8, .6]]), np.array([1., 3.]))
    assert np.allclose(c.means()[1], [[0, .8838, .4679]], atol=.0002)


def test_the_two_sides_of_a_board_are_two_cells():
    p, n = np.full((3, 3), .05), np.array([[0, 0, 1.], [0, 0, -1.], [.1, 0, .99]])
    a, b, c = fusion.keys(p, .1, n)
    assert a != b and a == c and len(set(fusion.keys(p, .1))) == 1


def test_cells_hold_more_than_a_batch(monkeypatch):
    monkeypatch.setattr(fusion.Cells, "BATCH", 100)
    c, p = fusion.Cells(1.), np.c_[np.arange(70) + .5, np.zeros((70, 2))]
    for i in range(8):
        c.add(p + [35 * (i % 4), 0, 0], np.tile([0, 1., 0], (70, 1)), np.ones(70))
    assert len(c.k) == 175 and c.v[:, 0].sum() == 560 and c.n.sum() == 560


def test_a_surface_is_the_mean_of_what_lies_around():
    p = np.random.default_rng(1).uniform(0, .4, (4000, 3)) * [1, 0, 1] + [0, .01, 0]
    p[:, 1] += np.resize([-.004, .004], 4000)
    around = fusion.Surface(p, np.tile([0, 1., 0], (4000, 1)), np.ones(4000))
    c, n, w = around.near(np.array([[.2, .012, .2], [3., 0, 3.]]), np.array([[0, 1., 0], [0, 1, 0]]))
    assert np.allclose(c[0], [.2, .01, .2], atol=.004) and np.allclose(n[0], [0, 1, 0]) and w[0] > 50 and w[1] == 0


def test_strays_have_no_crowd():
    p = np.r_[np.random.default_rng(1).uniform(0, .05, (30, 3)), [[2., 2, 2]]]
    n = fusion.crowd(p, np.ones(31))
    assert (n[:30] == 30).all() and n[30] == 1


def test_who_sees_a_point_and_who_sees_through_it():
    maps = [depth_map(shifted(x), WALL) for x in (0, .1, .2)]
    yes, no = fusion.seen_through(np.array([[0, 0, -2.], [0, 0, -1.], [0, 0, -3.], [0, 0, 1.]]), maps)
    assert yes.tolist() == [3, 0, 0, 0] and no.tolist() == [0, 3, 0, 0]          # on the wall, before it, behind it, behind the cameras


def test_a_point_takes_its_colour_from_the_picture_that_shows_it_best():
    far, near = depth_map(shifted(0), WALL, picture=(200, 0, 0)), depth_map(np.array([[1., 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, -1], [0, 0, 0, 1]]), WALL, picture=(0, 200, 0))
    P, C = np.array([[0, 0, -2.], [1.2, 0, -2.], [0, 0, -2.5]]), np.full((3, 3), 9.)
    for maps in ((far, near), (near, far)):
        fusion.recolour(P, np.tile([0, 0, 1.], (3, 1)), C, [(1., m, m.picture()) for m in maps])
        assert C.tolist() == [[0, 200, 0], [200, 0, 0], [9, 9, 9]]                # the second is outside of the near picture, the third behind the wall


def test_the_picture_goes_with_its_map_when_that_is_moved():
    """The picture was taken from .5 m to the right of the map's camera, and the map was found to belong .1 m to the right: a point at 1 m to the right, 2 m away, is .4 m from the picture's middle, which is 24 of its pixels"""
    m = depth_map(np.eye(4), WALL)
    columns = np.broadcast_to(np.arange(160)[None, :, None], (120, 160, 3)).astype("u1")
    m.T = np.array(shifted(.1), float)
    c, w = fusion.paint(m, np.array([[1.004, 0, -2.]]), (columns, Camera(m.cam.K, shifted(.5), 160, 120)))
    assert c[0].tolist() == [104, 104, 104] and w[0] > 0


# ---- put together

@pytest.fixture(scope="module")
def cloud():
    """A corner of a room, 2.4 m wide, with a red box, from 12 places, with noise; somebody stands in it at first"""
    room = [([-9, -1.5, -9], [9, -1, 9]), ([-9, -9, -3], [9, 9, -2]), ([1.2, -9, -9], [3, 9, 9]), ([-3, -9, -9], [-1.2, 9, 9])]
    who = [([-.4, -1, -1.6], [-.1, .4, -1.4])]
    maps = [depth_map(made.look((.3 * np.sin(i), .1 * np.cos(i), .3), (.1 * np.cos(2 * i), -.3, -2)), room + who * (i < 3), t=i / 3, noise=.003, picture=(180, 90, 30)) for i in range(12)]
    return fusion.put_together(maps, fusion.VOXEL, True)


def test_walls_lie_where_they_are_and_are_thin(cloud):
    p, n = cloud["p"], cloud["n"]
    left, right, back = (p[(n @ d > .97) & (abs(p[:, 1]) < .8)] for d in ([1, 0, 0], [-1, 0, 0], [0, 0, 1]))
    assert np.median(right[:, 0]) - np.median(left[:, 0]) == pytest.approx(2.4, abs=.004) and np.median(back[:, 2]) == pytest.approx(-2, abs=.003)
    assert np.std(back[:, 2]) < .001 and len(back) > 5000


def test_who_was_there_only_at_first_is_gone(cloud):
    p = cloud["p"]
    assert ((abs(p[:, 0] + .25) < .3) & (p[:, 1] > -.9) & (abs(p[:, 2] + 1.5) < .3)).sum() == 0 and cloud["seen_through"] > 500


def test_points_have_the_colour_of_the_pictures_and_say_how_many_saw_them(cloud):
    assert np.allclose(np.median(cloud["c"], 0), (180, 90, 30)) and 2 <= np.median(cloud["maps"]) <= 12


def test_fuse_takes_the_photos_where_there_is_no_recording():
    a, b = (made.still(f"000{i}", T=shifted(i / 10), boxes=WALL, picture=np.full((300, 400, 3), 100)) for i in (1, 2))
    said = []
    c = fusion.fuse(made.capture(a, b), say=said.append)
    assert "2 depth maps from the photos" in said[0] and len(c["p"]) > 5000 and np.median(c["p"][:, 2]) == pytest.approx(-2, abs=.002)
    lost = made.frames((1., np.eye(4), WALL))
    lost["frames.jsonl"][0]["tracking"] = "limited"
    fusion.fuse(made.capture(a, b, **lost), say=said.append)
    assert "from the photos" in said[3]                                    # nor where the recording has none that is good
    with pytest.raises(SystemExit, match="no depth"):
        fusion.fuse(made.capture(made.still()))


def test_fuse_takes_as_many_maps_a_second_as_it_is_told():
    """9 in .8 s; at 2 a second those of 0, .3 and .8"""
    s, said = made.capture(**made.frames(*[(i / 10, np.eye(4), WALL) for i in range(9)])), []
    fusion.fuse(s, rate=2, say=said.append)
    fusion.fuse(s, say=said.append)
    assert said[0] == "3 depth maps from the recording" and said[3] == "9 depth maps from the recording"


def test_the_file_of_a_cloud(tmp_path):
    p = np.array([[1, 2, 3], [4, 5, 6]], "f4")
    fusion.write_cloud(tmp_path / "c.ply", dict(p=p, n=p / 10, c=np.array([[1, 2, 3], [4, 5, 6]], "u1"), maps=np.array([7, 8])))
    head, body = (tmp_path / "c.ply").read_bytes().split(b"end_header\n")
    rows = np.frombuffer(body, [("p", "<f4", 3), ("n", "<f4", 3), ("c", "u1", 3), ("m", "<u2")])
    assert b"element vertex 2\n" in head and (rows["p"] == p).all() and rows["c"].tolist() == [[1, 2, 3], [4, 5, 6]] and rows["m"].tolist() == [7, 8]


# ---- the cloud that is kept. These tests write files, as they are what kept is about; what it keeps is made by a stand-in.

@pytest.fixture
def walk(tmp_path, monkeypatch):
    """A capture beside whose place the cloud is kept. walk.made: how often the cloud was put together"""
    s = made.capture()
    s.path, s.made = str(tmp_path / "walk.zip"), []

    def fuse(s, world=None, **more):
        s.made.append((world, more.get("rate"), more.get("stills")))
        return dict(p=np.ones((1, 3)), n=np.ones((1, 3)), c=np.ones((1, 3), "u1"), maps=np.ones(1))
    monkeypatch.setattr(fusion, "fuse", fuse)
    monkeypatch.setattr(fusion, "turn", lambda say: contextlib.nullcontext())
    s.folder = tmp_path / "walk.cache"
    return s


def test_each_cloud_is_made_once(walk):
    for more in ({}, dict(rate=5), dict(stills=True), dict(world="w-b"), dict(rate=5), {}):
        fusion.kept(walk, say=len, **more)
    assert walk.made == [("w-a", None, False), ("w-a", 5, False), ("w-a", None, True), ("w-b", None, False)]
    assert sorted(p.suffix for p in walk.folder.iterdir()) == [".lock"] * 4 + [".npz"] * 4          # and nothing half is left


def test_a_walk_that_was_laid_back_another_way_has_another_cloud(walk):
    for by in (0., .1, .1):
        walk.drift = types.SimpleNamespace(turn=0., move=np.array([by, 0, 0]), drift=np.zeros((2, 5)))
        fusion.kept(walk, say=len)
    assert len(walk.made) == 2


def test_a_capture_that_was_exported_again_has_another_cloud(walk):
    fusion.kept(walk, say=len)
    walk._start["events.jsonl"] = zipfile.ZipInfo("events.jsonl")
    walk._start["events.jsonl"].CRC = 7
    fusion.kept(walk, say=len)
    assert len(walk.made) == 2


@pytest.mark.parametrize("half", [b"", b"half", b"PK\x03\x04half"])
def test_a_broken_file_is_made_again(walk, half):
    fusion.kept(walk, say=len)
    next(walk.folder.glob("*.npz")).write_bytes(half)
    assert fusion.kept(walk, say=len)["p"].tolist() == [[1, 1, 1]] and len(walk.made) == 2


def test_a_kept_cloud_that_is_no_house_is_refused(walk):
    """fuse itself refuses it: this is somebody who writes to the folder"""
    fusion.kept(walk, say=len)
    p = np.array([[0, 0, 0], [300, 0, 0]], "f4")
    np.savez(next(walk.folder.glob("*.npz")), p=p, n=p, c=np.zeros((2, 3), "u1"), maps=np.ones(2, "<u2"))
    with pytest.raises(Broken, match="reaches over"):
        fusion.kept(walk, say=len)


def test_a_lock_that_is_a_link_is_not_opened(walk, tmp_path):
    fusion.kept(walk, say=len)
    mine, lock = tmp_path / "mine", next(walk.folder.glob("*.lock"))
    mine.write_text("mine")
    lock.unlink()
    lock.symlink_to(mine)
    fusion.kept(walk, say=len)
    assert len(walk.made) == 2 and mine.read_text() == "mine"


def test_nothing_is_kept_in_a_folder_that_is_a_link(walk, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    walk.folder.symlink_to(tmp_path / "elsewhere")
    said = []
    fusion.kept(walk, say=said.append)
    assert len(walk.made) == 1 and not list((tmp_path / "elsewhere").iterdir()) and "not kept" in said[0]


def test_the_cloud_is_made_under_a_lock(walk, monkeypatch):
    """another one who opens the lock's file meanwhile cannot take it"""
    held, real = [], fusion.fuse

    def fuse(*a, **more):
        with open(next(walk.folder.glob("*.lock"))) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held.append(True)
        return real(*a, **more)
    monkeypatch.setattr(fusion, "fuse", fuse)
    fusion.kept(walk, say=len)
    assert held == [True]


def test_who_waited_for_the_lock_takes_what_the_other_made(walk, monkeypatch):
    """the other one finishes while this one waits for the lock"""
    fusion.kept(walk, say=len)
    file = next(walk.folder.glob("*.npz"))
    done = file.read_bytes()
    file.unlink()
    monkeypatch.setattr(fusion.fcntl, "flock", lambda f, how: file.write_bytes(done))
    fusion.kept(walk, say=len)
    assert len(walk.made) == 1


def test_only_so_many_walks_are_put_together_at_a_time(monkeypatch, tmp_path):
    """all places are taken: it says so and waits for one of them. flock is a stand-in, so that nobody waits"""
    asked, said = [], []

    def flock(f, how):
        asked.append(how)
        if how & fcntl.LOCK_NB:
            raise BlockingIOError
    monkeypatch.setattr(fusion.fcntl, "flock", flock)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with fusion.turn(said.append):
        assert len(asked) == len(os.listdir(tmp_path)) + 1 and asked[-1] == fcntl.LOCK_EX and "waiting" in said[0]
