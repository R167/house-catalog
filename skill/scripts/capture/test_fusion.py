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
from place import Place
import roomcapture as rc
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


def test_one_who_cannot_wait_has_the_rows_around_a_second():
    """from the second photo before to the second one after, as the phone's corrections go by those; what is broken elsewhere is not looked at"""
    made_up = made.frames(*[(float(t), np.eye(4), None) for t in range(40)])
    for r in made_up["frames.jsonl"]:
        r.update(K=made.LENS, size=made_up["frames.jsonl"][0]["size"])
    s = made.capture(**made_up)
    s.stills = {str(t): types.SimpleNamespace(t=float(t)) for t in (4, 8, 12, 22, 26, 30)}
    assert [r["t"] for r in fusion.Stream(s, (15, 21)).rows] == list(range(7, 28))
    assert [r["t"] for r in fusion.Stream(s, (5, 29)).rows] == list(range(40))      # one photo is left on each side: all of it
    s = made.capture(**made.frames(*[(float(t), np.eye(4), None) for t in range(40)]))
    s.stills = {str(t): types.SimpleNamespace(t=float(t)) for t in (4, 8, 12, 22, 26, 30)}
    assert len(fusion.Stream(s, (15, 21)).rows) == 40                      # the lens is written in the first row only
    s = made.capture(frames_jsonl=[[5]])
    with pytest.raises(made.rc.Broken):
        fusion.Stream(s, (15, 21))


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


def test_a_map_that_let_go_of_its_depth_reads_the_same_again():
    """its own, and only what is sure: of the photo the phone was sure in the left half alone. The walls are 1, 2 and 3 m ahead"""
    wall = lambda d: [([-9, -9, -d - 1], [9, 9, -d])]
    s = made.capture(made.still(boxes=wall(4)) | {"stills/0001.conf": np.tile(np.repeat([2, 0], 64), 96).astype("u1").tobytes()}, **made.frames(*((d, np.eye(4), wall(d)) for d in (1., 2., 3.))))
    maps = [*fusion.still_maps(s, "w-a"), *fusion.stream_maps(s, "w-a")]
    held = [m.mm.copy() for m in maps]
    assert [int(mm.max()) for mm in held] == [4000, 1000, 2000, 3000] and (held[0][:, :64] == 4000).all() and not held[0][:, 64:].any()
    for m in maps:
        m.hold(False)
    assert all(m.held is None for m in maps) and all((m.mm == mm).all() for m, mm in zip(maps, held))


def test_a_map_that_cannot_be_read_again_keeps_its_depth():
    m = fusion.Map(0., Camera(made.LENS, np.eye(4), 5, 4), np.full((4, 5), 7, "<u2"), None)
    m.hold(False)
    assert (m.mm == 7).all()


def test_few_of_many_maps():
    """every second one from twice as many on"""
    assert [len(fusion.few(range(n))) for n in (3, 999, 1000, 1499, 1500)] == [3, 999, 500, 750, 500] and list(fusion.few(range(7), 3)) == [0, 2, 4, 6]


def test_the_map_of_a_photo_that_was_corrected_later():
    """by half a metre; and its picture comes with a lens of its own size"""
    row = made.still(boxes=WALL, picture=np.full((300, 400, 3), 100))
    row["stills/0001.json"]["photo"]["T_refined"] = shifted(.5).tolist()
    m, = fusion.still_maps(made.capture(row), "w-a")
    im, cam = m.picture()
    assert np.allclose(m.cam.origin, [.5, 0, 0]) and np.allclose(cam.origin, [.5, 0, 0]) and im.shape == (300, 400, 3) and np.allclose(cam.K, made.LENS)


