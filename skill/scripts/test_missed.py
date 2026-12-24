"""missed.py: a cloud is placed in the house, and laid beside its model. `python -m pytest`, from skill/.

Feet, z up. The room is 13 x 16 and 8 high, its corner at 10, 4: x 10..23, y 4..20. A walk of it is points on its walls, and its model six slabs around it."""
import json
import re
from types import SimpleNamespace

import numpy as np
import pytest
import trimesh
from PIL import Image

import missed

LOW, HIGH = np.array([10., 4, 0]), np.array([23., 20, 8])
RNG = np.random.default_rng(5)


def surface(axis, sign, at, low=LOW, high=HIGH, dense=28, noise=.01):
    """points of a flat piece that looks along an axis, `dense` for each square foot, and the way each looks"""
    o = [i for i in range(3) if i != axis]
    p = RNG.uniform(low, high, (int(dense * np.prod(np.subtract(high, low)[o])), 3))
    p[:, axis] = at + RNG.normal(0, noise, len(p))
    return p, np.tile(sign * np.eye(3)[axis], (len(p), 1))


def cloud(*pieces, name="walk.npz", held="xyz", src=None, C=None):
    """a walk as missed.clouds gives it"""
    P, N = (np.concatenate([p[i] for p in pieces]) for i in (0, 1))
    return SimpleNamespace(name=name, P=P, N=N, src=np.zeros(len(P), "u1") if src is None else np.full(len(P), src, "u1"), C=C, held=held)


def room(high=HIGH, west=LOW[0]):
    """its four walls, floor and ceiling, seen from inside"""
    low = np.array([west, *LOW[1:]])
    return [surface(a, s, (low if s > 0 else high)[a], low, high) for a in range(3) for s in (1, -1)]


def slab(name, low, high):
    return name, trimesh.creation.box(bounds=[low, high])


def model(west=LOW[0]):
    """the same room as slabs of half a foot"""
    a, b = np.array([west, *LOW[1:]]), HIGH
    out = []
    for k, what in enumerate(("walls", "walls", "floor")):
        for at, down in ((a[k], .5), (b[k], 0)):
            low, high = a - .5, b + .5
            low[k], high[k] = at - down, at - down + .5
            out.append(slab(f"{what}_{k}{int(down == 0)}", low, high))
    return out


@pytest.fixture
def files(monkeypatch):
    """Files that are not there: a walk or the parts of a model, by name"""
    there = {}
    clouds, geoms = missed.clouds, missed.geoms
    monkeypatch.setattr(missed, "clouds", lambda names: iter([there[n] for n in names]) if set(names) <= set(there) else clouds(names))
    monkeypatch.setattr(missed, "geoms", lambda name: there[name] if name in there else geoms(name))
    return there


def rows(said, source="photo"):
    """(position, points) of each surface that a source shows"""
    return [(float(m[1]), int(m[2])) for m in re.finditer(rf"  {source} +(-?\d+\.\d\d) +(\d+) ", said)]


# ---- the words of the commands

def test_a_box_and_a_face_and_a_cut():
    a, sign, b = missed.box_of("z-; 0,1; -5,5;1,7.5")
    assert (a, sign, b.tolist()) == (2, -1, [[0, 1], [-5, 5], [1, 7.5]])
    assert missed.known_of("y-=-3.5") == (1, -1, -3.5)
    assert missed.cut_of("a.npz,b.npz;x;4;.15;0,9;-5,5") == (["a.npz", "b.npz"], 0, 4, .15, [0, 9], [-5, 5])


@pytest.mark.parametrize("read, words, why", [
    (missed.box_of, "x;9,11;5,18;1,7", "cannot read the box"), (missed.box_of, "x+;11,9;5,18;1,7", "smaller number first"), (missed.box_of, "x+;nan,9;5,18;1,7", "cannot read"), (missed.known_of, "x=3", "cannot read the face"), (missed.known_of, "x+=1.2.3", "cannot read the face"),
    (missed.cut_of, "a.npz;z;4;9,24;3,21", "cannot read the cut"), (missed.cut_of, "a.npz;z;4;0;9,24;3,21", "cannot read the cut"), (missed.cut_of, "a.npz;w;4;1;9,24;3,21", "cannot read the cut"), (missed.cut_of, "a.npz;z;4;1;24,9;3,21", "cannot read the cut")])
def test_words_that_mean_nothing(read, words, why):
    with pytest.raises(SystemExit, match=why):
        read(words)


def test_a_fault_ends_in_one_line(monkeypatch):
    monkeypatch.setattr(missed, "cut", lambda opt: [][1])
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "cut", "a.png"])
    with pytest.raises(SystemExit, match="cut failed in test_missed.py line .*IndexError") as e:
        missed.main()
    assert "\n" not in str(e.value)


# ---- the files

def test_a_cloud_of_fuse_is_turned_upright_and_in_feet(tmp_path, capsys):
    """written as fuse does, for the two have to agree"""
    import fusion
    fusion.write_cloud(tmp_path / "cloud.ply", dict(p=np.array([[1., 2, 3]]), n=np.array([[0, 1., 0]]), c=np.array([[1, 2, 3]], "u1"), maps=np.ones(1, "u2")))
    w, = missed.clouds([str(tmp_path / "cloud.ply")])
    said = capsys.readouterr().out
    assert np.allclose(w.P, np.array([[1, -3, 2]]) * missed.F) and w.N.tolist() == [[0, 0, 1]] and w.C.tolist() == [[1, 2, 3]] and w.held == "" and "not placed in the house. Feet, z up" in said


def test_two_walks_of_one_name_are_told_apart(tmp_path):
    for d in ("one", "other"):
        (tmp_path / d).mkdir()
        np.savez(tmp_path / d / "walk.npz", P=np.zeros((1, 3)), N=np.zeros((1, 3)), src=np.zeros(1), held="z")
    assert [(w.name, w.held) for w in missed.clouds([str(tmp_path / d / "walk.npz") for d in ("one", "other")])] == [("one/walk.npz", "z"), ("other/walk.npz", "z")]


@pytest.mark.parametrize("name, data, why", [("walk.npz", None, "there is no file"), ("walk.npz", b"x", "is no placed walk"), ("cloud.ply", b"x", "is no cloud"), ("cloud.ply", b"ply\nformat binary_little_endian 1.0\nelement vertex 9\nproperty float x\nend_header\n", "is no cloud")])
def test_a_file_that_is_no_walk(tmp_path, name, data, why):
    if data:
        (tmp_path / name).write_bytes(data)
    with pytest.raises(SystemExit, match=why):
        list(missed.clouds([str(tmp_path / name)]))


