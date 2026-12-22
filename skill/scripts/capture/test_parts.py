"""Single functions of the scripts beside this file, each on a few numbers. python -B test_parts.py"""
import concurrent.futures
import contextlib
import faulthandler
import os
import pathlib
import sys
import tempfile
import time
import types
import unittest
import zipfile
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import needs
needs.packages()

import numpy as np

import fusion
import roomcapture as rc
import walls


class Case(unittest.TestCase):
    def run(self, result=None):
        faulthandler.dump_traceback_later(20, exit=True)                   # says where it hangs, and ends it
        try:
            return super().run(result)
        finally:
            faulthandler.cancel_dump_traceback_later()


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


class Limited(Case):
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

    def test_ends_at_the_limit_with_what_it_started(self):
        code, said = self.run_(self.LEFT + "print(os.getpid(), flush=True); time.sleep(60)", 60)
        self.assertIsNone(code)
        with self.assertRaises((ProcessLookupError, PermissionError)):      # nobody of its group is there any more
            os.killpg(int(said), 0)

    def test_does_not_wait_for_what_is_left_of_it(self):                       # takes the second between two looks at it
        self.assertEqual(self.run_(self.LEFT + "print('done', flush=True); os._exit(4)", 600), (4, "done\n"))

    def test_ends_when_it_is_told_to(self):
        self.assertEqual(self.run_("import time; time.sleep(60)", 30, types.SimpleNamespace(is_set=lambda: True)), (None, ""))


class Order(Case):
    def test_what_runs_at_the_same_time(self):
        for free, minutes, want in ((3.5e9, 8, [3]), (3.1e9, 8, [2, 1]), (2e9, 8, [1, 1, 1]), (2.5e9, 1, [3]), (0, 0, [1, 1, 1])):
            stages, _ = rc.order(free, minutes)
            self.assertEqual([len(s) for s in stages], want, (free, minutes))
            self.assertEqual(sum(stages, []), ["views", "walls", "depth"])


class Pieces(Case):
    """What ffmpeg writes. The program in its place is a real process here, as its code and its silence are what it is about."""

    def of(self, code, n):
        return [bytes(p) for p in fusion.pieces([sys.executable, "-I", "-S", "-c", "import sys, time; " + code], 3, n)]

    def test_as_many_as_were_asked_for(self):
        self.assertEqual(self.of("print(end='abcdefghi')", 2), [b"abc", b"def"])

    def test_a_program_that_fails(self):
        with self.assertRaisesRegex(ValueError, "gave 1 of 3 and ended with 7. no such stream"):
            self.of("print(end='abcd'); print('one\\nno such stream', file=sys.stderr); sys.exit(7)", 3)

    def test_a_program_that_says_nothing(self):
        asked, was = [], fusion.select
        fusion.select = types.SimpleNamespace(select=lambda *a: asked.append(a[3]) or ([], [], []))         # what the system says after so many seconds
        self.addCleanup(setattr, fusion, "select", was)
        with self.assertRaisesRegex(ValueError, "gave nothing for 60 s"):
            self.of("time.sleep(60)", 1)
        self.assertEqual(asked, [60])

    def test_a_program_that_is_not_there(self):
        with self.assertRaisesRegex(ValueError, "no-such-program: No such file"):
            list(fusion.pieces(["no-such-program"], 3, 1))


class Locks(Case):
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


class Opened(Case):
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


class Maps(Case):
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


class LookedThrough(Case):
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

    def test_behind_a_face_nothing_is_seen(self):
        self.assertFalse(walls.looked_slowly(self.maps, self.frame, self.found)[1].any())

    @unittest.skipUnless(fusion.house_capture, "the compiled module is not there")
    def test_the_compiled_module_says_the_same(self):
        for a, b in zip(walls.looked(self.maps, self.frame, self.found), walls.looked_slowly(self.maps, self.frame, self.found)):
            np.testing.assert_array_equal(np.array(a), b)


if __name__ == "__main__":
    unittest.main()