@pytest.mark.parametrize("form", ["JPEG", "HEIF"])
def test_the_picture_of_a_large_photo_is_read_smaller(form):
    """a quarter of the size: the lens too, and the middle stays the middle"""
    m, = fusion.still_maps(made.capture(made.still(boxes=WALL, **{**made.LARGE, "picture": np.zeros((3024, 4032, 3)), "form": form})), "w-a")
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

    def pictures(self, rows, rated):
        for r in rows:
            yield r, np.full((300, 400, 3), 120, "u1"), 9. if r["t"] == 1.2 else 1.
    monkeypatch.setattr(fusion.Stream, "pictures", pictures)
    return s


def test_the_sharpest_picture_near_a_time_is_written_upright(filmed, tmp_path):
    a, b = fusion.save_frames(filmed, str(tmp_path), [1.1, 4.5])            # 4.5: over the window, within a second of the last picture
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
    monkeypatch.setattr(fusion.Stream, "pictures", lambda self, rows, rated: ((r, np.zeros((300, 400, 3), "u1"), 1.) for r in rows))
    got = fusion.save_frames(s, str(tmp_path), [1., 2., 3.])
    assert np.allclose([np.array(m["T"])[:3, 3] for m in got], [[0, 0, 0], [.05, 0, 0], [.1, 0, 0]]) and [m["K"] for m in got] == [made.LENS] * 3


def test_frames_come_in_the_order_in_which_they_were_asked_for(filmed, tmp_path):
    assert [m["asked"] for m in fusion.save_frames(filmed, str(tmp_path), [3., 1., 2.])] == [3, 1, 2]


def test_a_map_that_was_taken_while_turning_counts_less():
    st = fusion.Stream(made.capture(**made.frames((1., np.eye(4), WALL), (2., np.eye(4), WALL), (3., np.eye(4), WALL))))
    for r, turn in zip(st.rows, (.6, .8, 0)):
        r["turn"] = turn
    assert [m.strong for m in st.maps(st.rows)] == [1, .4, 1]


def test_what_one_map_of_many_saw_is_left_out():
    """two maps see the wall before them, and one looks the other way. Of photos, each surface has only one or two, so there it stays"""
    room = WALL + [([-9, -9, 2], [9, 9, 3])]
    maps = [depth_map(shifted(0), room), depth_map(shifted(.05), room), depth_map(np.diag([-1., 1, -1, 1]), room)]
    of_film, of_photos = (fusion.put_together(maps, .02, streamed) for streamed in (True, False))
    assert of_film["seen_once"] > 1000 and of_film["p"][:, 2].max() < -1.9 and of_photos["seen_once"] == 0 and of_photos["p"][:, 2].max() > 1.9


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
    m = fusion.Map(t, Camera(K, T, 160, 120), fusion.sure(z + rng.normal(0, noise, z.shape), np.full(z.shape, 2)), None)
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
    p, _, _ = fusion.Map(0, Camera([[50, 0, 31.5], [0, 50, 23.5], [0, 0, 1]], np.eye(4), 64, 48), fusion.sure(z, conf), None).points()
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
    from_ = lambda: [line for line in said if "depth maps from" in line]
    assert from_() == ["2 depth maps from the photos"] and len(c["p"]) > 5000 and np.median(c["p"][:, 2]) == pytest.approx(-2, abs=.002)
    lost = made.frames((1., np.eye(4), WALL))
    lost["frames.jsonl"][0]["tracking"] = "limited"
    fusion.fuse(made.capture(a, b, **lost), say=said.append)
    assert from_()[1:] == ["2 depth maps from the photos"]                                    # nor where the recording has none that is good
    with pytest.raises(SystemExit, match="no depth"):
        fusion.fuse(made.capture(made.still()))


def test_fuse_takes_as_many_maps_a_second_as_it_is_told():
    """9 in .8 s; at 2 a second those of 0, .3 and .8"""
    s, said = made.capture(**made.frames(*[(i / 10, np.eye(4), WALL) for i in range(9)])), []
    fusion.fuse(s, rate=2, say=said.append)
    fusion.fuse(s, say=said.append)
    assert [line for line in said if "depth maps from" in line] == ["3 depth maps from the recording", "9 depth maps from the recording"]


