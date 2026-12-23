"""Single functions of the scripts beside this file, each on a few numbers."""
import concurrent.futures
import contextlib
import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
import zipfile
import zlib

import numpy as np

import depthview
import fusion
import needs
import roomcapture as rc
import synth
import walls


class Clock:
    """In the place of a module's `time`: it moves when it is told to, or where somebody sleeps."""

    def __init__(self, module):
        self.now, self.module, self.was = 1000., module, module.time
        module.time = self

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def back(self):
        self.module.time = self.was


class Limited(unittest.TestCase):
    """A command that is run with a limit. These need real processes, as how they end is what it is about: small ones, that would go on for a minute."""

    def run_(self, code, limit, stop=None):
        said, began, clock = [], time.monotonic(), Clock(rc)
        self.addCleanup(clock.back)

        def told(line):                                                    # each line comes a minute after the one before it
            said.append(line)
            clock.now += 60
        code = rc.limited([sys.executable, "-I", "-S", "-c", code], limit, told, stop)
        self.assertLess(time.monotonic() - began, 8)
        return code, "".join(said)

    LEFT = "import os, time\nif os.fork() == 0: time.sleep(60)\n"           # a child of the child, which holds the pipe

    def test_says_all_and_gives_its_code(self):
        self.assertEqual(self.run_("print('one'); print('.. two', end=''); raise SystemExit(3)", 600), (3, "one\n.. two\n"))

    def test_says_what_went_wrong_too(self):
        self.assertEqual(self.run_("import sys; print('no floor', file=sys.stderr); sys.exit('ended')", 600), (1, "no floor\nended\n"))

    def test_ends_at_the_limit_with_what_it_started(self):
        code, said = self.run_(self.LEFT + "print(os.getpid(), flush=True); time.sleep(60)", 60)
        self.assertIsNone(code)
        with self.assertRaises((ProcessLookupError, PermissionError)):      # nobody of its group is there any more
            os.killpg(int(said), 0)

    def test_does_not_wait_for_what_is_left_of_it(self):                       # takes the second between two looks at it
        self.assertEqual(self.run_(self.LEFT + "print('done', flush=True); os._exit(4)", 600), (4, "done\n"))

    def test_knows_that_it_is_a_part_and_that_its_pipe_is_held(self):
        code = f"import os, select; print(os.environ[{rc.PART!r}], select.select([0], [], [], 0)[0])"
        self.assertEqual(self.run_(code, 600), (0, "1 []\n"))              # nothing to read, and not closed

    def test_ends_when_it_is_told_to(self):
        self.assertEqual(self.run_("import time; time.sleep(60)", 30, types.SimpleNamespace(is_set=lambda: True)), (None, ""))

    def test_is_told_to_end_before_it_is_killed(self):
        """The first clears up when it is told to end. The second does not listen."""
        self.addCleanup(setattr, rc, "GRACE", rc.GRACE)
        with tempfile.TemporaryDirectory() as folder:
            file = pathlib.Path(folder) / "half"
            code = f"import os, signal, sys, time\nfile = {str(file)!r}\nopen(file, 'w').close()\nsignal.signal(signal.SIGTERM, lambda *_: %s)\nprint(flush=True); time.sleep(60)"
            self.assertIsNone(self.run_(code % "(os.remove(file), sys.exit())", 60)[0])
            self.assertFalse(file.exists())
            rc.GRACE = .1
            self.assertIsNone(self.run_(code % "None", 60)[0])
            self.assertTrue(file.exists())