# ---- face

def test_one_rough_surface_is_one_and_a_few_points_are_none():
    (one,), left = missed.peaks(np.linspace(4.8, 5.2, 900) + .01 * np.sin(np.arange(900) / 20), 4, 6)
    assert one[0] == pytest.approx(5, abs=.1) and one[1] > 400 and left == 0
    assert missed.peaks(np.full(missed.FEW - 1, 5.), 4, 6) == ([], 0) and len(missed.peaks(np.full(missed.FEW, 5.), 4, 6)[0]) == 1


@pytest.fixture
def face(files, capsys):
    def said(walk, box, **more):
        files["walk.npz"] = walk
        missed.face(SimpleNamespace(what=["walk.npz", box], **{"fit": False, "step": None, **more}))
        return capsys.readouterr().out
    return said


def test_a_wall_from_the_side_it_looks_to(face):
    walk = cloud(*room())
    for box, at in (("x+;9,11;5,18;1,7", 10), ("x-;22,24;5,14;1,7", 23), ("y-;11,14;19,21;1,7", 20)):
        said = face(walk, box)
        (found, n), = rows(said)
        assert found == pytest.approx(at, abs=.01) and n > 500 and "mesh   too few points (0)" in said
    assert "photo  too few points" in face(walk, "x-;9,11;5,18;1,7")


def test_how_rough_a_surface_is_in_inches(face):
    """.05 ft are .6 in"""
    line, = (l for l in face(cloud(surface(0, 1, 10, noise=.05)), "x+;9,11;5,18;1,7").splitlines() if l.startswith("  walk.npz  photo"))
    assert float(line.split()[4]) == pytest.approx(.6, abs=.05)


def test_floor_bed_and_table_are_three_surfaces(face):
    walk = cloud(*(surface(2, 1, z, [10 + 4 * i, 4, 0], [13 + 4 * i, 9, 0]) for i, z in enumerate((0, 1.8, 2.0))))
    assert [round(z, 1) for z, _ in rows(face(walk, "z+;9,24;3,16;-1,3"))] == [0, 1.8, 2.0]


def test_each_tread_has_a_line_and_strays_have_none(face):
    treads = [surface(2, 1, .6 * i, [20, i, 0], [24, i + 1, 0], 500) for i in range(4)]
    strays = RNG.uniform(19, 25, (12, 3)) * [1, .1, .1], np.tile([0, 0, 1.], (12, 1))
    got = rows(face(cloud(*treads, strays), "z+;19,25;-1,5;-1,3"))
    assert [round(z, 1) for z, _ in got] == [0, .6, 1.2, 1.8] and sum(n for _, n in got) == pytest.approx(8000, abs=12)


def slope():
    """6 in 12 toward y, over 4 x 8 ft"""
    p, _ = surface(2, -1, 0, [0, 0, 0], [4, 8, 0], 1500)
    return cloud((p + np.c_[np.zeros((len(p), 2)), 5 + .5 * p[:, 1]], np.tile(np.array([0, .5, -1]) / 1.25 ** .5, (len(p), 1))))


def test_a_slope_is_fitted(face):
    w, beam = slope(), surface(2, -1, 4.6, [0, 0, 0], [4, 2, 0], 200)        # and a beam under its low end, which is no part of it
    said = face(cloud((w.P, w.N), beam), "z-;0,4;0,8;4,10", fit=True)
    assert re.search(r"\+6\.0\d in per ft of y", said) and re.search(r"tilt 26\.[56] degrees from z-", said) and float(re.search(r"residual (\S+) in", said)[1]) == pytest.approx(.107, abs=.01)


def test_a_table_of_heights(face):
    said = face(slope(), "z-;-2,4;0,8;4,10", step=2)
    table = {r[:9].strip(): r[9:] for r in said.splitlines() if re.match(r" +\d+\.\d\d ", r)}
    assert [float(v) for v in table["1.00"].split()] == pytest.approx([5.5, 5.5], abs=.02) and re.match(r"^ {8}(    8\.(4[89]|5[012])){2}$", table["7.00"])      # blank where nothing was seen
    assert list(table) == ["7.00", "5.00", "3.00", "1.00"]                 # the highest y on top, as on a plan


@pytest.mark.parametrize("what, step, why", [(["walk.npz"], None, "name a walk and a box"), (["x+;9,11;5,18;1,7"], None, "name a walk"), (["walk.npz", "x+;9,11;5,18;1,7"], 0, "length in feet"), (["walk.npz", "x+;9,11;5,18;1,7"], .001, "larger --step")])
def test_what_face_refuses(files, what, step, why):
    files["walk.npz"] = cloud(surface(0, 1, 10))
    with pytest.raises(SystemExit, match=why):
        missed.face(SimpleNamespace(what=what, fit=False, step=step))


# ---- cut

@pytest.fixture
def cut(files, tmp_path, capsys):
    """What a cut says, and its picture"""
    def made(*what, color="source"):
        missed.cut(SimpleNamespace(what=[*what[:-1], str(tmp_path / "cut.png"), what[-1]], color=color))
        return capsys.readouterr().out, np.asarray(Image.open(tmp_path / "cut.png")).astype(int)
    return made


PER_FOOT = 62                                                              # pixels, of a cut that is 11 wide and 10 high


def test_the_colours_of_a_cut(files, cut):
    """a red bed over a grey floor: as the photos have them, and by height"""
    bed, floor = surface(2, 1, 1.8, [12, 9, 0], [16, 13, 0], 8000), surface(2, 1, .1, [17, 7, 0], [20, 11, 0], 8000)
    files["walk.npz"] = walk = cloud(bed, floor)
    walk.C = np.r_[np.tile([[200, 30, 30]], (len(bed[0]), 1)), np.tile([[120, 120, 120]], (len(floor[0]), 1))].astype("u1")
    at = lambda im, x, y: im[int((16 - y) * PER_FOOT), int((x - 10) * PER_FOOT)]
    plan = "walk.npz;z;1;1.2;10,21;6,16"
    _, im = cut(plan, color="photo")
    assert abs(at(im, 14.5, 11.5) - [200, 30, 30]).max() < 12 and abs(at(im, 18.5, 9.5) - 120).max() < 12
    _, im = cut(plan, color="height")
    assert at(im, 14.5, 11.5)[0] > 200 and at(im, 18.5, 9.5)[2] > 150
    said, im = cut(plan)
    assert (im[..., 2] - im[..., 0] > 60).sum() > 500 and "blue is photo depth" in said