def test_the_file_of_a_cloud(tmp_path):
    p = np.array([[1, 2, 3], [4, 5, 6]], "f4")
    fusion.write_cloud(tmp_path / "c.ply", dict(p=p, n=p / 10, c=np.array([[1, 2, 3], [4, 5, 6]], "u1"), maps=np.array([7, 8])))
    head, body = (tmp_path / "c.ply").read_bytes().split(b"end_header\n")
    rows = np.frombuffer(body, [("p", "<f4", 3), ("n", "<f4", 3), ("c", "u1", 3), ("m", "<u2")])
    assert b"element vertex 2\n" in head and (rows["p"] == p).all() and rows["c"].tolist() == [[1, 2, 3], [4, 5, 6]] and rows["m"].tolist() == [7, 8]


# ---- where there is little memory: by numpy, and square by square

def test_the_cells_that_there_is_memory_for():
    """3 GB free and 100 maps of 256 x 192: 361,758,720 bytes for the 32 at work and 9,830,400 for all, and 200 for each cell. Colours: .4 GB for the video, or 2.4 MB for each photo"""
    at = lambda free=3e9, maps=100, colours=False, streamed=True: fusion.most_cells(free, maps, 256 * 192, colours, streamed)
    assert (at(), at(colours=True), at(colours=True, streamed=False), at(maps=5000), at(1e8), at(1e12)) == (13_142_054, 11_142_054, 11_942_054, 12_699_686, 0, 60_000_000)


def test_what_is_too_much_is_said_in_GB():
    fusion.enough(2.5e9, 2.5e9)
    with pytest.raises(Broken, match=r"needs 3\.0 GB of memory, and 2\.5 GB are free"):
        fusion.enough(3e9, 2.5e9)


def put(stretches, *points, size=.1, weight=1.):
    """Writes out one stretch of a walk that saw these points, all of a floor"""
    cell = fusion.Cells(size)
    cell.add(np.array(points, float), np.tile([0, 1., 0], (len(points), 1)), np.full(len(points), weight))
    stretches.write(cell)
    return cell


def xz(stretches, *square):
    """x and z of what is read of a square, in tenths of a metre"""
    return tenths(stretches.read(stretches.whole(*square)))


def tenths(read):
    k, v, n = read
    return sorted((round(a * 10, 1), round(b * 10, 1), int(m)) for a, b, m in zip(v[:, 1] / v[:, 0], v[:, 3] / v[:, 0], n))


def test_a_square_is_read_with_a_margin_of_its_neighbours():
    """squares of 3.6 m are 36 cells of 10 cm: .2 m round it are 2 cells"""
    s = fusion.Stretches(None, .1)
    put(s, [1.85, 0, 1.85], [3.45, 0, 1.85], [3.65, 0, 1.85], [3.85, 0, 1.85], [1.85, 0, -.05], [1.85, 0, -.25])
    assert xz(s, 0, 0) == [(18.5, -.5, 1), (18.5, 18.5, 1), (34.5, 18.5, 1), (36.5, 18.5, 1)]
    assert xz(s, 1, 0) == [(34.5, 18.5, 1), (36.5, 18.5, 1), (38.5, 18.5, 1)] and xz(s, 0, -1) == [(18.5, -2.5, 1), (18.5, -.5, 1)]
    assert [s.many(s.whole(*q)) for q in ((0, 0), (1, 0), (5, 5))] == [4, 3, 0] and s.read(s.whole(5, 5)) == (None, None, None)
    assert s.whole(1, -1) == (36, 72, -36, 0)
    assert tenths(s.read((20, 34, 0, 36))) == [(18.5, -.5, 1), (18.5, 18.5, 1), (34.5, 18.5, 1)]       # a part of a square: x from 1.8 to 3.6 m with its margin
    alone = fusion.Stretches(None, .1, margin=0)
    put(alone, [3.45, 0, 1.85], [3.65, 0, 1.85])
    assert xz(alone, 0, 0) == [(34.5, 18.5, 1)]


