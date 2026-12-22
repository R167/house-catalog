"""Lists what the example house has, and tries edits of it: python -I test_try.py"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import look
EXAMPLE = HERE.parents[1] / "example"


def run(script, *args, **more):
    r = subprocess.run([sys.executable, "-I", "-B", str(HERE / script), *map(str, args)], capture_output=True, text=True, **more)
    assert "Traceback" not in r.stderr, r.stderr
    return r


class Try(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        t = tempfile.TemporaryDirectory()
        cls.addClassCleanup(t.cleanup)
        cls.tmp = pathlib.Path(t.name).resolve()
        cls.house = cls.tmp / "house"
        shutil.copytree(EXAMPLE, cls.house)
        assert run("build.py", cls.house).returncode == 0

    def list(self, *args):
        r = run("look.py", self.house / "house.glb", "--list", *args, env={"PATH": ""})  # no compiler
        return r.stdout, r.stderr

    def edited(self, out, *edits, house=None):
        (self.tmp / "edits.json").write_text(json.dumps(edits))
        return run("build.py", house or self.house, "--edits", self.tmp / "edits.json", "--out", self.tmp / out)

    def test_level_names(self):
        """a level's name from somebody else's file does not lead out of the folder"""
        there = self.tmp / "pictures"
        for name in ("../../over", "/tmp/over", "a/b", "-x", "", "main\n"):
            with self.subTest(name):
                doc = json.loads((self.house / "house.json").read_text())
                doc["places"][0]["level"] = name
                (self.tmp / "other.json").write_text(json.dumps(doc))
                r = run("../plan.py", self.tmp / "other.json", there)
                self.assertIn("no name for a level", r.stderr)
                parts = [dict(chain=[f"level_{name}", "floor_x"], name="floor_x", tris=np.zeros((1, 3, 3)))]
                with self.assertRaisesRegex(SystemExit, "no name for a level"):
                    look.floors(parts)
                shutil.rmtree(self.tmp / "named", ignore_errors=True)
                shutil.copytree(EXAMPLE, self.tmp / "named")
                text = (self.tmp / "named" / "house.toml").read_text()
                self.assertIn('name = "main"', text)
                (self.tmp / "named" / "house.toml").write_text(text.replace('name = "main"', f"name = {json.dumps(name)}", 1))
                self.assertIn("no name for a level", run("build.py", self.tmp / "named").stderr)
        self.assertFalse(there.exists())

    def test_list(self):
        everything, _ = self.list()
        self.assertIn("walls_main_exterior", everything)
        self.assertIn("feature_living-mantel", everything)
        named, _ = self.list("--name", "^ceil_")
        self.assertIn("ceil_main-hall", named)
        self.assertNotIn("walls_", named)
        inside, _ = self.list("--in=-1,2,14,14.5,1,2", "--name", "^walls_main|^ceil_|fireplace$")  # the wall and what is before it, cut at the box
        rows = {r.split()[0]: r.split()[1:7] for r in inside.splitlines()[2:]}
        self.assertEqual(rows, {"walls_main_exterior": ["0.00", "0.50", "14.00", "14.50", "1.00", "2.00"], "feature_living-fireplace": ["0.50", "1.60", "14.00", "14.50", "1.00", "2.00"]})

    def test_room(self):
        out, _ = self.list("--room", "main-living-room")
        for line in ("outline, x,y in ft: 0.50,0.50 13.00,0.50 13.00,19.50 0.50,19.50", "ceiling: 8.30 ft over the floor (assumed)", "main-deck-door: door to ext-deck, x,y 4.00,19.75 to 7.00,19.75, 3.00 ft wide, z 0.00 to 6.70", "feature_living-mantel"):
            self.assertIn(line, out)
        self.assertNotIn("walls_", out)
        self.assertIn("sloped", self.list("--room", "upper-bedroom-left")[0])
        self.assertIn("ceiling: none", self.list("--room", "ext-deck")[0])

    def test_list_refuses(self):
        for words, args in {"no room attic; there are main-living-room,": ["--room", "attic"], "six numbers": ["--in", "1,2"], "smaller": ["--in", "2,1,0,1,0,1"], "regular expression": ["--name", "("], "draws nothing": ["--level", "main"]}.items():
            with self.subTest(words):
                self.assertIn(words, self.list(*args)[1])

    def test_edits(self):
        before = {p.name: p.read_bytes() for p in self.house.iterdir()}
        r = self.edited("moved", dict(file="house.toml", old="KN = 12.5 ", new="KN = 13.0 "))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("\nok "), 4)
        self.assertIn("floor_main-kitchen: 0.5000 ft apart", r.stdout)
        self.assertNotIn("floor_main-hall:", r.stdout)
        self.assertEqual({p.name: p.read_bytes() for p in self.house.iterdir()}, before)
        self.assertIn("KN = 13.0 ", (self.tmp / "moved/house.toml").read_text())
        self.assertIn("not empty", self.edited("moved", dict(file="house.toml", old="KN = 12.5 ", new="")).stderr)

    def test_edits_refused(self):
        good = dict(file="house.toml", old="KN = 12.5 ", new="KN = 13.0 ")
        for words, edit in {"edit 2: house.toml does not have this text: 'KN = 99'": dict(file="house.toml", old="KN = 99", new=""), "edit 2: house.toml has this text ": dict(file="house.toml", old='conf = "plan"', new=""),
                            "edit 2: there is no file 'x.toml'": dict(file="x.toml", old="a", new=""), "edit 2: give file, old and new": dict(old="a", new=""), "main-kitchen: an outline is": dict(file="house.toml", old='outline = [["KW", "S"], ["KE", "S"], ["KE", "KN"], ["KW", "KN"]]', new="outline = 5")}.items():
            with self.subTest(words):
                r = self.edited("refused", good, edit)
                self.assertEqual((r.returncode, len(r.stderr.splitlines())), (1, 1), r.stderr)
                self.assertIn(words, r.stderr)
                self.assertFalse((self.tmp / "refused").exists())

    def test_fitted_has_the_last_word(self):
        house = self.tmp / "fitted"
        shutil.copytree(EXAMPLE, house)
        (house / "fitted.json").write_text('{"faces": {"KN": 12.6}}')
        r = self.edited("stays", dict(file="house.toml", old="KN = 12.5 ", new="KN = 13.0 "), house=house)
        self.assertIn("KN got a new number in house.toml, but did not move", r.stdout)


if __name__ == "__main__":
    unittest.main()