def test_the_model_is_drawn_in_red_where_it_is_cut(files, cut):
    files["walk.npz"], files["house.glb"] = cloud(*room()), model()
    red = lambda im: (im[..., 0] == 210) & (im[..., 1] == 0)
    plan = "walk.npz;z;4;.15;9,24;3,21"
    assert not red(cut(plan)[1]).any()
    said, im = cut("house.glb", plan)
    q = 620 / 18
    assert red(im)[:, round(q) - 1:round(q) + 2].any(1).mean() > .8 and "red lines are the model" in said      # the wall at x 10


def test_a_cut_with_nothing_in_it_says_where_the_cloud_is(files, cut):
    files["walk.npz"] = cloud(*room())
    assert "0 points. None in this cut; the cloud spans x 10.0..23.0" in cut("walk.npz;z;50;1;9,24;3,21")[0]


@pytest.mark.parametrize("what, color, why", [(["{}"], "source", "name the picture"), (["cut.gif", "{}"], "source", "end in .png"), (["none.glb", "cut.png", "{}"], "source", "no file none.glb"), (["none/cut.png", "{}"], "source", "cannot write"), (["cut.png", "{}"], "photo", "has no colours")])
def test_what_cut_refuses(files, monkeypatch, tmp_path, what, color, why):
    monkeypatch.chdir(tmp_path)
    files["walk.npz"] = cloud(surface(0, 1, 10))
    with pytest.raises(SystemExit, match=why):
        missed.cut(SimpleNamespace(what=[w.format("walk.npz;z;4;.15;9,24;3,21") for w in what], color=color))


# ---- align

TURN, MOVE = np.radians(25), np.array([12., 11, 5])                        # what puts the walk in the house


def begun(P, N):
    """a walk of the house as the phone counts it: turned, and 0 where it began"""
    return missed.rot(P - MOVE, -TURN), missed.rot(N, -TURN)


def told(**more):
    return SimpleNamespace(**{**dict(files=[], floor=0., at=[12, 21, 5, 18], init=None, face=None, place=None, drift=False), **more})


def test_the_turn_of_the_walls():
    w = cloud(*room())
    P, N = begun(w.P, w.N)
    assert missed.heading(N) == pytest.approx(65, abs=.6) and missed.square(P, N) == pytest.approx(65, abs=.06)
    askew = missed.rot(N, np.radians(1.5))                                 # where points lie is surer than which way they look
    assert missed.heading(askew) == pytest.approx(66.5, abs=.6) and missed.square(P, askew) == pytest.approx(65, abs=.06)


def test_a_walk_is_placed_by_the_model(files):
    """and a room that is the same when turned half round fits twice"""
    files["house.glb"], w = model(), cloud(*room())
    best, second, *_ = missed.by_model(told(), "house.glb", *begun(w.P, w.N), -5.)
    assert np.degrees(best[1]) % 180 == pytest.approx(25, abs=.05) and second[0] > .8 * best[0] and abs(np.degrees(best[1] - second[1])) % 360 == pytest.approx(180, abs=.1)
    mine = min((best, second), key=lambda r: abs((np.degrees(r[1]) - 25 + 180) % 360 - 180))
    assert np.allclose(mine[2:5], MOVE, atol=.03) and mine[5][1] > .9 and min(mine[5][2]) > .1


def test_a_place_to_begin_with_is_taken(files):
    files["house.glb"], w = model(), cloud(*room())
    got, = missed.by_model(told(init=[26, 12.3, 10.8]), "house.glb", *begun(w.P, w.N), -4.8)      # its floor a little wrong too
    assert np.degrees(got[1]) == pytest.approx(25, abs=.05) and np.allclose(got[2:5], MOVE, atol=.03)


def test_by_another_walk_that_is_placed(files):
    files["first.npz"], w = cloud(*room()), cloud(*room())
    got, = missed.by_model(told(init=[26, 12.3, 10.8]), "first.npz", *begun(w.P, w.N), -5.)
    assert np.allclose(got[2:5], MOVE, atol=.03)
    files["first.npz"].held = "z"
    with pytest.raises(SystemExit, match="no place in the house itself"):
        missed.surfaces("first.npz", 0.)


@pytest.mark.parametrize("more, why", [(dict(at=[500, 510, 0, 9]), "make the box larger"), (dict(floor=90.), "nothing near a floor"), (dict(init=[0, 900, 0]), "nothing of the cloud lies near")])
def test_a_place_in_the_model_that_cannot_be(files, more, why):
    files["house.glb"], w = model(), cloud(*room())
    with pytest.raises(SystemExit, match=why):
        missed.by_model(told(**more), "house.glb", *begun(w.P, w.N), -5.)


WALLS = [(0, 1, 10.), (0, -1, 23.), (1, -1, 20.), (1, 1, 4.)]


def test_walls_that_are_known_place_it_too():
    w = cloud(*room())
    P, N = begun(w.P, w.N)
    r = min(missed.by_faces(told(at=None), WALLS, P, N, -5.), key=lambda r: abs(np.degrees(r[1]) % 360 - 25))
    assert np.allclose(missed.onto(WALLS, P, N, r[1], r[2:5], (.15, .1, .1)), MOVE, atol=.02)
    with pytest.raises(SystemExit, match="can be one of the known faces"):
        missed.by_faces(told(at=[500, 501, 500, 501]), WALLS, P, N, -5.)


def test_a_wrong_face_pulls_only_its_half():
    """each face counts the same: one that is .2 ft off moves the walk by .1"""
    w = cloud(*room())
    assert np.allclose(missed.onto([(0, 1, 10.), (0, -1, 23.2)], w.P, w.N, 0, [0, 0, 0], (.4, .4)), [.1, 0, 0], atol=.01)


@pytest.fixture
def align(files, monkeypatch, tmp_path, capsys):
    """What align says of a walk, and what it writes. Only that is a file; the capture is what walk_of says of it"""
    def ran(w, *names, of=None, fl=-5., grey=90, **more):
        P, N = begun(w.P, w.N)
        monkeypatch.setattr(missed, "walk_of", lambda *_: (P, N, grey and np.full(P.shape, grey, "u1"), w.src, fl, dict(of or dict(capture="made-up", world="w-a", others=["0007"]))))
        out = tmp_path / "out.npz"
        out.unlink(missing_ok=True)
        try:
            missed.align(told(files=[*names, "cloud.ply", str(out)], **more))
        except SystemExit as e:
            return str(e.code), None
        return capsys.readouterr().out, dict(np.load(out)) if out.exists() else None
    return ran