def test_a_square_beside_a_point_is_looked_at_too():
    """a point may be drawn over the side. Within 10 cells of it is near"""
    near = lambda *p: (put(s := fusion.Stretches(None, .1), list(p)), s.squares)[1]
    assert near(1.85, 0, 1.85) == {(0, 0)} and near(3.55, 0, 1.85) == {(0, 0), (1, 0)} and near(1.85, 0, .05) == {(0, 0), (0, -1)} and near(-.05, 0, -1.85) == {(-1, -1), (0, -1)}


def test_a_cell_that_is_seen_again_later_is_one():
    """once by weight 1 at .32, once by weight 3 at .36: .35, and two maps saw it"""
    s = fusion.Stretches(None, .1)
    assert put(s, [.32, 0, .05]).used == 0                                 # what is written out is held no more
    put(s, [.36, 0, .05], weight=3.)
    assert xz(s, 0, 0) == [(3.5, .5, 2)] and s.read(s.whole(0, 0))[1][0, 0] == 4


def test_what_is_written_out_has_a_limit(monkeypatch):
    """over all stretches together"""
    monkeypatch.setattr(fusion, "WRITTEN", 3)
    s = fusion.Stretches(None, .1)
    put(s, [.05, 0, .05], [.15, 0, .05])
    with pytest.raises(Broken, match="more surface than a house"):
        put(s, [.05, 0, .05], [.15, 0, .05])


@pytest.fixture(scope="module")
def corner():
    """Maps of a corner of a room whose sides lie across the squares: the floor at -1, the walls z = -2 and x = 1.2"""
    room = [([-9, -1.5, -9], [9, -1, 9]), ([-9, -9, -3], [9, 9, -2]), ([1.2, -9, -9], [3, 9, 9])]
    return [depth_map(made.look((.3 * np.sin(i), .1, .3), (.6 * np.cos(2 * i), -.5, -2)), room, t=i / 3, picture=(180, 90, 30)) for i in range(6)]


@pytest.mark.parametrize("name, value", [("TILE", .6), ("HELD", 3000)])
def test_square_by_square_and_stretch_by_stretch_is_the_same_cloud(corner, monkeypatch, name, value):
    """as in squares that are larger than the place, and all of the walk at once"""
    monkeypatch.setattr(fusion, "TILE", 18.)
    told, stretches, real = [], [], fusion.Stretches.write
    monkeypatch.setattr(fusion.Stretches, "write", lambda self, cell: (stretches.append(1), real(self, cell)))
    once = fusion.put_together(corner, .02, True, say=told.append)
    first, squares = len(stretches), len(told)
    monkeypatch.setattr(fusion, name, value)
    again = fusion.put_together(corner, .02, True, say=told.append)
    assert len(once["p"]) > 5000 and first == 1 and (len(stretches) > 3 if name == "HELD" else len(told) > 2 * squares)
    assert all((once[k] == again[k]).all() if k in ("maps", "c") else np.allclose(once[k], again[k], atol=1e-9) for k in ("p", "n", "c", "maps"))
    assert [once[k] for k in ("cells", "drawn", "seen_through", "alone", "seen_once")] == [again[k] for k in ("cells", "drawn", "seen_through", "alone", "seen_once")]


def test_without_colours_no_picture_is_asked_for(monkeypatch):
    asked = []

    def together(maps, *_):
        asked.extend(m.picture() for m in maps)
        return dict(p=np.zeros((1, 3)), n=np.zeros((1, 3)), c=np.zeros((1, 3)), maps=np.ones(1), cells=1, drawn=1, seen_through=0, alone=0, seen_once=0)
    monkeypatch.setattr(fusion, "put_together", together)
    monkeypatch.setattr(fusion, "house_capture", None)
    s = made.capture(made.still(boxes=WALL, picture=np.full((300, 400, 3), 100)))
    assert "c" not in fusion.fuse(s, say=len, colours=False) and "c" in fusion.fuse(s, say=len) and [p is None for p in asked] == [True, False]


