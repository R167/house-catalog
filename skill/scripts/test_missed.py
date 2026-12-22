"""Places the invented walk of capture/synth.py in a house of its true size and compares what missed.py says with what is true: python -I test_missed.py   (under a minute)"""
import contextlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import trimesh
from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "capture")]
import depthview
import fusion
import missed
import over
import place as places
import roomcapture
import synth
import look                                         # found by over, in model/

F = 3.280839895
X0, Y0 = 10., 20.                                   # where the corner a=0, b=0 of the invented room is in the house: x = 10 + a, y = 20 - b
HOUSE = f"""[house]
name = "Invented"
slug = "invented"
origin = "nowhere"
[faces.main.x]
W = {X0}
E = {X0 + 4 * F}
PW = {X0 + 4.12 * F}
PE = {X0 + 7.12 * F}
[faces.main.y]
S = {Y0 - 5 * F}
N = {Y0}
[[level]]
name = "main"
floor = 0
top = {2.5 * F}
outline = [["W - .5", "S - .5"], ["PE + .5", "S - .5"], ["PE + .5", "N + .5"], ["W - .5", "N + .5"]]
[[room]]
slug = "a"
name = "A"
conf = "assumed"
level = "main"
ceiling = {2.5 * F}
outline = [["W", "S"], ["E", "S"], ["E", "N"], ["W", "N"]]
[[room]]
slug = "b"
name = "B"
conf = "assumed"
level = "main"
ceiling = {2.5 * F}
outline = [["PW", "S"], ["PE", "S"], ["PE", "N"], ["PW", "N"]]
[[opening]]
slug = "doorway"
kind = "opening"
level = "main"
line = [["mid(E, PW)", {Y0 - .6 * F}], ["mid(E, PW)", {Y0 - 1.4 * F}]]
z = [0, {2.03 * F}]
rooms = ["a", "b"]
conf = "assumed"
[[opening]]
slug = "window"
kind = "window"
level = "main"
line = [[{X0 + 1.4 * F}, "N + .25"], [{X0 + 2.6 * F}, "N + .25"]]
z = [{.9 * F}, {1.9 * F}]
rooms = ["a"]
conf = "assumed"
"""


def mesh(plain=synth.mesh):
    """the invented phone mesh with each triangle turned to the camera, as a phone writes it"""
    v, f, kinds = plain()
    a, b, c = (v[f[:, i]] for i in range(3))
    away = ((synth.world(synth.SHOTS[0][4]) - a) * np.cross(b - a, c - a)).sum(1) < 0
    return v, np.where(away[:, None], f[:, ::-1], f).astype(f.dtype), kinds


def run(*args):
    """what a command prints; a refusal comes back as its one line"""
    out, was, sys.argv = io.StringIO(), sys.argv, ["missed.py", *map(str, args)]
    try:
        with contextlib.redirect_stdout(out):
            missed.main()
    except SystemExit as e:
        return str(e.code)
    finally:
        sys.argv = was
    return out.getvalue()


def lines(text, source):
    """(position, points) of each surface that a source shows"""
    return [(float(m[1]), int(m[2])) for m in re.finditer(rf"  {source} +(-?\d+\.\d\d) +(\d+) ", text)]