def test_what_align_writes_and_says(files, align, tmp_path):
    import place as places
    files["house.glb"], w = model(), cloud(*room())
    said, z = align(w, "house.glb", init=[25, 12, 11])
    assert (str(z["capture"]), str(z["world"]), str(z["held"])) == ("made-up", "w-a", "xyz") and abs(z["P"] - w.P).max() < .05
    assert "NOT CERTAIN" not in said and "typically 0.1 in off; held by surfaces across" in said and "nothing held" not in said and "how well it fits:" in said and "not true of the photos 0007" in said
    record = re.search(r'^  (\{"attrs".*)$', said, re.M)[1]                 # for the catalog: it puts the walk there again
    (tmp_path / "record.json").write_text(json.dumps({"entities": [json.loads(record)]}))
    assert np.allclose(places.load(str(tmp_path / "record.json")).points([1, 2, 3]), places.Place(float(z["th"]), z["t"]).points([1, 2, 3]), atol=.003)
    again, b = align(w, floor=None, at=None, place=str(tmp_path / "record.json"))
    assert abs(b["P"] - z["P"]).max() < .003 and str(b["held"]) == "xyz" and "WARNING" not in again and "catalog_apply" not in again


def test_a_walk_has_colours_only_where_its_cloud_has(files, align):
    files["house.glb"], w = model(), cloud(*room())
    assert (align(w, "house.glb", init=[25, 12, 11])[1]["C"] == 90).all() and "C" not in align(w, "house.glb", init=[25, 12, 11], grey=None)[1]


def test_a_second_placement_is_said(files, align):
    files["house.glb"] = model()
    said, _ = align(cloud(*room()), "house.glb")
    assert re.search(r"a second placement fits nearly as well \(\d+% of the first\): --init (204\.9|205\.0|2[45]\.\d)", said) and "NOT CERTAIN, so do not record it yet" in said


def test_known_faces_are_said_with_what_they_are_off(align):
    faces = ["x+=10", "x-=23.2", "y-=20", "y+=4"]
    said, _ = align(cloud(*room(), src=1), at=None, init=[25, 12, 11], face=faces)
    off = [float(v) for v in re.findall(r"known face x.*?mesh \S+ ([+-]\d+\.\d) in", said)]
    assert off[0] - off[1] == pytest.approx(2.4, abs=.15) and re.search(r"known face y-=20: .*mesh 20\.00, [+-]0\.0 in", said)


def test_one_wall_and_a_floor_are_no_placement(files, align):
    files["house.glb"] = model()
    said, z = align(cloud(surface(1, -1, 20.), surface(2, 1, 0.)), "house.glb")
    assert re.search("NO PLACEMENT: .*nothing holds x", said) and z is None


def test_without_a_model_the_walls_run_along_the_axes(align):
    w = cloud(*room())
    said, z = align(w, floor=None, at=None, of={})
    assert len(re.findall("WARNING: nothing held [xy]: its 0 is where the phone began", said)) == 2 and str(z["held"]) == "z" and "catalog_apply" not in said
    assert np.percentile(z["P"][:, 2], 5) == pytest.approx(0, abs=.03) and missed.heading(z["N"]) % 89.9 < .2
    said, z = align(w, floor=None, at=None, of={}, face=["y-=20"])
    assert "nothing held x" in said and "nothing held y" not in said


def test_a_walk_that_slid_is_laid_on_the_model(files, align, monkeypatch):
    """what drift.py finds is tested beside it: here, what is done with that"""
    import drift
    import fusion
    files["house.glb"], w = model(), cloud(*room())
    P, N = begun(w.P, w.N)
    bent, moves = [], np.array([[0, 0, 0, 0, 0], [9, 1.5, 0, 0, 0]], float)
    session = SimpleNamespace(floors=lambda world: [], bend=bent.append, stills={i: SimpleNamespace(id=i, t=t, world=w) for i, t, w in (('0001', 2., 'w-a'), ('0002', 5., 'w-b'))})
    there = SimpleNamespace(world="w-a", turn=TURN, move=MOVE, drift=None, held="xyz")
    monkeypatch.setattr("place.load", lambda f: there)
    monkeypatch.setattr(drift, "say_heights", lambda *_: None)
    monkeypatch.setattr(drift, "looks", lambda *_: [0] * 3)
    shown = []
    monkeypatch.setattr(drift, "say", lambda *a: shown.append(a[5]))
    metres = lambda v: np.c_[v[:, 0], v[:, 2], -v[:, 1]]                    # as the phone counts
    monkeypatch.setattr(fusion, "kept", lambda s, world, colours: dict(p=metres(P) / missed.F, n=metres(N), **({"c": np.zeros(P.shape, "u1")} if colours else {})))
    for after, slid in ((.41, False), (.9, True)):
        monkeypatch.setattr(drift, "find", lambda *_: (moves, None, np.array([.4]), np.array([after]), None))
        said, z = align(w, "house.glb", "walk.zip", place="walk.npz", drift=True, of=dict(capture="made-up", world="w-a", session=session))
        assert ("NO DRIFT TO SPEAK OF" in said) != slid and ("drift" in z) == slid and bool(bent) == slid
    assert shown == [[("0001", 2.)]] * 2                                    # the photos of that world
    assert "drifted by up to 1.5 ft" in said and abs(z["P"] - w.P).max() < .01