@pytest.mark.parametrize("most, fits, way", [(9, True, ["compiled"]), (9, False, ["compiled", "by squares"]), (0, True, ["by squares"])])
def test_the_compiled_module_works_where_there_is_memory(monkeypatch, most, fits, way):
    went, said = [], []
    done = dict(p=np.zeros((1, 3)), n=np.zeros((1, 3)), c=np.zeros((1, 3)), maps=np.ones(1), cells=1, drawn=1, seen_through=0, alone=0, seen_once=0)
    monkeypatch.setattr(fusion, "house_capture", types.SimpleNamespace())
    monkeypatch.setattr(fusion, "most_cells", lambda *_: most)
    monkeypatch.setattr(fusion, "compiled", lambda maps, voxel, streamed, most: went.append("compiled") or (done if fits else None))
    monkeypatch.setattr(fusion, "put_together", lambda *_: went.append("by squares") or done)
    fusion.fuse(made.capture(made.still(boxes=WALL)), say=said.append, colours=False)
    assert went == way and any("little memory" in line for line in said) == ("by squares" in way)


@pytest.mark.parametrize("module", [None, types.SimpleNamespace(sure_depth=lambda block: fusion.sure(*fusion.unpack_depth(block)))])
def test_whoever_puts_it_together_knows_whether_it_is_a_recording(monkeypatch, module):
    """as a point that one map alone saw goes in a recording, and stays among photos"""
    told = []
    done = dict(p=np.zeros((1, 3)), n=np.zeros((1, 3)), c=np.zeros((1, 3)), maps=np.ones(1), cells=1, drawn=1, seen_through=0, alone=0, seen_once=0)
    monkeypatch.setattr(fusion, "house_capture", module)
    for name in ("put_together", "compiled"):
        monkeypatch.setattr(fusion, name, lambda maps, voxel, streamed, *_: told.append((len(maps), voxel, streamed)) or done)
    s = made.capture(made.still(boxes=WALL), **made.frames((1., np.eye(4), WALL), (2., np.eye(4), WALL)))
    for more in ({}, dict(stills=True), dict(voxel=.02)):
        fusion.fuse(s, say=len, **more)
    assert told == [(2, .01, True), (1, .01, False), (2, .02, True)]


def test_the_file_of_a_cloud_without_colours(tmp_path):
    p = np.array([[1, 2, 3], [4, 5, 6]], "f4")
    fusion.write_cloud(tmp_path / "c.ply", dict(p=p, n=p / 10, maps=np.array([7, 8])))
    head, body = (tmp_path / "c.ply").read_bytes().split(b"end_header\n")
    rows = np.frombuffer(body, [("p", "<f4", 3), ("n", "<f4", 3), ("m", "<u2")])
    assert b"red" not in head and (rows["p"] == p).all() and rows["m"].tolist() == [7, 8]


# ---- the cloud that is kept. These tests write files, as they are what kept is about; what it keeps is made by a stand-in.

@pytest.fixture
def walk(tmp_path, monkeypatch):
    """A capture whose cloud is kept. walk.made: how often the cloud was put together"""
    s = made.capture()
    s.path, s.made = str(tmp_path / "walk.zip"), []

    def fuse(s, world=None, **more):
        s.made.append((world, more.get("rate"), more.get("stills")))
        return dict(p=np.ones((1, 3)), n=np.ones((1, 3)), maps=np.ones(1), **({"c": np.ones((1, 3), "u1")} if more["colours"] else {}))
    monkeypatch.setattr(fusion, "fuse", fuse)
    monkeypatch.setattr(fusion, "turn", lambda say: contextlib.nullcontext())
    s.folder = tmp_path / "shared"
    monkeypatch.setenv("HOUSE_CAPTURE_CACHE", str(s.folder))
    return s