class Ends(unittest.TestCase):
    def test_a_signal_to_end_is_an_exception(self):
        """so that everything on the way out clears up. One that is ignored, as under nohup, stays so."""
        for s in (signal.SIGTERM, signal.SIGHUP):
            self.addCleanup(signal.signal, s, signal.signal(s, signal.SIG_DFL))
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        rc.ends_well()
        self.assertEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        with self.assertRaises(SystemExit) as e:
            signal.raise_signal(signal.SIGTERM)
        self.assertEqual(e.exception.code, 143)

    def test_a_part_ends_with_the_one_that_started_it(self):
        """It takes a process, as it ends its whole group: a small one that would go on for a minute."""
        code = f"import sys, time; sys.path.insert(0, {str(pathlib.Path(rc.__file__).parent)!r}); import roomcapture; roomcapture.ends_well(); print(flush=True); time.sleep(60)"
        p = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True, env={**os.environ, rc.PART: "1"})
        self.addCleanup(p.kill)
        with p:
            self.assertEqual(p.stdout.readline(), b"\n")
            self.assertIsNone(p.poll())
            p.stdin.close()                                                 # as the system does when the one that holds it ends, however it ends
            self.assertEqual(p.wait(10), 143)


class Aside(unittest.TestCase):
    def test_gives_back_by_key_in_order(self):
        """It is about a file on the disk."""
        with tempfile.TemporaryDirectory() as folder:
            rows = fusion.Aside(np.dtype([("a", "<i8"), ("b", "<f4", 2)]), folder)
            self.addCleanup(rows.file.close)
            lots = [np.array([(i, (i, .5)) for i in some], rows.row) for some in ([1, 2], [3], [], [4, 5])]
            for key, lot in zip("xyyx", lots):
                rows.put(key, lot)
            self.assertEqual(rows.get("x").tobytes(), lots[0].tobytes() + lots[3].tobytes())
            self.assertEqual(rows.get("y").tobytes(), lots[1].tobytes())
            self.assertEqual(len(rows.get("z")), 0)
            self.assertEqual(os.listdir(folder), [])                        # nothing that stays where the program is killed
            rows.file.truncate(70)
            with self.assertRaisesRegex(OSError, "cut off"):
                rows.get("x")

    def test_a_large_lot_comes_back_in_pieces(self):
        """5 rows by twos, and one of more rows than are read at once"""
        with tempfile.TemporaryDirectory() as folder:
            rows = fusion.Aside(np.dtype([("a", "<i8")]), folder)
            self.addCleanup(rows.file.close)
            for key, n in (("other", 3), ("small", 5), ("large", 300_000)):
                rows.put(key, np.arange(n).astype(rows.row))
            self.assertEqual([r["a"].tolist() for r in rows.some("small", 2)], [[0, 1], [2, 3], [4]])
            self.assertTrue(np.array_equal(rows.get("large")["a"], np.arange(300_000)))
            self.assertGreater(len(list(rows.some("large"))), 1)


class Together(unittest.TestCase):
    def test_by_the_memory_and_the_length(self):
        for free, minutes, want in ((3.3e9, 14, True), (3e9, 14, False), (2.2e9, 5, True), (2e9, 5, False), (1.6e9, .5, True), (0, 0, False)):
            self.assertEqual(rc.together(free, minutes), want, (free, minutes))


class Film(unittest.TestCase):
    def test_a_video_that_cannot_be_read(self):
        """is told, and those after it are read"""
        def times(path):
            if path == "video/000.mov":
                raise fusion.Broken("ffprobe found none")
            return np.array([5, 100, 200])
        was, fusion.video = fusion.video, types.SimpleNamespace(times=times, pictures=lambda path, at, wanted, w, h, problems, rated: [(i, (path, w, h)) for i in wanted])
        self.addCleanup(setattr, fusion, "video", was)
        stream = object.__new__(fusion.Stream)
        stream.s, stream._times = types.SimpleNamespace(names=["video/000.mov", "video/001.mov"], problems=[], url=str), {}
        rows = [dict(video=n, size=[640, 480], pts=pts) for n, pts in ((0, 5), (1, 101), (1, 150), (1, 199), (2, 5))]      # 101 and 199 are 100 and 200, rounded apart by a microsecond
        self.assertEqual(list(stream.pictures(rows, 320)), [(rows[1], ("video/001.mov", 320, 240)), (rows[3], ("video/001.mov", 320, 240))])
        self.assertEqual(stream.s.problems, ["no more pictures from video/000.mov: ffprobe found none", "missing video/002.mov"])
        self.assertEqual(list(stream.pictures(rows[2:3], 320)), [])         # what is not in the file is not another one a twentieth of a millisecond later
        rows[1]["size"] = [640, 482]                                        # half of it is 241 high, and a video has no odd side
        self.assertEqual([size for _, size in stream.pictures(rows[1:2], 320)], [("video/001.mov", 320, 240)])


