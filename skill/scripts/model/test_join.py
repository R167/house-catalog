"""Changes an invented layer, and joins the work of two agents on the example house: python -I test_join.py"""
import contextlib
import io
import json
import pathlib
import sys
import tempfile
import unittest

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import glb
import join
import layer
import solids as S
import test_glb

EXAMPLE = HERE.parents[1] / "example"


def furniture(path):
    """a chair of two parts, the second of which is two loose blocks, and a lamp, in the hall of the example"""
    w = glb.Writer()
    over = None
    for name in ("house_example", "level_main", "room_main-hall"):
        over = w.node(name, over)
    for name, solids in {"feature_chair": [S.block(15, 16, 5, 6, 0, 1.5), S.block(15, 15.1, 5, 6, 2, 3) + S.block(15.9, 16, 5, 6, 2, 3)], "feature_lamp": [S.block(17, 17.5, 8, 8.5, 0, 5)]}.items():
        thing = w.node(name, over)
        for k, s in enumerate(solids, 1):
            w.node(f"{name}-{k}", thing, w.mesh("", *S.to_mesh(s), w.material("oak", (.7, .5, .3))))
    w.save(path, 0, {})
    return path


class Edits(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = pathlib.Path(t.name).resolve()

    def write(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text if isinstance(text, str) else json.dumps(text))
        return path

    def parts(self, path):
        return {p["name"]: [*p["tris"].reshape(-1, 3).min(0).round(2).tolist(), *p["tris"].reshape(-1, 3).max(0).round(2).tolist()] for p in glb.read(path)}

    def run_it(self, module, *args):
        """what it printed, and how it ended"""
        was, sys.argv, out, end = sys.argv, [module.__name__, *map(str, args)], io.StringIO(), None
        try:
            with contextlib.redirect_stdout(out):
                module.main()
        except SystemExit as e:
            end = e.code
        finally:
            sys.argv = was
        return out.getvalue(), end

    def test_layer(self):
        """moves a chair with all of it, takes a loose piece and a lamp out, and puts a table in with a number of house.toml"""
        old, new = furniture(self.tmp / "old.glb"), self.tmp / "new.glb"
        edits = self.write("edits.toml", """[[drop]]
part = "feature_lamp-.*"
[[move]]
part = "feature_chair"
by = [1, 2, 0]
why = "the photo shows it by the stairs"
[[take]]
part = "feature_chair-2"
box = [15.8, 16.1, 4.9, 6.1, 1.9, 3.1]
[[part]]
name = "feature_table"
parent = "room_main-hall"
material = "blue"
solid = [{box = ["HW", "HW + 2", 8, 9, 0, 2.5]}]
[materials]
blue = [0.2, 0.3, 0.8]
""")
        out, end = self.run_it(layer, old, edits, "--out", new, "--house", EXAMPLE)
        self.assertIsNone(end)
        self.assertIn("gone: feature_lamp (with 1 under it)\nnew: feature_table\n", out)
        got = self.parts(new)
        self.assertEqual((got["feature_chair-1"], got["feature_chair-2"]), ([16, 7, 0, 17, 8, 1.5], [16, 7, 2, 16.1, 8, 3]))
        self.assertEqual((sorted(got), got["feature_table"][5]), (["feature_chair-1", "feature_chair-2", "feature_table"], 2.5))
        self.assertEqual(next(p for p in glb.read(new) if p["name"] == "feature_table")["rgb"].round(2).tolist(), [.2, .3, .8])

    def test_picture_stays(self):
        """a move keeps the picture on a part, and what another node shows of the same mesh; a turned node goes the way of the house"""
        half = 2 ** -.5
        nodes = [dict(name="house_example", children=[1, 2]), dict(name="feature_a", mesh=1, rotation=[0, half, 0, half]), dict(name="feature_b", mesh=1)]
        old = test_glb.file(self.tmp, [dict(name="unused"), dict(name="sign", pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)))], nodes, [[[255, 0, 0], [0, 255, 0]]])
        new = self.tmp / "new.glb"
        self.assertIsNone(self.run_it(layer, old, self.write("e.toml", '[[move]]\npart = "feature_a"\nby = [1, 0, 0]'), "--out", new)[1])
        was, now = glb.read(old), glb.read(new)
        np.testing.assert_allclose(now[0]["tris"], was[0]["tris"] + [1, 0, 0], atol=1e-5)
        np.testing.assert_allclose(now[1]["tris"], was[1]["tris"], atol=1e-6)
        for a, b in zip(was, now):
            np.testing.assert_array_equal(a["uv"], b["uv"])
            np.testing.assert_allclose(a["image"], b["image"])
        self.assertEqual([m["name"] for m in glb.opened(new)[0]["materials"]], ["sign"])

    def test_nothing_fits(self):
        old = furniture(self.tmp / "old.glb")
        for text, want in {'[[move]]\npart = "feature_stool"\nby = [0, 0, 1]\n[[take]]\npart = "feature_lamp"\nbox = [0, 1, 0, 1, 0, 1]': "[[take]] 1: nothing fits part = 'feature_lamp' with a loose piece in box = [0, 1, 0, 1, 0, 1]; [[move]] 1: nothing fits part = 'feature_stool'",
                           '[[move]]\npart = "feature_lamp"\nby = [1, 2]': "[[move]] 1: write by = [x, y, z], in feet, not [1, 2]", '[[turn]]\npart = "x"': "no such table: turn", '[[drop]]\nname = "x"': "[[drop]] 1: lacks part"}.items():
            with self.subTest(want):
                out, end = self.run_it(layer, old, self.write("e.toml", text), "--out", self.tmp / "new.glb")
                self.assertIn(want, end)
                self.assertFalse((self.tmp / "new.glb").exists())

    # ---- join.py
    BENCH = '[[part]]\nname = "feature_bench"\nparent = "room_main-hall"\nmaterial = "%s"\nsolid = [{box = [16, 17, 14, 16, 0, 1.5]}]\n[materials]\n%s = [0.5, 0.4, 0.1]   # by the photo\n'

    def joined(self, zones, *more):
        """zones: name -> file -> text"""
        folders = []
        for zone, files in zones.items():
            folders.append(self.tmp / zone)
            for name, text in files.items():
                self.write(f"{zone}/{name}", text)
        self.out = self.tmp / f"out{len(list(self.tmp.glob('out*')))}"
        return self.run_it(join, EXAMPLE, *folders, "--out", self.out, *more)

    def test_join(self):
        """two agents: one describes the lamp of the layer in the house, the other puts a part of the house into the layer; both draw their corners of the outline of a room, and name colors"""
        old = furniture(self.tmp / "old.glb")
        house = (EXAMPLE / "house.toml").read_text()
        a = {"parts.toml": self.BENCH % ("ochre", "ochre") + '[[part]]\nname = "feature_lamp"\nparent = "room_main-hall"\nmaterial = "ochre"\nsolid = [{box = [17, 17.5, 8, 8.5, 0, 5]}]', "layers.toml": '[[drop]]\npart = "feature_lamp"',
             "runs.json": [dict(table="room", name="main-kitchen", points=[["KW", "S"], ["KE - 0.1", "S"]], **{"from": ["KW", "S"], "to": ["KE", "S"]})]}
        b = {"parts.toml": "[materials]\nochre = [0.5, 0.4, 0.1]\ngreen = [0.1, 0.5, 0.1]\n", "layers.toml": '[[part]]\nname = "feature_vase"\nparent = "room_main-hall"\nmaterial = "green"\nsolid = [{box = [16, 17, 10, 11, 0, 1]}]\n[[part]]\nname = "feature_living-mantel"\nparent = "room_main-hall"\nmaterial = "wood"\nsolid = [{box = ["W + .01", "W + 1.4", 13.3, 18.7, 4.401, 4.6]}]',
             "edits.json": [dict(old=house[house.index('[[part]]\nname = "feature_living-mantel"'):house.index('[[part]]\nname = "feature_living-hearth"')], new=""),
                            dict(old='slug = "main-front-door"\nkind = "door"', new='slug = "main-front-door"\nkind = "opening"', why="no leaf")],
             "runs.json": [dict(table="room", name="main-kitchen", points=[["KE - 0.1", "KN"]], **{"from": ["KE", "KN"], "to": ["KE", "KN"]})]}
        out, end = self.joined(dict(west=a, east=b), "--layer", f"furniture={old}")
        self.assertEqual((end, out.count("\nok ")), (0, 4), out)
        self.assertIn("gone: door_main-front-door (with 1 under it), feature_lamp-1\nnew: feature_bench, feature_vase, open_main-front-door\n", out)
        self.assertIn("moved between layers: from furniture to house: feature_lamp; from house to furniture: feature_living-mantel\n", out)
        text = (self.out / "house.toml").read_text()
        self.assertIn('outline = [["KW", "S"], ["KE - 0.1", "S"], ["KE - 0.1", "KN"], ["KW", "KN"]]', text)
        self.assertEqual(text.count("ochre = "), 1)
        self.assertEqual((EXAMPLE / "house.toml").read_text(), house)
        self.assertEqual(sorted(self.parts(self.out / "furniture.glb")), ["feature_chair-1", "feature_chair-2", "feature_living-mantel", "feature_vase"])

    def test_clashes(self):
        """what two agents both did is told with both names, and nothing is written"""
        door = dict(old='slug = "main-front-door"\nkind = "door"', new='slug = "main-front-door"\nkind = "opening"')
        run = dict(table="room", name="main-kitchen", points=[], **{"from": ["KW", "S"], "to": ["KE", "KN"]})
        layers = "--layer", f"furniture={furniture(self.tmp / 'old.glb')}"
        for want, a, b in (("both have a [[part]] feature_bench", {"parts.toml": self.BENCH % ("ochre", "ochre")}, {"parts.toml": self.BENCH % ("gold", "gold")}),
                           ("both have ochre in [materials]", {"parts.toml": self.BENCH % ("ochre", "ochre")}, {"parts.toml": "[materials]\nochre = [1, 1, 1]"}),
                           ("both change this text of house.toml", {"edits.json": [door]}, {"edits.json": [dict(old='"main-front-door"\nkind', new="x")]}),
                           ("both have the corner ['KE', 'S'] of [[room]] main-kitchen", {"runs.json": [run]}, {"runs.json": [run | {"from": ["KE", "S"]}]}),
                           ("feature_lamp is both in the house and in furniture", {"parts.toml": self.BENCH.replace("feature_bench", "feature_lamp") % ("ochre", "ochre")}, {"parts.toml": ""})):
            with self.subTest(want):
                for z in ("west", "east"):
                    for f in join.FILES:
                        (self.tmp / z / f).unlink(missing_ok=True)
                out, end = self.joined(dict(west=a, east=b), *layers)
                self.assertIn(want, end)
                if "both have" in want or "change" in want:
                    self.assertRegex(end, r"west and \S*east both")
                self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