def test_a_walk_that_slid_is_laid_on_itself_where_there_is_no_model(align, monkeypatch):
    """what alone.py finds is tested beside it. Here: its moves are in the phone's frame, and the file has them in the one where the walls run along the axes, with the cloud that was made with them"""
    import alone
    import drift
    import fusion
    w = cloud(*room())
    P, N = begun(w.P, w.N)
    bent, moves = [], np.array([[0, 0, 0, 0, 0], [9, 1, 0, .2, .01]])
    session = SimpleNamespace(floors=lambda world: [], bend=bent.append, stills={})
    monkeypatch.setattr(drift, "looks", lambda *_: [0] * 3)
    monkeypatch.setattr(drift, "say_heights", lambda *_: None)
    metres = lambda v: np.c_[v[:, 0], v[:, 2], -v[:, 1]]                    # as the phone counts
    monkeypatch.setattr(fusion, "kept", lambda s, world, colours: dict(p=metres(P + [0, 0, .5]) / missed.F, n=metres(N), c=np.zeros(P.shape, "u1")))
    for why, after in (("NO DRIFT", [.4, .4]), (None, [.8, .9])):
        monkeypatch.setattr(alone, "find", lambda *_: (moves, np.array([1., 5]), np.array([.4, .4]), np.array([.9, .5]), np.array([np.eye(4) * 9] * 2), [.4, np.nan], after, why))
        said, z = align(w, "walk.zip", drift=True, floor=None, at=None, of=dict(capture="made-up", world="w-a", session=session))
        assert ("drift" in z) == bool(bent) == (why is None) and str(z["held"]) == "z" and "40% of the walls lie where they lay" in said
    assert "STILL DOUBLE about second 5:" in said and "NO PROOF" in said and "BEND A WALK THAT WAS RIGHT" in said
    c, s = np.cos(z["th"]), np.sin(z["th"])
    assert np.allclose(z["drift"], [[0, 0, 0, 0, 0], [9, c, s, .2, .01]])
    assert np.percentile(z["P"][:, 2], 5) == pytest.approx(0, abs=.03) and missed.heading(z["N"]) % 89.9 < .2      # its floor is that of the new cloud


@pytest.mark.parametrize("names, more, why", [
    (["cloud.ply"], {}, "last the file to write"), (["house.glb", "cloud.ply", "w.npz"], dict(floor=None), "needs --floor"), (["house.glb", "cloud.ply", "w.npz"], dict(at=None), "needs --floor"), (["none.zip", "cloud.ply", "w.npz"], {}, "no capture none.zip"),
    (["cloud.ply", "w.npz"], dict(face=["x=3"]), "cannot read the face"), (["cloud.ply", "w.npz"], dict(at=[5, 4, 0, 1]), "smaller number first"), (["house.glb", "cloud.ply", "w.npz"], dict(place="walk.npz"), "leave the model"), (["house.glb", "cloud.ply", "w.npz"], dict(drift=True), "--drift needs the capture"), (["walk.zip", "cloud.ply", "w.npz"], dict(drift=True, place="walk.npz"), "laid on itself")])
def test_what_align_refuses(monkeypatch, names, more, why):
    monkeypatch.setattr(missed, "ply", lambda f: (np.zeros((2000, 3)), np.zeros((2000, 3)), None))
    with pytest.raises(SystemExit, match=why):
        missed.align(told(files=names, **more))


def test_the_phones_mesh_is_turned_to_look_as_the_cloud_does(monkeypatch, tmp_path):
    """a phone may wind its triangles the other way"""
    import made
    import roomcapture
    s = made.capture(made.still(), planes_json=[made.level("a", -1.5, 0, 0, 3, 3)])
    monkeypatch.setattr(roomcapture, "Session", lambda f: s)
    P, N = surface(2, 1, -1.5 * missed.F, [0, -9, 0], [9, 0, 0])
    red = np.arange(len(P))[:, None] % 100 * np.ones(3, int)
    for f, colours in (([[0, 1, 2]], None), ([[0, 2, 1]], red)):
        monkeypatch.setattr(missed, "ply", lambda f: (P, N, colours))
        s.mesh = lambda: {"w-a": (np.array([[0, -1.5, 0], [1.2, -1.5, 0], [0, -1.5, 1.2]]), np.array(f), None)}
        p, n, c, src, floor, of = missed.walk_of(str(tmp_path), "cloud.ply")
        assert (src == 1).sum() > 100 and np.allclose(p[src == 1][:, 2], -1.5 * missed.F) and np.allclose(n[src == 1], [0, 0, 1]) and floor == pytest.approx(-1.5 * missed.F) and of["world"] == "w-a"
        assert c is None if colours is None else (c[src == 0] == red).all() and (c[src == 1] == 150).all()      # the mesh has none: grey


def test_without_the_capture_the_floor_is_the_lowest_large_level(monkeypatch):
    monkeypatch.setattr(missed, "ply", lambda f: (*(np.concatenate(v) for v in zip(surface(2, 1, -5.), surface(2, 1, -3., [10, 4, 0], [15, 9, 0]), surface(2, 1, -7., [10, 4, 0], [15, 8, 0]))), None))
    assert missed.walk_of(None, "cloud.ply")[4] == pytest.approx(-5, abs=.02)


# ---- faces

@pytest.fixture
def faces(files, tmp_path, capsys):
    """What faces says of a walk and house.json, which it reads from a file; the model beside it is there by name only"""
    house = tmp_path / "house.json"
    house.write_text(json.dumps(dict(openings=[], places=[dict(slug="a", level="main", floor_z_ft=0, ceiling=dict(height_ft=8), polygon_ft=[[10, 4], [23, 4], [23, 20], [10, 20]])])))

    def said(walk, parts=None, room=None):
        glb = tmp_path / "house.glb"
        glb.unlink(missing_ok=True)
        if parts:
            glb.write_text("")
            files[str(glb)] = parts
        files["walk.npz"] = walk
        missed.faces(SimpleNamespace(house=str(house), walks=["walk.npz"], room=room))
        return capsys.readouterr().out
    said.house = str(house)
    return said


def off(said):
    return {m[1]: float(m[2]) for m in re.finditer(r"^  ([xyz][+-]) .*  photo +-?\d+\.\d\d +([+-]\d+\.\d) in", said, re.M)}


def test_the_roof_is_none_of_what_is_around_a_floor(files):
    files["house.glb"] = [slab("walls_a", [0, 0, 0], [1, 9, 8]), slab("roof_a", [20, 0, 7], [29, 9, 8])]
    assert missed.surfaces("house.glb", 0)[0][:, 0].max() < 1.1 and missed.surfaces("house.glb")[0][:, 0].max() > 20


def test_a_true_model_is_off_by_nothing(faces):
    said = faces(cloud(*room(), surface(0, -1, 10.3)), model(), "a")          # with the back of something before a wall, which is not that wall
    got = off(said)
    assert set(got) == {"x+", "x-", "y+", "y-", "z+", "z-"} and max(map(abs, got.values())) < .15 and "also" not in said.split("(main)")[1]


def test_a_wall_that_stands_elsewhere(faces):
    """the walk has it .2 ft nearer to the room than the model"""
    said = faces(cloud(*room(west=10.2)), model())
    assert off(said)["x+"] == pytest.approx(2.4, abs=.15) and abs(off(said)["x-"]) < .15 and re.search(r"x\+ .* photo .* \+2\.\d in +\d+  all of it", said)
    slab_ = faces(cloud(*room(west=10.2)), None)
    assert "NO house.glb BESIDE IT" in slab_ and off(slab_)["x+"] == pytest.approx(2.4, abs=.15)