class Locks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()                              # a lock is one of a file
        self.addCleanup(folder.cleanup)
        self.files = [open(pathlib.Path(folder.name) / str(i % 2), "w") for i in range(4)]      # 0 and 2 are one file opened twice, 1 and 3 another
        for f in self.files:
            self.addCleanup(f.close)
        self.said = []

    def test_takes_whichever_is_free(self):
        for f in self.files[:2]:
            fusion.taken([f], self.said.append, "nobody")
        self.files[1].close()                                               # as when the process that has it ends
        fusion.taken(self.files[2:], self.said.append, "the first")
        self.assertEqual(self.said, [])

    def test_waits_no_longer_than_its_limit(self):
        fusion.taken(self.files[:1], self.said.append, "nobody")
        clock = Clock(fusion)
        self.addCleanup(clock.back)
        with self.assertRaisesRegex(SystemExit, "waited 30 minutes for the first, and it is not done"):
            fusion.taken(self.files[2:3], self.said.append, "the first")
        self.assertAlmostEqual(clock.now, 1000 + 30 * 60, delta=1)
        self.assertEqual(self.said, [".. waiting for the first"])


def block(mm, sure=2):
    """a block of depth.bin"""
    h, w = mm.shape
    d = np.diff(np.diff(mm.astype("<u2"), axis=0, prepend=np.zeros((1, w), "<u2")), axis=1, prepend=np.zeros((h, 1), "<u2")).astype("<i2").astype(int)
    z = ((d << 1) ^ (d >> 15)).astype("<u2")
    raw = zlib.compress(np.full((h, w), sure, "u1").tobytes() + (z & 255).astype("u1").tobytes() + (z >> 8).astype("u1").tobytes())
    return b"RCD1" + np.array([w, h], "<u2").tobytes() + np.array([len(raw)], "<u4").tobytes() + raw


@contextlib.contextmanager
def by_numpy():
    was, fusion.house_capture = fusion.house_capture, None
    try:
        yield
    finally:
        fusion.house_capture = was


class Opened(unittest.TestCase):
    def test_each_thread_has_its_own(self):
        """It takes a zip on the disk and a second thread to see that."""
        with tempfile.TemporaryDirectory() as folder, concurrent.futures.ThreadPoolExecutor(1) as other:
            path = pathlib.Path(folder) / "a.zip"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("a", "one")
            mine = rc.opened(path)
            here, there = mine(), other.submit(mine).result(5)
            self.assertIs(mine(), here)
            self.assertIsNot(there.fp, here.fp)
            self.assertEqual((here.read("a"), there.read("a")), (b"one", b"one"))
            here.close(), there.close()


