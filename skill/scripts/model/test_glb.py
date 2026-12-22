"""Reads and draws a file as other programs write them, such as a layer of furniture: python -I test_glb.py (the picture needs a C compiler)"""
import io
import json
import pathlib
import struct
import sys
import tempfile
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import glb
import look


def file(folder, materials, nodes, image=None):
    """a .glb with one upright square, 1 m wide and high, its front to -y of the house; each node may show it as mesh 0 (with material 0), 1, and so on"""
    points = np.array([[0, 0, 0, 0, 1], [1, 0, 0, 1, 1], [1, 1, 0, 1, 0], [0, 1, 0, 0, 0]], "<f4")  # place and uv, one after the other
    data, views = points.tobytes() + np.array([0, 1, 2, 0, 2, 3], "u1").tobytes() + b"\0\0", [dict(buffer=0, byteOffset=0, byteLength=80, byteStride=20), dict(buffer=0, byteOffset=80, byteLength=6)]
    doc = dict(asset=dict(version="2.0"), scenes=[dict(nodes=[0])], nodes=nodes, materials=materials, bufferViews=views,
               accessors=[dict(bufferView=0, componentType=5126, count=4, type="VEC3"), dict(bufferView=0, byteOffset=12, componentType=5126, count=4, type="VEC2"), dict(bufferView=1, componentType=5121, count=6, type="SCALAR")],
               meshes=[dict(primitives=[dict(attributes=dict(POSITION=0, TEXCOORD_0=1), indices=2, material=k)]) for k in range(len(materials))])
    if image is not None:
        out = io.BytesIO()
        Image.fromarray(np.array(image, "u1")).save(out, "PNG")
        views.append(dict(buffer=0, byteOffset=len(data), byteLength=len(out.getvalue())))
        data += out.getvalue()
        doc |= dict(images=[dict(bufferView=2, mimeType="image/png")], textures=[dict(source=0)])
    data += b"\0" * (-len(data) % 4)
    text = json.dumps(doc | dict(buffers=[dict(byteLength=len(data))])).encode()
    text += b" " * (-len(text) % 4)
    path = pathlib.Path(folder) / "layer.glb"
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(data)) + struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(data), b"BIN\0") + data)
    return path


class Glb(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = t.name

    def test_color(self):
        """a material without a color is white, and one that is opaque hides what is behind it, whatever its alpha"""
        parts = glb.read(file(self.tmp, [dict(), dict(name="m", doubleSided=True, pbrMetallicRoughness=dict(baseColorFactor=[.5, .5, .5, .2]))], [dict(name="house", children=[1, 2]), dict(name="a", mesh=0), dict(name="b", mesh=1)]))
        self.assertEqual([(p["rgb"].round(2).tolist(), p["alpha"], p["double"]) for p in parts], [([1, 1, 1], 1, False), ([.73, .73, .73], 1, True)])

    def test_moved_nodes(self):
        """moves, turns, sizes and mirrors of all nodes over a mesh count, and a mirrored face still looks to its front"""
        half = 2 ** -.5
        parts = glb.read(file(self.tmp, [dict()], [dict(name="house", translation=[3.048, 0, 0], children=[1, 2]), dict(name="a", mesh=0, rotation=[0, half, 0, half], scale=[2, 1, 1]), dict(name="b", mesh=0, matrix=[-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, .3048, 0, 1])]))
        for p, low, high, front in zip(parts, ([10, 0, 0], [10 - 1 / .3048, 0, 1]), ([10, 2 / .3048, 1 / .3048], [10, 0, 1 + 1 / .3048]), ([1, 0, 0], [0, -1, 0])):
            corners = p["tris"].reshape(-1, 3)
            np.testing.assert_allclose([corners.min(0), corners.max(0)], [low, high], atol=1e-5)
            across = np.cross(p["tris"][0, 1] - p["tris"][0, 0], p["tris"][0, 2] - p["tris"][0, 0])
            np.testing.assert_allclose(across / np.linalg.norm(across), front, atol=1e-6)
            np.testing.assert_allclose(p["normals"][0, 0], front, atol=1e-6)

    def test_picture(self):
        """a picture is drawn where it is, red left and green right, also when the wall is cut; and its mean stands for it elsewhere"""
        path = file(self.tmp, [dict(name="sign", pbrMetallicRoughness=dict(baseColorTexture=dict(index=0)))], [dict(name="house", children=[1]), dict(name="a", mesh=0)], [[[255, 0, 0], [0, 255, 0]]])
        part, = parts = glb.read(path)
        np.testing.assert_allclose(part["rgb"], [.73, .73, 0], atol=.02)
        for shown, top in ((parts, 3), (look.cut(parts, 1.5), 1)):
            img, faults = look.draw(look.rasterizer(), shown, (1.64, -8, top / 2), (1.64, 0, top / 2), width=200, height=200)
            self.assertEqual((faults["magenta"], faults["red"]), (0, 0))
            left, right = (np.array(img)[100, x].astype(int) for x in (90, 110))
            self.assertGreater(left[0] - left[1], 100)
            self.assertGreater(right[1] - right[0], 100)

    def test_outside_its_data(self):
        """a file whose numbers point outside of it, or before it, is refused by name"""
        path = file(self.tmp, [dict()], [dict(name="a", mesh=0)])
        doc, data = glb.opened(path)
        self.assertEqual(len(glb.values(path, doc, data, 0)), 4)
        for table, change in (("accessors", dict(count=5)), ("accessors", dict(count=1 << 62)), ("accessors", dict(count=-1)), ("accessors", dict(count=1.5)), ("accessors", dict(byteOffset=-4)), ("accessors", dict(byteOffset=1 << 40)),
                              ("bufferViews", dict(byteOffset=-20)), ("bufferViews", dict(byteOffset=len(data))), ("bufferViews", dict(byteStride=0)), ("bufferViews", dict(byteStride=-20)), ("bufferViews", dict(byteStride=8)), ("bufferViews", dict(byteStride=1 << 30))):
            with self.subTest(table, **change), self.assertRaisesRegex(ValueError, "layer.glb: accessor 0 does not lie inside"):
                bad = json.loads(json.dumps(doc))
                bad[table][0].update(change)
                glb.values(path, bad, data, 0)

    def test_refused(self):
        """what cannot be read is told"""
        path = pathlib.Path(self.tmp) / "x.glb"
        path.write_bytes(b"<html>")
        with self.assertRaisesRegex(SystemExit, "is no .glb"):
            look.read(path)


if __name__ == "__main__":
    unittest.main()