def test_a_wall_that_is_drawn_as_a_part_before_the_outline(faces):
    walk = cloud(*room(west=10.5))
    said = faces(walk, [*model(), slab("feature_lining", [10, 4, 0], [10.5, 20, 8])])
    assert abs(off(said)["x+"]) < .15 and "a part 6 in before the outline" in said
    said = faces(walk, [*model(), slab("feature_lining", [10, 12, 0], [10.5, 20, 8])])      # and one that covers only half of it
    line = next(l for l in said.splitlines() if re.match(r"  x\+ ", l))
    assert sorted(round(float(a or b)) for a, b in re.findall(r"([+-]\d+\.\d) in +\d+  |also ([+-]\d+\.\d) in", line)) == [0, 6] and re.search(r"\+6\.\d in .* y 4\.\d\.\.1[12]\.\d", line)


def test_what_faces_refuses(faces, tmp_path):
    with pytest.raises(SystemExit, match="no place in the house"):
        faces(cloud(*room(), held="z"))
    with pytest.raises(SystemExit, match="There are a"):
        faces(cloud(*room()), room="c")
    (tmp_path / "house.toml").write_text("")
    with pytest.raises(SystemExit, match="is no house.json"):
        missed.faces(SimpleNamespace(house=str(tmp_path / "house.toml"), walks=["walk.npz"], room=None))


# ---- find

@pytest.fixture
def find(files, monkeypatch, tmp_path, capsys):
    """What find says of a walk, and the list that it writes. The walk is a file, as find opens it itself"""
    def said(P, N, grey=90, **more):
        np.savez(tmp_path / "walk.npz", P=P, N=N, **({"C": np.full(P.shape, grey, "u1")} if grey else {}), src=np.zeros(len(P), "u1"))
        (tmp_path / "house.glb").write_text("")
        files[str(tmp_path / "house.glb")] = model()
        missed.find(SimpleNamespace(**{**dict(model=str(tmp_path / "house.glb"), out=str(tmp_path / "left.json"), walks=[str(tmp_path / "walk.npz")], items=None, drawn=None, floors="0=0", off=.21, outside=False, skip="(site|foundation)"), **more}))
        return capsys.readouterr().out, json.loads((tmp_path / "left.json").read_text())
    return said


def test_what_the_model_lacks_is_found(find, tmp_path):
    """a board .5 ft before a wall, of 2 x 3 ft; and by the rooms it is inside"""
    w = cloud(*room(), surface(0, 1, 10.5, [10, 8, 3], [10.5, 10, 6], 900))
    said, left = find(w.P, w.N)
    (one,), = left
    assert "No rooms: --items gives them" in said and np.allclose(one["n"], [1, 0, 0], atol=.05) and np.allclose(one["c"], [10.5, 9, 4.5], atol=.1) and one["area"] == pytest.approx(6, abs=.8) and one["off_in"] == pytest.approx(6, abs=.3)
    (tmp_path / "items.jsonl").write_text(json.dumps(dict(code="none", name="the room", type="area", geom=dict(level=0, outline=[[10, 4], [23, 4], [23, 20], [10, 20]]))) + "\n")
    said, left = find(w.P, w.N, items=str(tmp_path / "items.jsonl"), grey=None)
    assert "No rooms" not in said and left[0][0]["room"] == "the room" and (one["rgb"], left[0][0]["rgb"]) == ([90, 90, 90], None)      # the second walk has no colours
    with pytest.raises(SystemExit, match="lie outside of what was looked at"):      # with --outside, all that is in the room
        find(w.P, w.N, items=str(tmp_path / "items.jsonl"), outside=True)


def test_nothing_is_found_where_nothing_is(find):
    w = cloud(*room())
    said, left = find(w.P, w.N, outside=True)
    assert "also with --outside" in said and "nothing found" in said and left == []


def test_a_walk_in_another_place_was_not_compared(find):
    w = cloud(*room())
    with pytest.raises(SystemExit, match="NOTHING WAS COMPARED"):
        find(w.P + 500, w.N)


# ---- several walks

@pytest.fixture
def two_walks(monkeypatch):
    """Captures and clouds that are not there; together.join is asked, and says that b lies 7 ft along x and c nowhere"""
    import fusion
    import made
    import place
    import roomcapture
    import together
    asked, photos = {}, made.capture(made.still("0003", picture=np.zeros((300, 400, 3))), made.still("0008", picture=np.zeros((300, 400, 3)))).stills

    def join(walks, placed, same, never, told, watch):
        asked.update(told=told, watch=watch, names=[w.name for w in walks], tells=[w.tell for w in walks], placed=placed, same=same, never=never)
        a, b, c = (together.alone(w, placed.get(w.name)) for w in walks[:3])
        moved = together.Unit(b, 0, [7, 0, 0], fixed=bool(same))
        moved.ask = "a", "b", place.Place(np.radians(90), [7, 0, .5]), (("stills/0003.jpg", 3., np.array([0, 0, -2.])), ("stills/0008.jpg", 61., np.array([.5, 0, -2])))
        return [together.Unit(a, fixed=True), moved], [(c, "it looks through walls", [("a", "c", place.Place(0, [1, 2, 3]), None)])]
    path = SimpleNamespace(**{**vars(missed.os.path), "exists": lambda f: True})   # for missed alone: pathlib asks os.path too
    monkeypatch.setattr(missed, "os", SimpleNamespace(**{**vars(missed.os), "path": path}))
    monkeypatch.setattr(roomcapture, "Session", lambda f: SimpleNamespace(info=dict(id="id-" + f[:-4]), main_world=lambda: "w", stills=photos))
    monkeypatch.setattr(together, "walk", lambda s, name, tell: SimpleNamespace(name=name, tell=tell, id=s.info["id"], world="w", p=np.zeros((9, 3)), n=np.zeros((9, 3)), air=np.zeros((0, 3))))
    monkeypatch.setattr(together, "join", join)
    monkeypatch.setattr(fusion, "kept", lambda s, world, say: dict(p=np.array([[1., 2, -3]]) * .3048, n=np.array([[0., 1, 0]])))
    asked["real"] = missed.capture_id, place.load
    monkeypatch.setattr(missed, "capture_id", lambda f: "id-" + f[:-4])
    monkeypatch.setattr(place, "load", lambda f, s, w: place.Place(0, [0, 0, 0]))
    return asked