class Memory(unittest.TestCase):
    PHONE, LARGE = 256 * 192, 640 * 480

    def test_cells_by_the_memory_that_is_free(self):
        cells = lambda free, maps, pixels, colours=False, streamed=True: fusion.most_cells(free, maps, pixels, colours, streamed) / 1e6
        self.assertGreater(cells(2.2e9, 2400, self.PHONE), 8)                       # the largest walk measured: 8 million cells, 1.7 GB in all
        self.assertLess(cells(2.2e9, 2400, self.PHONE, True), cells(2.2e9, 2400, self.PHONE) - 1.9)
        self.assertLess(cells(4e9, 190, self.LARGE), 39)                            # took 6.2 GB
        self.assertEqual(cells(2e9, 48, self.LARGE), 0)                             # took 2.8 GB
        self.assertEqual(cells(100e9, 48, self.LARGE), 60)
        self.assertEqual(cells(4e9, 1000, self.PHONE, True, False), cells(4e9, 2000, self.PHONE, True, False))       # photos: 2 GB of them are kept at most

    def test_more_cells_than_there_is_memory_for(self):
        """is no fault of the capture, unless a house has fewer"""
        def add(*a):
            raise ValueError(said)
        was, fusion.house_capture = fusion.house_capture, types.SimpleNamespace(Fusion=lambda *a, **k: types.SimpleNamespace(add=add))
        self.addCleanup(setattr, fusion, "house_capture", was)
        one = [fusion.Map(0., rc.Camera(np.eye(3), np.eye(4), 3, 2), np.zeros((2, 3), "<u2"), lambda: None)]
        said = "the capture has more surface than a house"
        self.assertIsNone(fusion.compiled(one, .01, True, 1000))
        with self.assertRaisesRegex(fusion.Broken, "more surface"):
            fusion.compiled(one, .01, True)
        said = "a pose that no phone has"
        with self.assertRaisesRegex(fusion.Broken, "a pose"):
            fusion.compiled(one, .01, True, 1000)

    def test_a_square_is_halved_until_it_fits(self):
        """100 rows in each cell of a square of 8 by 8, and a margin that has none"""
        many = lambda part: 100 * (part[1] - part[0]) * (part[3] - part[2])
        ways = lambda rows: list(fusion.halved((8, 16, 0, 8), many, lambda: rows * fusion.ROW, 2))
        self.assertEqual(ways(6400), [(8, 16, 0, 8)])
        self.assertEqual(ways(6399), [(8, 12, 0, 8), (12, 16, 0, 8)])
        self.assertEqual(ways(1600), [(8, 12, 0, 4), (8, 12, 4, 8), (12, 16, 0, 4), (12, 16, 4, 8)])
        self.assertEqual(len(ways(400)), 16)                                # 2 by 2: a smaller one would be more margin than place
        with self.assertRaisesRegex(fusion.Broken, "GB are free$"):
            ways(399)

    def test_what_is_done_already_takes_memory_too(self):
        """so that the first half is worked on whole, and the second in halves"""
        left = [3200, 1600]
        parts = fusion.halved((0, 8, 0, 8), lambda part: 100 * (part[1] - part[0]) * (part[3] - part[2]), lambda: left[0] * fusion.ROW, 2)
        self.assertEqual(next(parts), (0, 4, 0, 8))
        left.pop(0)
        self.assertEqual(list(parts), [(4, 8, 0, 4), (4, 8, 4, 8)])

    def test_maps_let_go_of_their_depth_where_it_would_take_too_much(self):
        """a quarter of what is free. They read it again, and then they are the same"""
        self.addCleanup(setattr, needs, "memory", needs.memory)
        cam, read = rc.Camera(np.eye(3), np.eye(4), 5, 4), []
        depth = lambda i: read.append(i) or np.full((4, 5), i, "<u2")            # 40 bytes
        maps = lambda: (fusion.Map(i, cam, np.full((4, 5), i, "<u2"), None, again=lambda i=i: depth(i)) for i in range(3))
        needs.memory = lambda: 480
        self.assertEqual([m.held is None for m in fusion.all_of(maps())], [False] * 3)
        needs.memory = lambda: 400
        out = fusion.all_of(maps())
        self.assertEqual(([m.held is None for m in out], read), ([True] * 3, []))
        self.assertEqual([m.mm[0, 0] for m in out], [0, 1, 2])
        out[1].hold()
        self.assertEqual((out[1].mm[0, 0], read), (1, [0, 1, 2, 1]))

    def test_little_memory_gives_the_same_cloud_in_more_parts(self):
        """an uneven floor of 3 by 2 m from 2 m above, whose depth is read again each time. Each point is drawn to those around it, also over the side of a part"""
        for module, name in ((needs, "memory"), (fusion, "square")):
            self.addCleanup(setattr, module, name, getattr(module, name))
        parts, square = [], fusion.square
        fusion.square = lambda written, part, *a: parts.append(part) or square(written, part, *a)
        cam = lambda i: rc.Camera(np.array([[100., 0, 79.5], [0, 100, 59.5], [0, 0, 1]]), np.array([[1., 0, 0, .1 * i], [0, 0, 1, 2], [0, -1, 0, 0], [0, 0, 0, 1]]), 160, 120)
        depth = lambda i: np.random.default_rng(i).integers(1990, 2010, (120, 160), "<u2")

        def cloud(free):
            parts.clear()
            needs.memory = lambda: free
            return fusion.put_together(fusion.all_of(fusion.Map(i / 10, cam(i), depth(i), lambda: None, again=lambda i=i: depth(i)) for i in range(5)), .02, True)
        much, n = cloud(1e12), len(parts)
        self.assertGreater(len(much["p"]), 5000)
        little = cloud(8e6)
        self.assertGreater(len(parts), n)
        for k in much:
            np.testing.assert_allclose(little[k], much[k], atol=1e-12)
        with self.assertRaisesRegex(fusion.Broken, "^this capture needs .* GB of memory, and .* GB are free$"):
            cloud(4.5e6)                                                     # each part would fit, and not beside the points that are done


