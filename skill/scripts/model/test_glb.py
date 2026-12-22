"""Reads and draws a file as other programs write them, such as a layer of furniture: python -I test_glb.py (the picture needs a C compiler)"""
import io
import json
import pathlib
import struct
import sys
import tempfile
import unittest
from unittest import mock
import zlib

import numpy as np
from PIL import Image

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "capture")]
import glb
import layer
import look
import over


def saved(size, format, color=(200, 100, 50)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format)
    return out.getvalue()


def declared(w, h):
    """a PNG that says it is w x h, and holds next to nothing"""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\0")) + chunk(b"IEND", b"")


def file(folder, materials, nodes, image=None):
    """a .glb with one upright square, 1 m wide and high, its front to -y of the house; each node may show it as mesh 0 (with material 0), 1, and so on"""
    points = np.array([[0, 0, 0, 0, 1], [1, 0, 0, 1, 1], [1, 1, 0, 1, 0], [0, 1, 0, 0, 0]], "<f4")  # place and uv, one after the other
    data, views = points.tobytes() + np.array([0, 1, 2, 0, 2, 3], "u1").tobytes() + b"\0\0", [dict(buffer=0, byteOffset=0, byteLength=80, byteStride=20), dict(buffer=0, byteOffset=80, byteLength=6)]
    doc = dict(asset=dict(version="2.0"), scenes=[dict(nodes=[0])], nodes=nodes, materials=materials, bufferViews=views,
               accessors=[dict(bufferView=0, componentType=5126, count=4, type="VEC3"), dict(bufferView=0, byteOffset=12, componentType=5126, count=4, type="VEC2"), dict(bufferView=1, componentType=5121, count=6, type="SCALAR")],
               meshes=[dict(primitives=[dict(attributes=dict(POSITION=0, TEXCOORD_0=1), indices=2, material=k)]) for k in range(len(materials))])
    if image is not None:  # rows of colors, or the bytes of a picture file
        out = io.BytesIO()
        if isinstance(image, bytes):
            out.write(image)
        else:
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

    def shown(self, image, color=(1., 1., 1.)):
        look_ = dict(baseColorTexture=dict(index=0), baseColorFactor=[*color, 1])
        part, = glb.read(file(self.tmp, [dict(pbrMetallicRoughness=look_)], [dict(name="a", mesh=0)], image))
        return part

    def test_colored_picture(self):
        """the color of the material is in what is drawn and in the mean, and the picture stays bytes"""
        color = np.array([.5, 1., .25])
        part = self.shown([[[200, 100, 50]]], color)
        want = (np.array([200, 100, 50]) / 255.) ** 2.2 * color
        self.assertEqual(part["image"].dtype, np.uint8)
        np.testing.assert_allclose(glb.texels(part["image"], np.array([[.5, .5]]), part["tint"])[0], want)
        np.testing.assert_allclose(part["rgb"], want ** (1 / 2.2))
        img, _ = look.draw(look.rasterizer(), [part], (1.64, -8, 1.5), (1.64, 0, 1.5), width=200, height=200)
        seen, plain = np.array(img)[100, 100].astype(float), look.draw(look.rasterizer(), [dict(part, image=np.full((1, 1, 3), 255, "u1"))], (1.64, -8, 1.5), (1.64, 0, 1.5), width=200, height=200)[0]
        np.testing.assert_allclose(seen / np.array(plain)[100, 100], (want / color) ** (1 / 2.2), atol=.03)

    def test_picture_of_another_kind(self):
        """only PNG and JPEG are opened; the face then has the color of its material"""
        eps = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 4 4\n%%EndComments\n%%EOF\n"
        for name, image in (("GIF", saved((4, 4), "GIF")), ("EPS", eps), ("BMP", saved((4, 4), "BMP"))):
            with self.subTest(name):
                part = self.shown(image, (.5, .5, .5))
                self.assertNotIn("image", part)
                np.testing.assert_allclose(part["rgb"], .5 ** (1 / 2.2))

    def test_picture_too_large(self):
        """a picture that says it is huge is not opened; a large one is made smaller"""
        for size in ((9000, 9000), (100000, 100000)):
            with self.subTest(size=size):
                self.assertNotIn("image", self.shown(declared(*size)))
        for format in ("PNG", "JPEG"):
            with self.subTest(format), mock.patch.object(glb, "PICTURE", 400 * 400):      # a small one, against a smaller limit
                image = self.shown(saved((600, 400), format))["image"]
                self.assertLessEqual(image.shape[0] * image.shape[1], glb.PICTURE)
                self.assertGreater(image.shape[0] * image.shape[1], glb.PICTURE * .99)
                np.testing.assert_allclose(image[0, 0].astype(int), [200, 100, 50], atol=3)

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

    def test_names_with_control_signs(self):
        """a name or a material of anybody's file cannot drive the terminal: it is cleaned once, where the file is read"""
        bad, clean = "a\x1b[2J\n\u202eb", "a [2J  b"
        path = file(self.tmp, [dict(name=bad)], [dict(name=bad, mesh=0)])
        part, = over.parts([str(path)])
        self.assertEqual((part["name"], part["chain"], part["material"]), (clean, [clean], clean))
        self.assertIn(clean, glb.by_name([part]))
        self.assertEqual(layer.few([bad], {bad: []}), clean)


if __name__ == "__main__":
    unittest.main()