class Missed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.at = pathlib.Path(cls.tmp.name)
        folder = cls.at / "2030-01-01_100000-walk"
        was, synth.walk, synth.mesh = synth.walk, lambda out: None, mesh       # photos and mesh are enough here, and the recording takes most of a minute to draw
        synth.main(str(folder))
        synth.walk = was
        cls.zip, cls.ply, cls.walk, cls.glb = f"{folder}.zip", cls.at / "cloud.ply", cls.at / "walk.npz", cls.at / "house.glb"
        fusion.write_cloud(cls.ply, fusion.fuse(roomcapture.Session(cls.zip), say=lambda *_: None))
        (cls.at / "house.toml").write_text(HOUSE)
        subprocess.run([sys.executable, "-B", "-I", str(HERE / "model" / "build.py"), str(cls.at)], check=True, capture_output=True)
        cls.said = run("align", cls.glb, cls.zip, cls.ply, cls.walk, "--floor", 0, "--at", 12, 24, 5, 18)
        # a slope of 6 in 12 toward y, a flight of steps and a few strays, in a file of their own
        r = np.random.default_rng(1)
        q = np.c_[r.uniform(0, 4, 9000), r.uniform(0, 8, 9000), np.zeros(9000)]
        slope = q + np.c_[np.zeros((9000, 2)), 5 + .5 * q[:, 1] + r.normal(0, .01, 9000)]
        tread = q * [1, .5, 0] + np.c_[np.full(9000, 20.), np.zeros(9000), np.floor(q[:, 1] / 2) * .6 + r.normal(0, .01, 9000)]
        n = np.r_[np.tile(np.array([0, .5, -1]) / np.hypot(.5, 1), (9000, 1)), np.tile([0, 0, 1.], (9000, 1)), np.tile([0, 0, 1.], (12, 1))]
        p = np.r_[slope, tread, r.uniform(40, 41, (12, 3))]
        cls.made = cls.at / "other" / "walk.npz"
        cls.made.parent.mkdir()
        np.savez(cls.made, P=p.astype("f4"), N=n.astype("f4"), src=np.zeros(len(p), "u1"))

    def test_mesh_too_large(self):
        """a mesh with more surface than a house ends in a line, and one huge triangle is left out"""
        big = np.array([[0, 0, 0], [1.3, 0, 0], [0, 1.3, 0]], "f4")
        p, _ = depthview.strewn(np.r_[big, big * 1e5], np.array([[0, 1, 2], [3, 4, 5]]), .004 / F ** 2)
        self.assertTrue(1000 < len(p) <= 5000 and p.max() < 1.31)
        was = roomcapture.Session.mesh
        roomcapture.Session.mesh = lambda s: {s.main_world(): (big, np.tile([0, 1, 2], (100_000, 1)), None)}
        try:
            self.assertIn("more surface than a house", run("align", self.zip, self.ply, self.at / "big.npz"))
        finally:
            roomcapture.Session.mesh = was
        self.assertFalse((self.at / "big.npz").exists())

    def test_find_outside_without_rooms(self):
        """without the rooms nobody can say what is outside: then all is looked at, and never nothing"""
        said = run("find", self.glb, self.at / "left.json", self.walk, "--outside")
        self.assertIn("No rooms: --items gives them", said)
        self.assertGreater(int(re.search(r"(\d+) left to look through", said)[1]), 1000)
        self.assertNotIn("nothing", said)
        far = self.at / "far.npz"
        with np.load(self.walk) as z:
            np.savez(far, **{**z, "P": z["P"] + 500})
        self.assertIn("NOTHING WAS COMPARED", run("find", self.glb, self.at / "left.json", far))

    def test_no_placement(self):
        """one wall and a floor fit in many places of the model: that is said, and nothing is written"""
        r, m = np.random.default_rng(2), 20000
        wall = np.c_[r.uniform(0, 3, m), r.uniform(0, 2.2, m), r.normal(0, .003, m)]
        floor = np.c_[r.uniform(0, 3, m), r.normal(0, .003, m), r.uniform(0, 2, m)]
        n = np.r_[np.tile([0, 0, 1.], (m, 1)), np.tile([0, 1., 0], (m, 1))]
        fusion.write_cloud(self.at / "wall.ply", dict(p=np.r_[wall, floor], n=n, c=np.full((2 * m, 3), 90, "u1"), maps=np.ones(2 * m, "u2")))
        said = run("align", self.glb, self.at / "wall.ply", self.at / "no.npz", "--floor", 0, "--at", 12, 24, 5, 18)
        self.assertRegex(said, "NO PLACEMENT: .*nothing holds [xy]")
        self.assertFalse((self.at / "no.npz").exists())

    def surfaces(self, box, *want, within=.03, sources=("photo", "mesh")):
        said = run("face", self.walk, box)
        for source in sources:
            got = lines(said, source)
            self.assertEqual(len(got), len(want), said)
            for (at, _), w in zip(got, want):
                self.assertAlmostEqual(at, w, delta=within, msg=said)

    def test_face_walls(self):
        """each face where it is, from the side it looks to"""
        self.surfaces("x+;9,11;5,18;1,7", X0)
        self.surfaces("x-;22,24;5,14;1,7", X0 + 4 * F, sources=["mesh"])              # no photo looks that way
        self.surfaces("y-;10.5,14;19,21;1,7", Y0)
        self.assertIn("too few points", run("face", self.walk, "x-;9,11;5,18;1,7"))

    def test_face_several(self):
        """floor, bed and table are three surfaces in one box"""
        self.surfaces("z+;10,18;5,16;-1,3", 0, .55 * F, .6 * F)

    def test_face_steps(self):
        got = lines(run("face", self.made, "z+;19,25;-1,5;-1,3"), "photo")
        self.assertEqual([round(z, 1) for z, _ in got], [0, .6, 1.2, 1.8])
        self.assertEqual(sum(n for _, n in got), 9000)

    def test_face_fit(self):
        said = run("face", self.made, "z-;0,4;0,8;4,10", "--fit")
        self.assertRegex(said, r"\+6\.0\d in per ft of y")
        self.assertRegex(said, r"tilt 26\.[56] degrees from z-")
        self.assertIn("residual 0.11 in", said)

    def test_face_table(self):
        said = run("face", self.made, "z-;-2,4;0,8;4,10", "--step", 2)
        rows = {r[:9].strip(): r[9:] for r in said.splitlines() if re.match(r" +\d+\.\d\d ", r)}
        self.assertEqual(rows["1.00"].split(), ["5.50", "5.50"], said)
        self.assertRegex(rows["7.00"], r"^ {8}(    8\.(49|50|51)){2}$", said)

    def test_face_walks_of_one_name(self):
        said = run("face", self.walk, self.made, "x+;9,11;5,18;1,7")
        self.assertIn("other/walk.npz", said)
        self.assertRegex(said, r"other/walk.npz +photo +too few points \(0\)")

    def picture(self, *args):
        said = run("cut", self.at / "cut.png", *args)
        self.assertIn("cut.png: ", said)
        return said, np.asarray(Image.open(self.at / "cut.png")).astype(int)

    def test_cut_colours(self):
        """the bed is red in the photos' colours, and the higher of two surfaces is red by height"""
        q = 620 / 10                                                          # pixels per foot of a cut 11 wide and 10 high
        at = lambda im, x, y: im[int((16 - y) * q), int((x - 10) * q)]
        plan = f"{self.walk};z;1;1.2;10,21;6,16"
        _, im = self.picture(plan, "--color", "photo")
        r, g, b = at(im, 14.5, 11.5)
        self.assertGreater(r, 150)
        self.assertGreater(r - g, 90)
        _, im = self.picture(plan, "--color", "height")
        self.assertGreater(at(im, 14.5, 11.5)[0], 200)                        # the bed, 1.8 of -.2..2.2
        self.assertGreater(at(im, 18.55, 9.45)[2], 150)                       # the floor
        _, im = self.picture(plan)
        self.assertGreater((im[..., 2] - im[..., 0] > 60).sum(), 500)         # blue for the depth of photos, as it was

    def test_cut_model(self):
        """the model's lines are there only with a model"""
        plan = f"{self.walk};z;4;.15;9,24;3,21"
        red = lambda im: ((im[..., 0] == 210) & (im[..., 1] == 0)).sum()
        self.assertEqual(red(self.picture(plan)[1]), 0)
        run("cut", self.glb, self.at / "cut.png", plan)
        self.assertGreater(red(np.asarray(Image.open(self.at / "cut.png")).astype(int)), 500)

    def test_cut_ply(self):
        """a cloud that is not placed says its frame, and the floor is where the invented phone began over it"""
        said, _ = self.picture(f"{self.ply};z;0;9;-15,15;-15,15", "--color", "photo")
        self.assertIn("not placed in the house. Feet, z up", said)
        said, _ = self.picture(f"{self.ply};z;50;1;-15,15;-15,15")
        self.assertIn("0 points. None in this cut; the cloud spans", said)
        said = run("face", self.ply, "z+;-20,20;-20,20;-6,-4")
        self.assertAlmostEqual(lines(said, "photo")[0][0], synth.FLOOR * F, delta=.03, msg=said)

    WALLS = ("--face", f"x+={X0}", "--face", f"x-={X0 + 4 * F}", "--face", f"y-={Y0}", "--face", f"y+={Y0 - 5 * F}")

    def test_align_model(self):
        """the walk lies where it is true, and the room, the same when turned half round, is said to fit twice"""
        self.assertRegex(self.said, r"turned (25\.0\d|24\.9\d) degrees")
        self.assertIn("held by surfaces across", self.said)
        self.assertNotIn("nothing held", self.said)
        self.assertRegex(self.said, r"a second placement fits nearly as well \(\d+% of the first\): --init (204\.9|205\.0)")
        z = np.load(self.walk)
        self.assertEqual((str(z["capture"]), str(z["world"]), str(z["held"])), ("2030-01-01_100000-walk", "w-a", "xyz"))
        p = z["P"][z["src"] == 0]
        true = lambda q: np.c_[X0 + q[:, 0], Y0 - q[:, 2], q[:, 1]]
        raw, _, _ = missed.ply(self.ply)
        world = np.c_[raw[:, 0], raw[:, 2], -raw[:, 1]] / F
        self.assertLess(np.abs(p - true((world - synth.ORIGIN) @ synth.M * F)).max(), .06)

    def test_align_place(self):
        """what align prints for the catalog puts the walk there again, without a model"""
        fields = json.loads(re.search(r'^  (\{"attrs".*)$', self.said, re.M)[1])
        self.assertIn("how well it fits:", self.said)
        self.assertRegex(self.said, "not true of the photos 0007")
        (self.at / "record.json").write_text(json.dumps({"entities": [fields]}))
        out = self.at / "again.npz"
        said = run("align", self.zip, self.ply, out, "--place", self.at / "record.json")
        self.assertNotIn("WARNING", said)
        self.assertNotIn("catalog_apply", said)
        a, b = np.load(self.walk), np.load(out)
        self.assertLess(np.abs(a["P"] - b["P"]).max(), .003)
        self.assertEqual(str(b["held"]), "xyz")
        self.assertIn("lacks frame_x", run("align", self.zip, self.ply, out, "--place", self.at / "house.json"))
        self.assertIn("leave the model", run("align", self.glb, self.zip, self.ply, out, "--place", self.at / "record.json"))

    def test_over(self):
        """the model behind a pixel, and its edges where the photo has them"""
        cmd = lambda *a: self.capture(*a)
        s = roomcapture.Session(self.zip)
        t = s.still("0003")                                                # the window, in the middle of the wall b = 0
        x, y, _ = t.cam.project(synth.world((2.0, 1.4, 0)))
        u, v = t.to_view(x, y)
        said = cmd("point", self.zip, "0003", u, v, "--model", self.glb, "--place", self.walk)
        self.assertRegex(said, r"window|glass|pane")
        x, y, _ = t.cam.project(synth.world((1.1, 1.4, 0)))
        u, v = t.to_view(x, y)
        said = cmd("point", self.zip, "0003", u, v, "--model", self.glb, "--place", self.walk)
        self.assertIn("wall", said)
        self.assertIn("the depth agrees", said)
        t = s.still("0001")                                                # the bed is in no model
        x, y, _ = t.cam.project(synth.world((1.1, .55, 2.2)))
        u, v = t.to_view(x, y)
        self.assertIn("in NEARER than walls", cmd("point", self.zip, "0001", u, v, "--model", self.glb, "--place", self.walk))
        one = said + cmd("point", self.zip, "0001", u, v, "--model", self.glb, "--place", self.walk)
        x, y, _ = s.still("0003").cam.project(synth.world((1.1, 1.4, 0)))
        both = ["0003", *s.still("0003").to_view(x, y), "0001", u, v]
        self.assertEqual(cmd("point", self.zip, "--each", *both, "--model", self.glb, "--place", self.walk), one)      # both in one start
        folder = self.at / "layers"                                        # a layer that was not given is named, once for the call
        folder.mkdir()
        shutil.copy(self.glb, folder / "house.glb")
        scene = trimesh.Scene()
        scene.add_geometry(trimesh.creation.box(), node_name="chair", geom_name="chair")
        (folder / "furnishings.glb").write_bytes(scene.export(file_type="glb"))
        said = cmd("point", self.zip, "--each", *both, "--model", folder / "house.glb", "--place", self.walk)
        self.assertEqual((said.count("ONLY house.glb GIVEN"), said.count("pixel ")), (1, 2), said)
        said = cmd("point", self.zip, "--each", *both, "--model", folder / "house.glb", "--model", folder / "furnishings.glb", "--place", self.walk)
        self.assertNotIn("GIVEN", said)
        said = cmd("over", self.zip, self.at / "over.jpg", self.glb, "0001", "0003", "--place", self.walk)
        self.assertRegex(said, r"(floor|wall)[^\n]*NEARER")
        self.assertTrue((self.at / "over.jpg").exists())
        place = places.load(str(self.walk), s)
        t = s.still("0003")
        part, away, _, line = over.view(look.rasterizer(), over.parts([str(self.glb)]), place, t.cam)
        k = part.shape[1] / t.cam.w
        far = []
        for a, b in ((1.4, .9), (2.6, .9), (1.4, 1.9), (2.6, 1.9)):           # the four corners of the window: an edge runs through each
            x, y, _ = t.cam.project(synth.world((a, b, 0)))
            i, j = int((y + .5) * k), int((x + .5) * k)
            p, q = np.nonzero(line[i - 25:i + 26, j - 25:j + 26])
            far.append(np.hypot(p - 25, q - 25).min())
        self.assertLess(max(far), 8, far)
        self.assertIn("needs the walk's place", cmd("over", self.zip, self.at / "o.jpg", self.glb, "0001"))

    def capture(self, *args):
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                roomcapture.main([str(a) for a in args])
        except SystemExit as e:
            return str(e.code)
        return out.getvalue()

    def test_align_walk(self):
        """by another walk that is placed, and with moves of its own for a walk that did not slide"""
        out = self.at / "second.npz"
        said = run("align", self.walk, self.zip, self.ply, out, "--floor", 0, "--at", 12, 24, 5, 18)
        a, b = np.load(self.walk), np.load(out)
        self.assertLess(np.abs(a["P"] - b["P"]).max(), .08, said)
        said = run("align", self.walk, self.zip, self.ply, out, "--place", self.walk, "--drift")
        self.assertIn("NO DRIFT TO SPEAK OF", said)
        self.assertNotIn("drift", np.load(out))
        self.assertIn("--drift needs the capture", run("align", self.walk, self.ply, out, "--place", self.walk, "--drift"))
        self.assertIn("no place in the house itself", run("align", self.unplaced(), self.zip, self.ply, out, "--floor", 0, "--at", 12, 24, 5, 18))

    def unplaced(self):
        out = self.at / "nowhere.npz"
        z = np.load(self.walk)
        np.savez(out, **{k: z[k] for k in z if k != "held"}, held="z")
        return out

    def test_align_faces(self):
        """walls that are known place it as well as the model does; a wrong one is said to be off"""
        out = self.at / "faces.npz"
        said = run("align", self.zip, self.ply, out, *self.WALLS)
        self.assertRegex(said, r"known face y-=20: .*mesh 20\.00, [+-]0\.0 in")
        self.assertIn("a second placement fits nearly as well", said)
        said = run("align", self.zip, self.ply, out, *self.WALLS, "--init", 25, 16.5, 11.8)
        self.assertNotIn("WARNING", said)
        self.assertAlmostEqual(lines(run("face", out, "z+;11,16;10.5,14;1,1.9"), "photo")[0][0], .55 * F, delta=.03)          # the bed is where it is true
        said = run("align", self.zip, self.ply, out, *self.WALLS[:2], "--face", f"x-={X0 + 4 * F + .2}", *self.WALLS[4:], "--init", 25, 16.5, 11.8)
        off = [float(v) for v in re.findall(r"known face x.*?mesh \S+ ([+-]\d+\.\d) in", said)]
        self.assertEqual(len(off), 2, said)
        self.assertAlmostEqual(off[0] - off[1], 2.4, delta=.2, msg=said)

    def test_align_alone(self):
        """without a model, a face or the zip the walls run along the axes, and it is said that nothing holds x and y"""
        out = self.at / "alone.npz"
        said = run("align", self.ply, out)
        self.assertEqual(len(re.findall("WARNING: nothing held [xy]: its 0 is where the phone began", said)), 2, said)
        self.assertEqual(str(np.load(out)["held"]), "z")
        self.assertNotIn("catalog_apply", said)
        self.assertAlmostEqual(lines(run("face", out, "z+;-20,20;-20,20;-1,1"), "photo")[0][0], 0, delta=.03)
        said = run("align", self.ply, out, "--face", f"y-={Y0}")
        self.assertRegex(said, "nothing held x")
        self.assertNotIn("nothing held y", said)

    def test_faces(self):
        """the true model is off by nothing, and a wall moved in it by .2 ft is off by that"""
        house = json.loads((self.at / "house.json").read_text())
        off = lambda said: {(m[1], m[2]): float(m[3]) for m in re.finditer(r"^  ([xyz][+-]) .*  (photo|mesh) +-?\d+\.\d\d +([+-]\d+\.\d) in", said, re.M)}
        got = off(run("faces", self.at / "house.json", self.walk, "--room", "a"))
        self.assertEqual({k for k, s in got if s == "mesh"}, {"x+", "x-", "y+", "y-", "z+", "z-"})
        self.assertLess(max(abs(v) for v in got.values()), .35, got)
        def built(name, text):
            (self.at / name).mkdir()
            (self.at / name / "house.toml").write_text(text)
            subprocess.run([sys.executable, "-B", "-I", str(HERE / "model" / "build.py"), str(self.at / name)], check=True, capture_output=True)
            return self.at / name / "house.json"
        said = run("faces", built("moved", HOUSE.replace(f"W = {X0}", f"W = {X0 + .2}")), self.walk)
        got = off(said)
        self.assertAlmostEqual(got["x+", "mesh"], -2.4, delta=.35)
        self.assertRegex(said, r"x\+ .* mesh .* -2\.\d in +\d+  all of it")
        self.assertLess(abs(got["x-", "mesh"]), .35)
        # the outline lies .5 ft behind the wall that is there, which is drawn as a part: then as a part of it only
        moved = HOUSE.replace(f"W = {X0}", f"W = {X0 - .5}").replace('"W - .5"', '"W - 1"')
        for name, low, want in (("part", "S", {0.}), ("half", f"{Y0 - 2.5 * F}", {6., 0.})):
            said = run("faces", built(name, moved + f'''[[part]]
name = "feature_a-lining"
parent = "level_main"
material = "wall"
solid = [{{box = ["W", {X0}, "{low}", "N", 0, {2.5 * F}]}}]
conf = "assumed"
'''), self.walk, "--room", "a")
            line = next(l for l in said.splitlines() if re.match(r"  x\+ .*mesh", l))
            got = {float(v) for v in re.findall(r"([+-]\d+\.\d) in \(|([+-]\d+\.\d) in +\d+  ", line) for v in v if v}
            self.assertTrue(all(any(abs(g - w) < .4 for g in got) for w in want) and len(got) == len(want), said)
        self.assertRegex(line, r"\+6\.\d in .* y 4\.\d..11\.\d")                     # where that part of the wall is not drawn
        bare = self.at / "bare"
        bare.mkdir()
        (bare / "house.json").write_text(json.dumps(house))
        self.assertIn("NO house.glb BESIDE IT", run("faces", bare / "house.json", self.walk))
        alone = self.at / "nowhere.npz"
        run("align", self.ply, alone)
        for args, want in (((self.at / "house.json", alone), "no place in the house"), ((self.at / "house.toml", self.walk), "is no house.json"), ((self.at / "house.json", self.walk, "--room", "c"), "There are a, b")):
            self.assertIn(want, run("faces", *args))

    def test_refusals(self):
        """one line that says what to do"""
        for args, want in (((self.ply,), "last the file to write"), ((self.glb, self.ply, "w.npz"), "needs --floor"), (("none.zip", self.ply, "w.npz"), "no capture none.zip"), ((self.ply, "w.npz", "--face", "x=3"), "cannot read the face"),
                           ((self.glb, self.ply, "w.npz", "--floor", 0, "--at", 500, 510, 0, 9), "make the box larger"), ((self.glb, self.ply, "w.npz", "--floor", 90, "--at", 0, 50, 0, 50), "nothing near a floor")):
            said = run("align", *args)
            self.assertIn(want, said)
            self.assertNotIn("Traceback", said)
        plan = f"{self.walk};z;4;.15;9,24;3,21"
        for args, want in (((plan,), "name the picture"), (("cut.png", f"{self.walk};z;4;9,24;3,21"), "cannot read the cut"), (("cut.gif", plan), "end in .png"), (("none.glb", "cut.png", plan), "no file none.glb"),
                           ((self.at / "house.toml", "cut.png", plan), "is no model"), (("cut.png", f"{self.at / 'house.toml'};z;4;.15;9,24;3,21"), "is no placed walk"), (("none/cut.png", plan), "cannot write"),
                           (("cut.png", f"{self.made};z;4;.15;9,24;3,21", "--color", "photo"), "has no colours")):
            said = run("cut", *args)
            self.assertIn(want, said)
            self.assertNotIn("\n", said)
        box = "x+;9,11;5,18;1,7"
        for args, want in (((self.walk,), "name a walk and a box"), ((self.walk, "x;9,11;5,18;1,7"), "cannot read the box"), ((self.walk, "x+;11,9;5,18;1,7"), "smaller number first"), (("none.npz", box), "no file none.npz"),
                           ((self.at / "house.toml", box), "missed.py align"), ((self.walk, box, "--step", 0), "length in feet"), ((self.walk, box, "--step", .001), "larger --step")):
            said = run("face", *args)
            self.assertIn(want, said)
            self.assertNotIn("\n", said)


if __name__ == "__main__":
    unittest.main()