def test_join_writes_what_is_placed_and_names_the_rest(two_walks, monkeypatch, tmp_path, capsys):
    import made
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path), "a.zip", "b.zip", "c.zip", "--place", "a.npz"])
    missed.main()
    said = capsys.readouterr().out
    assert two_walks["names"] == ["a", "b", "c"] and list(two_walks["placed"]) == ["a"]
    assert sorted(f.name for f in tmp_path.iterdir()) == ["a.npz", "b.npz", "compare-1.jpg"] and "NOT PLACED c: it looks through walls" in said
    w = next(missed.clouds([str(tmp_path / "b.npz")]))                     # 1 to the right, 2 up, 3 ahead, and 7 along x
    assert np.allclose(w.P, [[8, 3, 2]], atol=1e-5) and np.allclose(w.N, [[0, 0, 1]])
    assert w.held == "z" and "catalog_apply" not in said and "FITS HERE, not confirmed" in said
    (f, _, x), (_, _, y), _ = made.LENS                                # half a metre to the right, two ahead
    assert f"a.zip stills/0003.jpg (second 3.00), pixel {x:.0f} {y:.0f}\n" in said and f"b.zip stills/0008.jpg (second 61.00), pixel {x + f / 4:.0f} {y:.0f}\n" in said and "Is the ring on the same spot" in said
    assert "--same a b 90.00 7.00 0.00 0.50 " in said
    assert "no photo can confirm this: a and c" in said and "--not a c 0.00 1.00 2.00 3.00" in said


def test_answers_go_to_join_and_what_is_confirmed_is_for_the_catalog(two_walks, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path), "a.zip", "b.zip", "c.zip", "--place", "a.npz", "--same", "a", "x/b.zip", "90", "7", "0", "-.5", "--not", "b", "c", "0", "-1", "2", "3"])
    missed.main()
    (a, b, p), = two_walks["same"]
    (c, d, q), = two_walks["never"]
    assert (a, b, c, d) == ("a", "b", "b", "c") and np.isclose(p.turn, np.pi / 2) and p.move.tolist() == [7, 0, -.5] and q.move.tolist() == [-1, 2, 3]
    assert next(missed.clouds([str(tmp_path / "b.npz")])).held == "xyz" and "catalog_apply" in capsys.readouterr().out


class Drifting:
    """a capture that is put right for its drift, which works once"""
    drift = None

    def __init__(self, f):
        import made
        self.info, self.stills = dict(id="id-" + f[:-4]), made.capture(*(made.still(n, picture=np.zeros((300, 400, 3))) for n in ("0003", "0008"))).stills

    def main_world(self):
        return "w"

    def bend(self, place):
        assert self.drift is None, "put right already"
        self.drift = place


def test_a_placed_walk_that_drifted_is_put_right_once(two_walks, monkeypatch, tmp_path):
    import place
    import roomcapture
    monkeypatch.setattr(roomcapture, "Session", Drifting)
    monkeypatch.setattr(missed, "capture_id", two_walks["real"][0])
    monkeypatch.setattr(place, "load", two_walks["real"][1])
    drift = np.array([[0., 0, 0, 0, 0], [9, 1, 0, 0, 0]])
    np.savez(tmp_path / "in.npz", th=0., t=np.zeros(3), held="xyz", capture="id-a", world="w", drift=drift)
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path / "out"), "a.zip", "b.zip", "c.zip", "--place", str(tmp_path / "in.npz")])
    missed.main()
    with np.load(tmp_path / "out" / "a.npz") as z:
        assert np.array_equal(two_walks["placed"]["a"].drift, drift) and "drift" in z


def test_a_walk_that_slid_and_has_no_place_is_put_right_and_placed_by_what_it_saw(two_walks, monkeypatch, tmp_path, capsys):
    """b was put right in a frame turned by a quarter, where it slid along x: 1 ft along what the phone calls -y. join lays b unturned"""
    import place
    import roomcapture
    import together
    seen, walk = {}, together.walk
    monkeypatch.setattr(roomcapture, "Session", Drifting)
    monkeypatch.setattr(together, "walk", lambda s, name, tell: (seen.update({name: s.drift}), walk(s, name, tell))[1])
    monkeypatch.setattr(missed, "capture_id", two_walks["real"][0])
    monkeypatch.setattr(place, "load", two_walks["real"][1])
    np.savez(tmp_path / "b.npz", th=np.pi / 2, t=np.zeros(3), held="z", capture="id-b", world="w", drift=np.array([[0., 0, 0, 0, 0], [9, 1, 0, .5, .1]]))
    np.savez(tmp_path / "c.npz", th=0., t=np.zeros(3), held="z", capture="id-c", world="w")
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path / "out"), "a.zip", "b.zip", "c.zip", "--place", str(tmp_path / "b.npz"), "--place", str(tmp_path / "c.npz")])
    missed.main()
    assert seen["a"] is None and seen["b"] is not None and two_walks["placed"] == {} and "up to 1.1 ft" in capsys.readouterr().out
    with np.load(tmp_path / "out" / "b.npz") as z:
        assert z["t"].tolist() == [7, 0, 0] and np.allclose(z["drift"], [[0, 0, 0, 0, 0], [9, 0, -1, .5, .1]]) and z["held"] == "z"
    with np.load(tmp_path / "out" / "a.npz") as z:
        assert "drift" not in z


def test_what_the_placed_walk_says_goes_by_its_place(monkeypatch, tmp_path):
    """the placed walk lies 30 ft off, turned by 40 degrees, and so does the place that is asked about: they agree. With its capture its drift is put right once"""
    import roomcapture
    import test_together as made_up
    import together
    first, second = made_up.walk("first", (6, 6), (11, 5)), made_up.walk("second", (12, 4), (18, 5), at=made_up.BEGAN)
    there = together.places.Place(np.radians(40), [30, 0, 0])
    q = together.on(there, made_up.BEGAN)
    monkeypatch.setattr(roomcapture, "Session", Drifting)
    monkeypatch.setattr(together, "walk", lambda s, name: second if s == "this" else first)
    np.savez(tmp_path / "a.npz", th=there.turn, t=there.move, P=there.points(together.rot_back(first.p)), N=together.rot(first.n, there.turn), src=np.zeros(len(first.p), "u1"), held="xyz", capture="id-a", world="w", drift=np.zeros((1, 5)))
    for its in ("a.zip", None):
        (words, against), (_, other) = missed.seen_by(str(tmp_path / "a.npz"), its, "this", "w", [(1, q.turn, *q.move, None), (1, q.turn, *(q.move + [3, 0, 0]), None)])
        assert against is None and "0.0% looked through" in words and "looks through" in other