def test_each_cloud_is_made_once(walk):
    for more in ({}, dict(rate=5), dict(stills=True), dict(world="w-b"), dict(rate=5), {}):
        fusion.kept(walk, say=len, **more)
    assert walk.made == [("w-a", None, False), ("w-a", 5, False), ("w-a", None, True), ("w-b", None, False)]
    assert sorted(p.suffix for p in walk.folder.iterdir()) == [".lock"] * 4 + [".npz"] * 4          # and nothing half is left


def test_a_cloud_whose_colours_did_not_all_come_is_not_kept(walk, monkeypatch):
    whole = fusion.fuse

    def fuse(s, world=None, **more):
        s.problems.append("pictures cannot be read")
        return whole(s, world, **more)
    monkeypatch.setattr(fusion, "fuse", fuse)
    for colours in (True, True, False, False):                             # without colours no picture is missing from it
        fusion.kept(walk, say=len, colours=colours)
    assert len(walk.made) == 3


@pytest.mark.parametrize("other", [dict(drift=[[0, 0, 0, 0, 0], [9., 0, .1, 0, 0]]), dict(world="w-b")])
def test_a_walk_that_was_laid_back_another_way_has_another_cloud(walk, other):
    """also where only the moves are others, or the world whose cameras they move"""
    for more in ({}, other, other, {}):
        p = dict(turn=0., move=[0, 0, 0], drift=[[0, 0, 0, 0, 0], [9., 0, 0, 0, 0]], world="w-a") | more
        walk.drift = Place(p["turn"], p["move"], world=p["world"], drift=np.array(p["drift"]))
        fusion.kept(walk, say=len)
    walk.drift = None
    fusion.kept(walk, say=len)
    assert len(walk.made) == 3


@pytest.mark.parametrize("name", ["fusion.py", "roomcapture.py", "place.py", "checked.py", "video.py"])
def test_other_code_makes_another_cloud(walk, monkeypatch, tmp_path, name):
    for file in fusion.CODE:
        (tmp_path / file).write_text("one way")
    monkeypatch.setattr(fusion, "HERE", str(tmp_path))
    for words in ("one way", "another way", "another way"):
        (tmp_path / name).write_text(words)
        fusion.kept(walk, say=len)
    assert len(walk.made) == 2


def test_a_kept_point_is_as_exact_as_a_large_house_needs(walk, monkeypatch):
    """to a tenth of a millimetre, also 60 m from where the phone began"""
    monkeypatch.setattr(fusion, "fuse", lambda *_, **__: dict(p=np.array([[60.1234, -3.4567, 9.8765]]), n=np.array([[.6, 0, .8]]), maps=np.array([300])))
    fusion.kept(walk, say=len)
    c = fusion.kept(walk, say=len)
    assert np.allclose(c["p"], [[60.1234, -3.4567, 9.8765]], atol=1e-5, rtol=0) and np.allclose(c["n"], [[.6, 0, .8]], atol=1e-6) and c["maps"].tolist() == [300]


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
    next(walk.folder.glob("*.npz")).unlink()
    fusion.kept(walk, say=len)
    assert len(walk.made) == 2 and mine.read_text() == "mine"


