"""Builds small invented things into the example house and measures them: python -I test_shapes.py"""
import functools
import pathlib
import re
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build

EXAMPLE = (HERE.parents[1] / "example" / "house.toml").read_text()
# without its ground, fence and deck, which are more than half of the work, and which nothing here looks at
EXAMPLE = re.sub(r"(?ms)^\[\[(ground|fence|deck)\]\].*?(?=^\[)", "", EXAMPLE)


@functools.cache
def house(more="", *changes):
    """the example with more at its end, built; changes are (old, new) in its text. One that was asked for before is not built again: nothing here changes it"""
    text = EXAMPLE
    for old, new in changes:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    with tempfile.TemporaryDirectory() as t:
        (pathlib.Path(t) / "house.toml").write_text(text + "\n" + more)
        (pathlib.Path(t) / "more.json").write_text('{"levels": [{"level": "shed"}], "words": {"plan": "from the plan"}}')
        (pathlib.Path(t) / "bad.json").write_text('{"units": "metres"}')
        h = build.House(t)
        h.build()
        h.said = h.document()
    return h


class Shapes(unittest.TestCase):
    def box(self, h, name, *want):
        """the part reaches from want[:3] to want[3:]"""
        for got, w in zip(h.made(name).bounding_box(), want, strict=True):
            self.assertAlmostEqual(got, w, places=3)

    def test_open_wall(self):
        """laths in a hole of a wall: repeated, cut to the hole, and round a stud"""
        h = house('''
[outlines.hole]
of = [[8, 1], [10, 1], [10, 3], [8, 3]]
[[cut]]
from = ["walls_main_interior"]
solid = [{across = "x", outline = "hole", span = ["LE - .1", "LE + .2"]}]
[[part]]
name = "feature_stud"
solid = [{box = ["LE", "LE + .2", 8, 8.2, 0, 8]}]
[[part]]
name = "feature_laths"
solid = [{box = ["LE + .1", "LE + .2", 7, 11, 1, 1.1], repeat = {step = [0, 0, 0.15], count = 20}, only = [{across = "x", outline = "hole", span = [0, 20]}]}]
less = [{part = "feature_stud"}]
''')
        self.box(h, "feature_laths", 13.1, 8.2, 1, 13.2, 10, 3)
        self.assertAlmostEqual(h.made("feature_laths").volume(), 13.5 * .1 * .1 * 1.8, places=4)
        self.assertAlmostEqual(house().made("walls_main_interior").volume() - h.made("walls_main_interior").volume(), .2 * 2 * 2, places=4)
        with self.assertRaisesRegex(SystemExit, "feature_nowhere"):
            house('[[part]]\nname = "feature_x"\nsolid = [{part = "feature_nowhere"}]')

    def test_slanted_head(self):
        """a window under a slope, and its dark frame: the wall, the frame and the glass go along with the head"""
        plain = ('line = [[22.0, "mid(0, S)"], [26.5, "mid(0, S)"]]\nz = [2.8, 6.8]', 'line = [[22.0, "mid(0, S)"], [26.5, "mid(0, S)"]]\nframe = "dark"\nz = [2.8, [5.8, 6.8]]')
        was, h = house(), house("", plain)
        self.assertEqual(h.nodes["frame_main-dining-window"]["material"], "dark")
        wall = lambda x: (h.made("walls_main_exterior") - was.made("walls_main_exterior")) ^ build.S.block(x, x + .01, -1, 1, 0, 9)
        self.assertAlmostEqual(wall(24.25).bounding_box()[2], 6.3, places=2)
        glass = lambda x: (h.made("glass_main-dining-window") ^ build.S.block(x, x + .01, -1, 1, 0, 9)).bounding_box()[5]
        self.assertAlmostEqual(glass(26) - glass(23), 3 / 4.5, places=3)
        said = next(o for o in h.said["openings"] if o["slug"] == "main-dining-window")
        self.assertEqual((said["head_ft"], said["heads_ft"]), (5.8, [5.8, 6.8]))
        self.assertNotIn("heads_ft", h.said["openings"][0])
        with self.assertRaisesRegex(SystemExit, "main-front-door: a slanted head"):
            house("", ('z = [0, 6.7]\nrooms = ["ext-porch", "main-hall"]', 'z = [0, [6, 6.7]]\nrooms = ["ext-porch", "main-hall"]'))

    def test_ramp_and_holes(self):
        """a ramp up to a threshold, askew on the plan, and a board with a hole"""
        ramp = '[[part]]\nname = "feature_ramp"\nsolid = [{prism = [[50, 0], [54, 3], [52.2, 5.4], [48.2, 2.4]], z = [-0.2, {line = [[50, 0], [54, 3]], z = [%s, 0.5]}]}]\n'
        h = house(ramp % "0" + '[[part]]\nname = "feature_board"\nsolid = [{across = "y", outline = [[60, 0], [64, 0], [64, 2], [60, 2]], holes = [[[61, 0.5], [62, 0.5], [62, 1.5], [61, 1.5]]], span = [0, 0.1]}]')
        self.box(h, "feature_ramp", 48.2, 0, -.2, 54, 5.4, .5)
        self.assertAlmostEqual(h.made("feature_ramp").volume(), 5 * 3 * .45, places=3)
        self.assertAlmostEqual(h.made("feature_board").volume(), 7 * .1, places=4)
        with self.assertRaisesRegex(SystemExit, "feature_ramp: solid: its top comes down to its underside at 50.00,0.00"):
            house(ramp % "-0.2")

    def test_mistakes(self):
        """a slip in the description is told with its line, its table, its name and the field"""
        part, box, line = '[[part]]\nname = "feature_x"\nsolid = ', "{box = [0, 1, 0, 1, 0, 1]", EXAMPLE.count("\n") + 2
        for more, want in {
            part + f"[{box}}}, {box}, repeat = {{step = [2, 0, 0], count = 2.5}}}}]": f"house.toml line {line}, [[part]] feature_x: solid 2: count of repeat is a whole number from 1, not 2.5",
            part + f"[{box}, repeat = {{count = 2}}}}]": "feature_x: solid: cannot make the solid {'box': [0, 1, 0, 1, 0, 1], 'repeat': {'count': 2}}: 'step' is missing",
            part + f"{box}}}": "feature_x: solid is a list of solids",
            part + f"[{box}}}]\nless = [{box}, only = [{{box = [0, 1]}}]}}]": "feature_x: less: only: cannot make the solid {'box': [0, 1]}: TypeError",
            f'[[cut]]\nfrom = "walls_main_interior"\nsolid = [{box}}}]': f"house.toml line {line}, [[cut]]: from is a list of names, such as ['walls_main_interior'], not 'walls_main_interior'",
            f'[[cut]]\nfrom = ["walls_nowhere"]\nsolid = [{box}}}]': f"line {line}, [[cut]]: there is no solid called walls_nowhere",
            '[[opening]]\nslug = "w"\nkind = "window"\nlevel = "main"\nline = [[0, 5]]\nz = [3, 6]\nrooms = []\nconf = "plan"': f"line {line}, [[opening]] w: not enough values to unpack",
            '[[opening]]\nslug = "w"\nkind = "window"\nlevel = "main"\nline = [[0, 5], [0, 9]]\nz = [3, 6]\nrooms = []\npanes = 1.5\nconf = "plan"': "[[opening]] w: panes is a whole number from 1, not 1.5",
            '[[hole]]\nlevel = "main"\noutline = {of = "level main", minus = "room main-hall"}': "minus of an outline is a list of outlines, not 'room main-hall'",
            '[wing]\nname = "shed"': "each wing begins with [[wing]], in two brackets",
        }.items():
            with self.subTest(want), self.assertRaises(SystemExit) as told:
                house(more)
            self.assertIn(want, str(told.exception))

    FIRE = dict(face='face = [["W + 1.1", 18.5], ["W + 1.1", 13.5]]', deep="deep = 1.1\ntop = 4.4")

    def test_fireplace(self):
        """the same one, its face walked the other way; a thin facing before a wall; and one that looks the wrong way"""
        one, name = house(), "feature_living-fireplace"
        self.assertFalse(one.odd)
        turned = house("", (self.FIRE["face"], 'face = [["W + 1.1", 13.5], ["W + 1.1", 18.5]]\nside = "left"'))  # its firebox is the same from both ends
        for part in (name, f"{name}-firebox", f"{name}-top", "walls_main_exterior"):
            self.assertLess((one.made(part) - turned.made(part)).volume() + (turned.made(part) - one.made(part)).volume(), 1e-3, part)
        thin = house("", (self.FIRE["deep"], 'deep = 0.05\ntop = 4.4\nover = 0.1\nfirebox_node = {name = "feature_fire", parent = "level_main"}'))
        self.box(thin, f"{name}-top", 1.55, 13.5, 4.05, 1.7, 18.5, 4.4)
        self.assertAlmostEqual(thin.made("feature_fire").bounding_box()[3], 1.6, places=3)  # its floor reaches the face
        self.assertEqual(thin.nodes["feature_fire"]["parent"], "level_main")
        self.assertIn("comes out into a room", " ".join(house("", (self.FIRE["face"], self.FIRE["face"] + '\nside = "left"')).odd))

    def test_boards_point_by_point(self):
        """on a stair that is one solid: a board that climbs two risers, goes on level, and ends lower"""
        h = house('''
[[stair]]
slug = "stairs-shed"
parent = "site"
level = "main"
to = 2
risers = 4
conf = "assumed"
flight = [{edges = [{first = [[50, 0], [50, -3]], step = [-1, 0], count = 4}]}]
boards = {high = 0.3, deep = 0.6, thick = 0.1, node = {name = "feature_shed-board"}, lines = [{line = [[50, 0], [40, 0]], side = "left", at = [[0, 1], [2, 3], [3, 3], [4, 3, 0.1]]}]}
''')
        self.box(h, "feature_shed-board", 46, -.1, 0, 50, .03, 1.8)
        self.assertEqual(h.nodes["feature_shed-board"]["parent"], "stairs_shed")
        # .9 high, but .8 at its start, where the floor is, and .7 at its end
        self.assertAlmostEqual(h.made("feature_shed-board").volume(), .13 * (2 * .85 + .9 + .8), places=3)

    def test_open_stair(self):
        """a wide lowest step with a cut corner, an open side, rounded treads with a molding, and boards with a bead"""
        h = house('''
[[stair]]
slug = "stairs-loft"
parent = "site"
level = "main"
to = 2.4
risers = 4
tread = {thick = 0.1, nose = 0.1, round = 0.02, molding = {high = 0.05, back = 0.06}}
under = 0.8
conf = "assumed"
boards = {high = 0.3, thick = 0.1, bead = [0.05, 0.02], lines = [[[50, 3], [53, 3]]]}
[[stair.flight]]
outline = [[50, -0.5], [50.8, -0.5], [51.3, -0.3], [51.3, 0.1], [51.12, 0.1], [51.12, 3], [50, 3]]
free = [[50, 3], [50, -0.5], [50.8, -0.5], [51.3, -0.3], [51.3, 0.1]]
edges = [[[50, 0], [50, 3]]]
[[stair.flight]]
outline = [[51, 0], [53, 0], [53, 3], [51, 3]]
free = [[51, 0], [53, 0]]
over = 0.05
edges = [{first = [[51, 0], [51, 3]], step = [1, 0], count = 2}]
''')
        node = "stairs_loft"
        self.box(h, f"{node}-treads", 50, -.5, .45, 53, 3, 1.8)
        self.box(h, f"{node}-risers", 50.1, -.4, 0, 53, 3, 1.7)  # they close the open side, too
        low = h.made(f"{node}-treads") ^ build.S.block(51.2, 60, -1, 5, 0, 1)
        self.box(h, f"{node}-boards", 50, 2.88, 0, 53, 3.03, 2.4)
        self.assertAlmostEqual(low.bounding_box()[3], 51.3, places=3)  # the lowest step goes on beside the second
        self.assertAlmostEqual((h.made(f"{node}-risers") ^ build.S.block(51.4, 60, -1, 5, .65, 1)).bounding_box()[1], .05, places=3)

    def test_ceiling_sheet(self):
        """a twisted ceiling: its heights are those of the side one sees"""
        h = house('''
[[part]]
name = "ceil_slope"
parent = "site"
material = "ceiling"
solid = [{sheet = {x = [50, 52], y = [0, 2], z = [[7, 7], [6, 5]], thick = -0.1}}]
''')
        self.box(h, "ceil_slope", 50, 0, 5, 52, 2, 7.1)
        self.assertAlmostEqual(h.made("ceil_slope").volume(), .4, places=3)

    def test_leaf_on_the_side_it_opens_to(self):
        """a closed leaf is flush with the wall of the room it opens to, whichever way its line runs"""
        line, way = 'line = [["mid(HE, DW)", 2.0], ["mid(HE, DW)", 4.7]]', 'line = [["mid(HE, DW)", 4.7], ["mid(HE, DW)", 2.0]]'
        ends = lambda h, d: [h.made(f"leaf_{d}").bounding_box()[k] for k in (0, 3)]
        h = house()
        west, east = sorted((h.number("HE"), h.number("DW")))
        hall, dining = ("main-hall", "main-dining-room") if h.region("room main-hall").centroid.x < west else ("main-dining-room", "main-hall")
        self.assertAlmostEqual(sum(ends(h, "main-dining-door")) / 2, (west + east) / 2, places=4)      # not told: in the middle
        for run in (line, way):
            for room, k, face in ((hall, 0, west + .02), (dining, 1, east - .02)):
                got = ends(house("", (line, run + f'\nopens = "{room}"')), "main-dining-door")
                self.assertAlmostEqual(got[k], face, places=4)
                self.assertAlmostEqual(got[1] - got[0], .14, places=4)
        told = house("", ("leaf_out = -0.1 ", 'opens = "main-hall"\nleaf_out = -0.1 '))
        self.assertEqual(ends(told, "main-bath-door"), ends(h, "main-bath-door"))                     # leaf_out goes before it
        with self.assertRaises(build.Mistake):
            house("", (line, line + '\nopens = "main-bath"'))

    def test_paving_edge(self):
        """bricks on three sides of a terrace: they share the corners and take their place from the paving"""
        h = house('''
[[outdoor]]
slug = "ext-terrace"
name = "Terrace"
level = "main"
outline = [[60, 0], [64, 0], [64, 3], [60, 3]]
z = 0
thick = 0.5
conf = "assumed"
edge = {wide = 0.5, material = "brick", node = "feature_terrace-edge", except = [[[60, 3], [60, 0]]]}
''')
        bricks = [h.made(f"feature_terrace-edge-{k}") for k in (1, 2, 3)]
        self.assertNotIn("feature_terrace-edge-4", h.nodes)
        self.box(h, "feature_terrace-edge-2", 63.5, 0, -.5, 64, 3, 0)
        self.assertAlmostEqual(sum(b.volume() for b in bricks), .5 * (4 * 3 - 3 * 2 - .5 * 2.5), places=4)  # the corners are cut in half
        self.assertAlmostEqual(h.made("floor_ext-terrace").volume(), .5 * (3 * 2 + .5 * 2.5), places=4)

    def test_ground_in_pieces(self):
        """ground cut to an outline, with a bed in it"""
        ground = '''
[[ground]]
name = "terrain_far"
bottom = -2
conf = "assumed"
at = [[60, 0, 0], [70, 0, 0], [60, 10, 1], [70, 10, 1]]
outline = [[60, 0], [66, 0], [66, 10], [60, 10]]
pieces = [{name = "feature_bed", outline = [[65, 0], [69, 0], [69, 2], [65, 2]], material = "dark", conf = "photo"}]
'''
        h = house(ground)
        self.box(h, "feature_bed", 65, 0, -2, 66, 2, .2)
        self.box(h, "terrain_far", 60, 0, -2, 66, 10, 1)
        self.assertAlmostEqual(h.made("terrain_far").volume(), 6 * 10 * 2.5 - 2 * 2.1, places=3)
        with self.assertRaisesRegex(SystemExit, "nothing is left for feature_bed"):
            house(ground.replace("[[65, 0], [69, 0], [69, 2], [65, 2]]", "[[67, 0], [69, 0], [69, 2], [67, 2]]"))

    def test_more(self):
        """what else house.json shall hold"""
        named = lambda name: house("", ("[house]\n", f'[house]\nmore = "{name}"\n'))
        said = named("more.json").said
        self.assertEqual([v["level"] for v in said["levels"]], ["main", "upper", "shed"])
        self.assertEqual(said["words"], {"plan": "from the plan"})
        for name, why in {"bad.json": "units", "../more.json": "in the folder", "house.toml": "in the folder", "none.json": "in the folder"}.items():
            with self.assertRaisesRegex(SystemExit, why):
                named(name)


if __name__ == "__main__":
    unittest.main()
