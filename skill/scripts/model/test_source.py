"""Packs an invented house, unpacks it, builds it again, and tries zips that nobody should unpack: python -I test_source.py"""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
EXAMPLE = HERE.parents[1] / "example"

def run(script, *args):
    return subprocess.run([sys.executable, "-I", str(HERE / script), *map(str, args)], capture_output=True, text=True)


class Source(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = pathlib.Path(t.name).resolve()

    def test_round_trip(self):
        house, zipped, again = self.tmp / "house", self.tmp / "a.zip", self.tmp / "again"
        shutil.copytree(EXAMPLE, house)
        toml = house / "house.toml"
        toml.write_text(toml.read_text().replace("[house]\n", '[house]\nmore = "more.json"\n', 1))
        for name, text in {"more.json": '{"words": "from the plan"}', "old.py": "x", "photo.jpg": "x", "backup/house.toml": "x", "notes.md": "x"}.items():
            (house / name).parent.mkdir(exist_ok=True)
            (house / name).write_text(text)
        r = run("build.py", house)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run("source.py", "pack", house, zipped)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(set(zipfile.ZipFile(zipped).namelist()), {"MADE.json", "fit.toml", "house.toml", "more.json", "readings.csv", "readings.jsonl"})
        r = run("source.py", "unpack", zipped, again)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(run("build.py", again).returncode, 0)
        glb = (again / "house.glb").read_bytes()
        self.assertEqual(glb, (house / "house.glb").read_bytes())
        self.assertEqual(json.loads((again / "MADE.json").read_text())["glb_sha256"], hashlib.sha256(glb).hexdigest())
        self.assertIn("not a kind of file", run("source.py", "pack", house, self.tmp / "b.zip", "--also", house / "old.py").stderr)
        toml.write_text(toml.read_text() + '\n[[part]]\nname = "feature_shed"\nsolid = [{box = [0, 1, 0, 1, 0, 1]}]\n')
        self.assertIn("does not build", run("source.py", "pack", house, self.tmp / "b.zip").stderr)

    def test_refused(self):
        link = zipfile.ZipInfo("link.txt")
        link.external_attr = 0o120777 << 16
        for what, names in {"outside": ["../x.txt"], "absolute": ["/x.txt"], "deep": ["a/../../x.txt"], "hidden": [".x.txt"], "backslash": ["..\\x.txt"], "link": [link], "twice": ["x.txt", "X.txt"],
                            "file and folder": ["x.txt", "x.txt/y.txt"], "many": [f"f{i}.txt" for i in range(501)],
                            "compiled": ["plugin.py", "__pycache__/plugin.cpython-313.pyc"], "compiled alone": ["shed.pyc"], "library": ["shed.so"], "capitals": ["shed.PYC"], "cache folder": ["__PYCACHE__/x.py"]}.items():
            with self.subTest(what):
                bad, out = self.tmp / f"{what}.zip", self.tmp / what
                with zipfile.ZipFile(bad, "w") as z:
                    for n in names:
                        z.writestr(n, "x")
                self.assertEqual(run("source.py", "unpack", bad, out).returncode, 1)
                self.assertFalse(out.exists())
        big, size = self.tmp / "big.zip", (64 << 20) + 1
        with zipfile.ZipFile(big, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("x.txt", bytes(size))
        self.assertIn("more than", run("source.py", "unpack", big, self.tmp / "big").stderr)
        # It says that it is small, and is not.
        big.write_bytes(big.read_bytes().replace(size.to_bytes(4, "little"), (9).to_bytes(4, "little")))
        self.assertEqual(run("source.py", "unpack", big, self.tmp / "big").returncode, 1)
        with zipfile.ZipFile(self.tmp / "ok.zip", "w") as z:
            z.writestr("x.txt", "x")
        (self.tmp / "full").mkdir()
        (self.tmp / "full" / "y").write_text("y")
        self.assertIn("not empty", run("source.py", "unpack", self.tmp / "ok.zip", self.tmp / "full").stderr)

    def test_code_is_refused(self):
        """a folder from before, whose description names a plug-in: it is unpacked to read, and nothing runs it"""
        ran, old, house = self.tmp / "ran", self.tmp / "old.zip", self.tmp / "house"
        code, commit = f"open({str(ran)!r}, 'w')\ndef build(h): pass\n", "0123456789" * 4
        files = {"house.toml": (EXAMPLE / "house.toml").read_text().replace("[house]\n", '[house]\nplugin = "plugin.py"\n', 1), "plugin.py": code, "solids.py": code, "run.sh": "exit 1\n",
                 "MADE.json": json.dumps(dict(glb_sha256="", made_with=dict(commit=commit + " and changes since")))}
        with zipfile.ZipFile(old, "w") as z:
            for name, text in files.items():
                z.writestr(name, text)
        r = run("source.py", "unpack", old, house)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("plugin.py, solids.py, run.sh", r.stdout)
        for said in (commit, "does not name"):  # the commit that built it, or that nothing says which
            r = run("build.py", house)
            self.assertEqual(r.returncode, 1)
            self.assertIn("names a plug-in, 'plugin.py'", r.stderr)
            self.assertIn(said, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertFalse((house / "house.glb").exists())
            (house / "MADE.json").write_text("[]")
        (house / "house.toml").write_text((EXAMPLE / "house.toml").read_text())
        self.assertEqual(run("build.py", house).returncode, 0)  # the code beside it is not looked at
        self.assertFalse(ran.exists())

    def test_too_much(self):
        """a slip in a distance or a count ends in one line, and soon"""
        house, plain = self.tmp / "house", (EXAMPLE / "house.toml").read_text()
        part = lambda solid: f'\n[[part]]\nname = "feature_x"\nsolid = [{solid}]\n'
        nested = "[[0, 0], [1, 0], [1, 1]]"
        for _ in range(45):
            nested = f"{{of = {nested}}}"
        doubled = "".join(f'o{i} = {{of = "o{i + 1}", also = ["o{i + 1}"]}}\n' for i in range(15)) + "o15 = [[0, 0], [1, 0], [1, 1]]\n"
        slab = '\n[[outdoor]]\nslug = "terrace"\nname = "Terrace"\nlevel = "main"\nz = 0\nconf = "assumed"\noutline = [[0, -9], [9, -9], [9, -1], [0, -1]]\n'
        for what, more in {
            "copies": part("{box = [0, 1, 0, 1, 0, 1], repeat = {step = [2, 0, 0], count = 1000000000}}"),
            "copies;": slab + '[[deck]]\nof = "terrace"\nconf = "assumed"\njoists = {at = {from = 0, apart = 0.000001}, under = -1}\n',
            "distance": slab + '[[deck]]\nof = "terrace"\nconf = "assumed"\njoists = {at = {from = 0, apart = 0}, under = -1}\n',
            "triangles": part(f"{{prism = [{', '.join(f'[{i}, {i * i / 1000}]' for i in range(1, 1500))}], z = [0, 1], repeat = {{step = [0, 0, 2], count = 1900}}}}"),
            "feet": part("{box = [0, 1e9, 0, 1, 0, 1]}"), "feet;": part("{box = [0, nan, 0, 1, 0, 1]}"), "letters in one number": part(f'{{box = [0, "{"1+" * 400}1", 0, 1, 0, 1]}}'), "divides by nothing": part('{box = [0, "1/0", 0, 1, 0, 1]}'),
            "outlines inside each other": part(f"{{prism = {nested}, z = [0, 1]}}"), "outlines in one outline": f"\n[outlines]\n{doubled}" + part('{prism = "o0", z = [0, 1]}'),
            "heights in one sheet": part(f"{{sheet = {{x = {list(range(200))}, y = {list(range(200))}, z = [[0]], thick = 1}}}}"),
            "points in one outline": part(f"{{hull = {[[i, 0, 0] for i in range(6000)]}}}"),
            "rows": part("{box = [0, 1, 0, 1, 0, 1]}") * 5001, "bytes": "#" * (5 << 20)}.items():
            with self.subTest(what):
                shutil.rmtree(house, ignore_errors=True)
                house.mkdir()
                (house / "house.toml").write_text(plain + more)
                r = run("build.py", house)
                self.assertEqual(r.returncode, 1)
                self.assertIn(what.strip(";"), r.stderr)
                self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