@pytest.mark.parametrize("spot, says", [
    (["a.zip", "0003", "200", "150", "b", "stills/0008.jpg", "210", "160"], None), (["a", "0004", "1", "1", "b", "0008", "1", "1"], "a has no photo 0004"),
    (["d", "0003", "1", "1", "b", "0008", "1", "1"], "d is none of the captures"), (["a", "0003", "9", "9", "b", "0008", "1", "1"], "no depth in photo 0003 of a at 9 9"), (["a", "0003", "x", "1", "b", "0008", "1", "1"], "A PHOTO X Y"),
    (["a", "0003", "200", "150", "a", "0008", "1", "1"], "two walks, not of one")])
def test_named_spots_go_to_join_as_points(two_walks, monkeypatch, tmp_path, spot, says):
    import roomcapture
    monkeypatch.setattr(roomcapture.Still, "point_at", lambda t, x, y: dict(source="depth", position=np.array([x, y, int(t.id)])) if x != 9 else dict(source=None))
    monkeypatch.setattr(roomcapture, "Session", lambda f, make=roomcapture.Session: SimpleNamespace(**{**vars(make(f)), "main_world": lambda: "w-a"}))
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path / "out"), "a.zip", "b.zip", "c.zip", "--spot", *spot])
    if says:
        with pytest.raises(SystemExit, match=says):
            missed.main()
        return
    missed.main()
    (a, b, p, q), = two_walks["told"]
    assert (a, b, *p, *q) == ("a", "b", 200, 150, 3, 210, 160, 8)


def test_a_spot_may_be_named_in_the_video(two_walks, monkeypatch, tmp_path):
    import measure
    import roomcapture
    monkeypatch.setattr(roomcapture, "Session", lambda f, make=roomcapture.Session: SimpleNamespace(**{**vars(make(f)), "main_world": lambda: "w-a"}))
    monkeypatch.setattr(measure, "filmed", lambda s, world, second: (SimpleNamespace(world=world, point_at=lambda x, y: dict(source="depth", position=np.array([x, y, second]))), None))
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path / "out"), "a.zip", "b.zip", "c.zip", "--spot", "a", "7.25", "20", "15", "b", "26.2", "21", "16"])
    missed.main()
    (_, _, p, q), = two_walks["told"]
    assert (*p, *q) == (20, 15, 7.25, 21, 16, 26.2)


def test_one_limit_is_for_reading_and_joining(two_walks, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path), "a.zip", "b.zip", "c.zip", "--limit", "7"])
    missed.main()
    assert two_walks["watch"].minutes == 7 and two_walks["tells"] == [two_walks["watch"]] * 3
    said = capsys.readouterr().out
    assert "reads b, walk 2 of 3" in said and "writes b and its cloud" in said and "THE TIME WAS UP" not in said


def test_without_a_place_the_walks_are_not_in_the_house(two_walks, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path), "a.zip", "b.zip", "c.zip"])
    missed.main()
    said = capsys.readouterr().out
    assert next(missed.clouds([str(tmp_path / "b.npz")])).held == "z" and "not in the house" in said and "catalog_apply" not in said


@pytest.mark.parametrize("words, why", [(["a.zip"], "two captures at least"), (["a.zip", "x/a.zip"], "one name"), (["a.zip", "b.zip", "--place", "d.npz"], "is of none of these"), (["a.zip", "b.zip", "--same", "a", "d", "0", "0", "0", "0"], "--same: d is none of the captures"), (["a.zip", "b.zip", "--not", "a", "b", "0", "x", "0", "0"], "--not is A B DEG X Y Z")])
def test_what_join_refuses(two_walks, monkeypatch, tmp_path, words, why):
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path), *words])
    with pytest.raises(SystemExit, match=why):
        missed.main()


@pytest.mark.parametrize("limit, why", [("0", "a number of minutes"), ("1", "1 minutes of --limit were up, and nothing was placed. Not read: b, c$")])
def test_a_limit_ends_the_reading(two_walks, monkeypatch, tmp_path, limit, why):
    """each walk takes a minute and a half to read"""
    import together
    now, walk, Watch = [0.], together.walk, together.Watch
    monkeypatch.setattr(together, "Watch", lambda minutes: Watch(minutes, clock=lambda: now[0]))
    monkeypatch.setattr(together, "walk", lambda s, name, tell: (now.append(now.pop() + 90), walk(s, name, tell))[1])
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path), "a.zip", "b.zip", "c.zip", "--limit", limit])
    with pytest.raises(SystemExit, match=why):
        missed.main()


def test_answers_that_clash_place_nothing(two_walks, monkeypatch, tmp_path):
    import together

    def join(*_, **__):
        raise together.Clash("a made-up reason")
    monkeypatch.setattr(together, "join", join)
    monkeypatch.setattr(missed.sys, "argv", ["missed.py", "join", str(tmp_path / "out"), "a.zip", "b.zip"])
    with pytest.raises(SystemExit, match="cannot all be right.*\n.*a made-up reason"):
        missed.main()
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("against", [None, "a made-up reason"])
def test_align_says_what_a_placed_walk_saw(files, align, monkeypatch, against):
    """a place that the placed walk speaks against is not for the catalog"""
    import drift
    files["placed.npz"], asked = cloud(*room()), []
    monkeypatch.setattr(missed, "seen_by", lambda placed, its, session, world, R: asked.append((placed, its, world, len(R))) or [("made-up words", against)] * len(R))
    heights = []
    monkeypatch.setattr(drift, "say_heights", lambda s, world, given: heights.append(given))
    monkeypatch.setattr(missed, "capture_of", lambda f: f[:-4])
    monkeypatch.setattr(missed, "capture_id", lambda f: "its")
    session = SimpleNamespace(floors=lambda w: [SimpleNamespace(y=1., slope=None), SimpleNamespace(y=2., slope="it falls")])
    said, _ = align(cloud(*room(), surface(0, 1, 13., [10, 6, 0], [13, 9, 6])), "placed.npz", "its.zip", "walk.zip", init=[25, 12, 11], of=dict(capture="made-up", world="w-a", session=session))
    assert heights == [[1.]]                                               # one that falls is no step beside another
    assert asked == [("placed.npz", "its.zip", "w-a", 1)] and "both walks: made-up words" in said and ("NOT CERTAIN, so do not record it yet: a made-up reason" in said) == bool(against)