def test_nothing_is_kept_in_a_folder_that_is_a_link(walk, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    walk.folder.symlink_to(tmp_path / "elsewhere")
    said = []
    fusion.kept(walk, say=said.append)
    assert len(walk.made) == 1 and not list((tmp_path / "elsewhere").iterdir()) and "not kept" in said[0]
    fusion.kept(walk, say=said.append)                                     # it is beside the capture instead
    assert len(walk.made) == 1 and list((tmp_path / "walk.cache").glob("*.npz"))


def test_one_cloud_for_the_same_walk_in_another_folder_under_another_name(walk, tmp_path):
    """and the second command says which file it took"""
    fusion.kept(walk, say=len)
    walk.path, said = str(tmp_path / "other" / "mine.zip"), []
    fusion.kept(walk, say=said.append)
    file, = walk.folder.glob("*.npz")
    assert len(walk.made) == 1 and len(said) == 1 and "used again" in said[0] and str(file) in said[0]


def test_what_nobody_used_goes(tmp_path, monkeypatch):
    """by its age, and then the oldest until the rest fits; not what an agent left on the same day, nor a walk that somebody still has"""
    now, hour = 1e9, 3600
    monkeypatch.setattr(fusion, "MOST", 25)
    monkeypatch.setattr(fusion.shutil, "disk_usage", lambda _: types.SimpleNamespace(free=1000))      # and a walk that somebody has takes no room from the others
    for name, age in {"cloud-new.npz": 1, "cloud-late.npz": 2, "cloud-early.npz": 3, "floors-old.npz": 200, "left-a.npz": 20, "walk-a.zip": 23, "walk-had.zip": 900, "walk-has.zip": 1, "note-a": 20, "walk-old.zip": 200, "cloud-old.npz.lock": 900, "notes": 900}.items():
        (tmp_path / name).write_bytes(bytes(10))
        os.utime(tmp_path / name, (now - age * hour,) * 2)
    os.link(tmp_path / "walk-had.zip", tmp_path / "mine")
    os.link(tmp_path / "walk-has.zip", tmp_path / "mine-too")
    fusion.tidy(tmp_path, now)
    assert sorted(os.listdir(tmp_path)) == ["cloud-late.npz", "cloud-new.npz", "cloud-old.npz.lock", "left-a.npz", "mine", "mine-too", "note-a", "notes", "walk-had.zip", "walk-has.zip"]


def test_a_week_without_use_is_enough(tmp_path):
    """also where there is room for all"""
    for name, days in {"cloud-6.npz": 6, "cloud-8.npz": 8, "left-8.npz": 8, "note-8": 8}.items():
        (tmp_path / name).write_text("")
        os.utime(tmp_path / name, (1e9 - days * 86400,) * 2)
    fusion.tidy(tmp_path, 1e9)
    assert os.listdir(tmp_path) == ["cloud-6.npz"]


def test_a_cloud_that_is_used_stays_and_a_new_one_makes_room(walk):
    fusion.kept(walk, say=len)
    first, = walk.folder.glob("*.npz")
    os.utime(first, (1, 1))
    fusion.kept(walk, say=len)
    assert first.stat().st_mtime > 1
    os.utime(first, (1, 1))
    fusion.kept(walk, say=len, rate=5)
    assert not first.exists() and len(list(walk.folder.glob("*.npz"))) == 1


@pytest.mark.parametrize("free, stay", [(1000, ["cloud-1.npz", "cloud-2.npz", "cloud-9.npz"]), (100, ["cloud-1.npz", "cloud-2.npz"]), (0, ["cloud-1.npz"])])
def test_less_is_kept_on_a_disk_that_is_nearly_full(tmp_path, monkeypatch, free, stay):
    """three files of 10 bytes, and a quarter of what is free may stay; one that was used half an hour ago does, as a command may be at it"""
    monkeypatch.setattr(fusion.shutil, "disk_usage", lambda _: types.SimpleNamespace(free=free))
    for name, hours in {"cloud-1.npz": .5, "cloud-2.npz": 2, "cloud-9.npz": 9}.items():
        (tmp_path / name).write_bytes(bytes(10))
        os.utime(tmp_path / name, (1e9 - hours * 3600,) * 2)
    fusion.tidy(tmp_path, 1e9)
    assert sorted(os.listdir(tmp_path)) == stay


@pytest.mark.parametrize("system, env, folder", [("darwin", {"XDG_CACHE_HOME": "/x"}, "/me/Library/Caches/house-capture"), ("linux", {}, "/me/.cache/house-capture"),
                                                 ("linux", {"XDG_CACHE_HOME": "/x"}, "/x/house-capture"), ("darwin", {"HOUSE_CAPTURE_CACHE": "/own"}, "/own")])
def test_where_the_shared_folder_is(monkeypatch, system, env, folder):
    for name, v in {"HOME": "/me", "XDG_CACHE_HOME": "", "HOUSE_CAPTURE_CACHE": "", **env}.items():
        monkeypatch.setenv(name, v)
    monkeypatch.setattr(fusion.sys, "platform", system)
    assert fusion.shared() == folder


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


def test_the_colours_are_made_when_somebody_asks_for_them_and_stay(walk):
    """as half of the work is for them, and next to nobody looks at them"""
    had = ["c" in fusion.kept(walk, say=len, colours=c) for c in (False, True, False)]
    assert had == [False, True, True] and len(walk.made) == 2


def test_a_half_written_cloud_goes_when_the_disk_is_full(walk, monkeypatch):
    """the command has its cloud all the same, and says that it is not kept"""
    def full(f, **_):
        f.write(b"half")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(fusion.np, "savez", full)
    said = []
    assert fusion.kept(walk, say=said.append)["p"].tolist() == [[1, 1, 1]]
    assert [p.suffix for p in walk.folder.iterdir()] == [".lock"] and "not kept: No space left" in said[-1]


@pytest.mark.parametrize("free, at_once", [(1e9, 1), (3.1e9, 1), (6.5e9, 2), (9.5e9, 3)])
def test_a_walk_for_each_3_GB_at_a_time(monkeypatch, tmp_path, free, at_once):
    """`taken`, which waits for one of the locks, is a stand-in, and is tested by itself"""
    asked = []
    monkeypatch.setattr(fusion.needs, "memory", lambda: free)
    monkeypatch.setattr(fusion, "taken", lambda locks, say, what: asked.append((list(locks), what)))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with fusion.turn(len):
        assert len(os.listdir(tmp_path)) == at_once
    (locks, what), = asked
    for f in locks:                                                        # given back
        with pytest.raises(OSError):
            os.fstat(f)
    assert len(locks) == at_once and f"{at_once} at a time" in what


def test_a_second_without_video_gets_the_photo_of_then_or_nothing(monkeypatch, capsys, tmp_path):
    """The video stops at 2 s and the walk goes on with photos. Before, the last picture of the video was given for any later second"""
    picture = np.zeros((300, 400, 3))
    s = made.capture(made.still("0001", t=1., picture=picture), made.still("0002", t=9., picture=picture),
                     **made.frames(*[(i / 2, np.eye(4), None) for i in range(5)], video=True))
    monkeypatch.setattr(fusion.Stream, "pictures", lambda self, rows, width=None, rated=False: ((r, picture.astype("u1"), 1.) for r in rows))
    out = fusion.save_frames(s, str(tmp_path), [2.8, 10., 20.])
    assert [(m["asked"], m["t"], m.get("photo")) for m in out] == [(2.8, 2., None), (10., 9., "0002")]
    assert os.path.exists(out[1]["file"]) and out[1]["file"].endswith("t0009.000-photo.jpg")
    assert "t=20.00: no picture: no video and no photo near; video from 0.0 to 2.0 s" in capsys.readouterr().err


def test_a_walk_whose_video_stops_says_so_up_front(capsys):
    def walk(seconds, ended):
        out = made.files(made.still("0001", t=1.), **made.frames(*[(i / 2, np.eye(4), None) for i in range(int(2 * seconds) + 1)], video=True))
        out["session.json"]["ended_t"] = ended
        return made.session(out)
    assert fusion.video_note(walk(64, 64.5)) is None
    said = "VIDEO from 0.0 to 64.0 s only, of 600 s: photos only for the rest, and `frames` gives the nearest photo there"
    assert fusion.video_note(walk(64, 600)) == said
    rc.say_info(walk(64, 600))
    assert said in capsys.readouterr().out