class Kept(unittest.TestCase):
    """These are about files and who may write to them, so they need a folder."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def test_a_folder_for_its_user_alone(self):
        mine = self.folder / "walk.cache"
        self.addCleanup(os.umask, os.umask(0))
        fusion.private(mine)
        fusion.private(mine)                                                    # as the next command does
        self.assertEqual(mine.stat().st_mode & 0o777, 0o700)
        link = self.folder / "link"
        link.symlink_to(mine)
        with self.assertRaisesRegex(OSError, "a link .* Delete it, or move"):
            fusion.private(link)
        cloud = mine / "cloud-1.npz"
        cloud.write_text("mine")
        mine.chmod(0o755)
        fusion.private(mine)
        self.assertTrue(cloud.exists())                                         # others could only read
        self.addCleanup(setattr, os, "geteuid", os.geteuid)
        os.geteuid = lambda: mine.stat().st_uid + 1
        mine.chmod(0o777)
        with self.assertRaisesRegex(OSError, "somebody else. Delete it, or move"):
            fusion.private(mine)
        self.assertEqual((cloud.exists(), mine.stat().st_mode & 0o777), (True, 0o777))

    def test_a_folder_that_others_could_write_to(self):
        """as earlier versions made it: it is closed to them, and the clouds in it go, with what a link there stands for left alone"""
        mine, other = self.folder / "walk.cache", self.folder / "other"
        other.write_text("other")
        for mode in (0o775, 0o702):
            mine.mkdir(exist_ok=True)
            (mine / "cloud-1.npz").write_text("whose?")
            (mine / "cloud-2.npz").symlink_to(other)
            (mine / "cloud-3.npz").mkdir(exist_ok=True)
            (mine / "notes").write_text("not ours")
            mine.chmod(mode)
            fusion.private(mine)
            self.assertEqual(mine.stat().st_mode & 0o777, 0o700)
            self.assertEqual(sorted(f.name for f in mine.iterdir()), ["cloud-3.npz", "notes"])
            self.assertEqual(other.read_text(), "other")

    def test_a_file_that_was_there_first_is_not_written_to(self):
        """under the name that a cloud has while it is written; the cloud is kept all the same"""
        made = []
        cloud = lambda *_, **__: made.append(1) or {"p": np.zeros((2, 3)), "n": np.zeros((2, 3)), "maps": np.ones(2, int)}
        for name, stand_in in (("fuse", cloud), ("turn", lambda say: contextlib.nullcontext())):
            self.addCleanup(setattr, fusion, name, getattr(fusion, name))
            setattr(fusion, name, stand_in)
        s = types.SimpleNamespace(path=str(self.folder / "walk.zip"), contents=lambda: [], drift=None)
        self.addCleanup(setattr, fusion, "shared", fusion.shared)
        fusion.shared = lambda: str(self.folder / "walk.cache")
        fusion.kept(s, "a", say=len)
        file, other = next((self.folder / "walk.cache").glob("*.npz")), self.folder / "other"
        file.unlink()
        other.write_text("other")
        os.link(other, f"{file}.new")
        fusion.kept(s, "a", say=len)
        self.assertEqual((other.read_text(), file.stat().st_mode & 0o777, len(made)), ("other", 0o600, 2))
        fusion.kept(s, "a", say=len)
        self.assertEqual(len(made), 2)
        self.assertEqual([f.name for f in file.parent.iterdir() if not f.name.endswith(".lock")], [file.name])


class Path(unittest.TestCase):
    def test_without_a_recording(self):
        """the ten poses a second of poses.jsonl say where the camera was; a row without one is left out"""
        rows = [{"t": 1., "world": "a", "T": np.eye(4).tolist(), "tracking": "normal"}, {"t": 2.}, {"t": 3., "world": "a", "T": "?"}]
        s = types.SimpleNamespace(poses=[rc.checked.read(rc.checked.POSE, r, "a row") for r in rows], rows=lambda *_: [], stills={}, drift=None)
        (t, world, cam), (_, none, _) = rc.camera_path(s, [1.2, 3.], None)
        self.assertEqual((t, world, none), (1.2, "a", None))
        np.testing.assert_array_equal(cam.T, np.eye(4))


class Maps(unittest.TestCase):
    """The depth maps of a recording, by the compiled module where there is one, and by numpy"""

    def maps(self):
        good = np.array([[2000, 150, 0], [1990, 2500, 65000]])
        blocks = [block(good), b"cut off", block(good, sure=1)]
        file = types.SimpleNamespace(names=["depth.bin"], problems=[], part=lambda name, at, n: blocks[at], drift=None)
        stream = object.__new__(fusion.Stream)
        stream.s, stream.fix = file, lambda r: np.eye(4)
        rows = [dict(t=float(i), world="w", K=np.eye(3) * 100, T=np.eye(4), size=[3, 2], depth=dict(at=i, bytes=9)) for i in range(3)] + [dict(t=3.0)]
        return [(m.t, m.mm.tolist()) for m in stream.maps(rows)], file.problems

    def test_what_is_sure(self):
        want = [(0.0, [[2000, 0, 0], [1990, 2500, 0]]), (2.0, [[0] * 3] * 2)], ["the depth at t=1.00 is cut off or broken"]
        self.assertEqual(self.maps(), want)
        with by_numpy():
            self.assertEqual(self.maps(), want)


class LookedThrough(unittest.TestCase):
    """A camera 1 m before a wall at x = 0, that sees 3 m far on its left and the wall itself on its right"""

    def setUp(self):
        mm = np.full((48, 64), 1000, "<u2")
        mm[:, :32], mm[:8] = 3000, 0
        turn = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]])                  # looks along -x, y to its right, z up
        self.frame = walls.Frame(.3, .5)
        T = np.eye(4)
        T[:3, :3], T[:3, 3] = self.frame.R.T @ turn, self.frame.back([1., 2.013, 1.513])                 # so that no ray meets the border of a cell, where the last digit decides
        self.maps = [fusion.Map(0., rc.Camera(np.array([[50., 0, 31.5], [0, 50, 23.5], [0, 0, 1]]), T, 64, 48), mm, None)]
        self.found = [dict(axis=0, sign=1, at=0., low=1., grid=np.zeros((40, 60), bool)), dict(axis=0, sign=-1, at=0., low=1., grid=np.zeros((40, 60), bool)),
                      dict(axis=1, sign=1, at=1., low=-1., grid=np.zeros((30, 60), bool))]

    def test_by_numpy(self):
        through, blind, seen = walls.looked_slowly(self.maps, self.frame, self.found)[0]
        self.assertTrue(through[:19].any() and not through[21:].any())      # y = 2 is where it stands
        self.assertTrue(blind[:, 37:].any() and not blind[:, :34].any())    # the upper rows have no depth
        self.assertTrue((seen >= through + blind).all() and seen[21:, :34].any())

    def test_a_map_that_is_left_out_keeps_its_number(self):
        """so that a place is looked at by the same maps as the whole walk: here every second of the four"""
        m, p = self.maps[0], self.frame.back([[0, 2.2, 1.5], [0, 1.8, 1.5]])
        self.assertEqual([a.tolist() for a in fusion.seen_through(p, [m, None, m, m], most=2)], [[2, 0], [0, 2]])

    def test_behind_a_face_nothing_is_seen(self):
        self.assertFalse(walls.looked_slowly(self.maps, self.frame, self.found)[1].any())

    @unittest.skipUnless(fusion.house_capture, "the compiled module is not there")
    def test_the_compiled_module_says_the_same(self):
        for a, b in zip(walls.looked(self.maps, self.frame, self.found), walls.looked_slowly(self.maps, self.frame, self.found)):
            np.testing.assert_array_equal(np.array(a), b)


class Edge(unittest.TestCase):
    def test_a_wall_has_one_length_wherever_the_cells_begin(self):
        """a straight one that runs a little askew, so that its edge has steps, here or there as the cells happen to lie"""
        x, y = np.mgrid[:60, :60]
        for shift in (0, .3, .7):
            out = depthview.facing(area := x + .1 * y < 30 + shift)
            i = np.flatnonzero(np.arange(3600) % 60 // 20 == 1)                          # the middle third of it, 20 cells
            steps = [(np.roll(area, -d, axis) < area).ravel()[i] * out[axis].ravel()[i].clip(0) for axis, d in ((0, 1), (1, 1))]
            self.assertAlmostEqual(sum(a.sum() for a in steps) / 20, np.hypot(1, .1), delta=.03)


class DepthOfAPlace(unittest.TestCase):
    def test_says_what_the_whole_walk_says_there(self):
        """on a walk through the two rooms of synth.py's house: 40 small maps"""
        K, maps = np.array([[40., 0, 32], [0, 40, 24], [0, 0, 1]]), []
        for i, f in enumerate(np.linspace(0, 1, 40)):
            eye = np.array([1 + 5.2 * f, 1.4, 2.4 - 1.4 * abs(2 * f - 1.1)])
            cam = rc.Camera(K, synth.pose(eye, eye + [np.cos(2.4 * i), (-.7, 0, .5)[i % 3], np.sin(2.4 * i)], 0), 64, 48)
            z = synth.render(K, cam.T, 64, 48)[0]
            maps.append((i / depthview.RATE, cam, z, np.where(z < 3.5, 2, 1).astype("u1"), None))
        cloud = fusion.put_together([fusion.Map(t, cam, fusion.sure(z, conf), lambda: None) for t, cam, z, conf, _ in maps], .02, True)
        for module, name, stand_in in ((depthview, "maps_of", lambda *_: (iter(maps), True)), (fusion, "kept", lambda *_, **__: cloud)):
            self.addCleanup(setattr, module, name, getattr(module, name))
            setattr(module, name, stand_in)
        s = types.SimpleNamespace(info={"id": "walk"}, planes=lambda world: [])
        place, own = depthview.place_in(s, "a", near=(5., 8., 5.))
        near, whole = depthview.Cloud(s, "a", lambda _: None, place, own), depthview.Cloud(s, "a", lambda _: None)
        self.assertLess(near.many(), whole.many())
        self.assertLess(len(near.p), len(whole.p))
        whole.place, whole.own = place, own                                         # all of the walk was read, and the report is cut out of it
        said = []
        for c in near, whole:
            depthview.place_of(c)
            for g in c.groups:
                g.number = 1
                depthview.cover(g)
                for p in g.parts:
                    p.letters = []
            said.append(depthview.words_of(c).split("\n", 3)[3])                      # below the lines that count the maps
        self.assertIn("sq ft of free ground", said[0])
        self.assertEqual(*said)
