"""Breaks an invented box and asks where: python -I test_check.py"""
import pathlib
import sys
import unittest

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check
import solids as S


def part(solid):
    points, faces = S.to_mesh(solid)
    tris = points[faces]
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return dict(name="feature_box", tris=tris, normals=np.repeat((n / np.linalg.norm(n, axis=1)[:, None])[:, None], 3, 1))


class Check(unittest.TestCase):
    def setUp(self):
        self.box = part(S.block(10, 12, -4, -1, 0, 8))
        self.top = (self.box["tris"][:, :, 2] == 8).all(1)

    def test_sound(self):
        self.assertEqual(list(check.unsound([self.box])), [])

    def test_open(self):
        """a box without its lid is open around the lid"""
        less = {k: self.box[k][~self.top] for k in ("tris", "normals")}
        self.assertEqual(list(check.unsound([dict(self.box, **less)])), ["feature_box: not closed, 4 open edges at 11.00,-2.50,8.00, 2.00 x 3.00 x 0.00 ft"])

    def test_normals(self):
        """two bad places, the larger first"""
        small = part(S.block(20, 20.5, 0, .5, 0, .004))
        both = dict(name="feature_two", tris=np.concatenate([small["tris"], self.box["tris"]]), normals=np.concatenate([small["normals"], self.box["normals"]]))
        flat = (both["tris"][:, :, 2] == 8).all(1) | (both["tris"][:, :, 0] == 20).all(1)
        both["normals"][flat] *= -1
        self.assertEqual(list(check.unsound([both])), ["feature_two: the normals of 4 faces do not agree with them at 11.00,-2.50,8.00, 2.00 x 3.00 x 0.00 ft; at 20.00,0.25,0.00, 0.00 x 0.50 x 0.004 ft"])

    def test_inside_out(self):
        turned = dict(self.box, tris=self.box["tris"][:, ::-1], normals=-self.box["normals"])
        self.assertIn("inside out", *check.unsound([turned]))


if __name__ == "__main__":
    unittest.main()
