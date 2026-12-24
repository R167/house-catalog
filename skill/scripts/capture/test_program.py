"""The whole program once, as somebody types it, on a tiny walk: that its parts fit together. What each part says is tested beside it.

This is the one test here with programs and files in it: `start` runs its two slow parts as processes of their own, and the video is read by ffmpeg."""
import json
import pathlib
import shutil
import subprocess
import sys
import zipfile

import numpy as np
import pytest
from PIL import Image

import fusion
import made
import roomcapture as rc
import video

ROOM = [([-1, -1, -1], [5, 0, 6]), ([-1, 2.5, -1], [5, 3, 6]), ([-1, -1, -1], [0, 3, 6]), ([4, -1, -1], [5, 3, 6]), ([-1, -1, -1], [5, 3, 0]), ([-1, -1, 5], [5, 3, 6])]      # 4 x 5 m and 2.5 m high, seen from inside
EYE, SIZE = np.array([2, 1.4, 2.5]), (160, 120)
WIDE = [[80., 0, 79.5], [0, 80., 59.5], [0, 0, 1]]
WAYS = [(np.sin(a) * np.cos(b), np.sin(b), np.cos(a) * np.cos(b)) for b in (-.5, .5, 0) for a in np.linspace(0, 2 * np.pi, 24, endpoint=False)]


@pytest.fixture(scope="module")
def walk(tmp_path_factory):
    """Somebody turns round in a room, for 18 s: four pictures and depth maps a second, each picture a grey of its own, and three photos"""
    folder = tmp_path_factory.mktemp("whole") / "2030-01-01_100000-walk"
    poses = [made.look(EYE, EYE + way) for way in WAYS]
    files = made.files(*(made.still(f"000{i + 1}", poses[48 + 6 * i], ROOM, t=2. + i / 2, K=WIDE, size=SIZE, grid=(80, 60), picture=np.full((120, 160, 3), 90 + 30 * i, "u1")) for i in range(3)),
                       **made.frames(*((i / 4, T, ROOM) for i, T in enumerate(poses)), K=WIDE, size=SIZE, grid=(80, 60), video=True),
                       planes_json=[made.level("a", 0, 0, 0, 4, 5)], events_jsonl=[dict(t=2., type="press", still="0001")], transcript_jsonl=[dict(t0=1.9, t1=2.1, text="here")])
    for name, v in files.items():
        to = folder / name
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(v if isinstance(v, bytes) else ("\n".join(map(json.dumps, v)) if name.endswith(".jsonl") else json.dumps(v)).encode())
    if shutil.which("ffmpeg"):
        (folder / "video").mkdir()
        grey = b"".join(bytes([20 + 3 * i]) * (3 * 160 * 120) for i in range(len(poses)))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "160x120", "-r", "4", "-i", "-", "-pix_fmt", "yuv420p", "-video_track_timescale", "1000000", folder / "video/000.mov"], input=grey, check=True, timeout=15)
    with zipfile.ZipFile(f"{folder}.zip", "w") as z:                       # stored and not packed, as the phone writes it
        for f in sorted(p for p in folder.rglob("*") if p.is_file()):
            z.write(f, f.relative_to(folder.parent))
    return f"{folder}.zip"


@pytest.mark.timeout(180)
def test_start(walk, tmp_path):
    """Three programs, which take 5 seconds of processor together. It goes on as soon as they end: the limit is only for one that never does, and is far off, as a computer that is busy with other work gives them little time"""
    out = tmp_path / "start"
    r = subprocess.run([sys.executable, "-B", "-I", pathlib.Path(rc.__file__), "start", walk, out], capture_output=True, text=True, timeout=170)
    assert r.returncode == 0 and "NOT MADE" not in r.stdout, r.stdout + r.stderr
    order = [r.stdout.find(w) for w in ("3 stills", "all that was said", "[HERE]", "being made now", "== the photos: ")]
    assert -1 not in order and order == sorted(order)
    assert all((out / f).stat().st_size for f in ("views/0001.jpg", "views/sheet.jpg", "walls/walls.png")) and not (out / "depth").exists()
    found = json.loads((out / "walls" / "walls.json").read_text())
    assert sorted(f["looks"] for f in found["faces"]) == ["+x", "+y", "-x", "-y"] and found["ceilings"][0]["z"] * .3048 == pytest.approx(2.5, abs=.012)


@pytest.mark.timeout(60)
def test_the_depth_of_the_walk(walk, tmp_path):
    """in this process, a few seconds of drawing"""
    rc.main(["depth", walk, str(tmp_path / "depth")])
    assert (tmp_path / "depth" / "overview.png").stat().st_size
    depth = json.loads((tmp_path / "depth" / "depth.json").read_text())
    assert depth["parts"][0]["ceiling_over_floor"] == pytest.approx(8.2, abs=.03) and depth["plan_to_world"][1][:3] == [0, 0, .3048]      # not .305: that is half an inch across a house


@pytest.mark.timeout(60)
def test_the_depth_of_one_place(walk, tmp_path, capsys):
    """4 ft around the photos, which were taken in the middle of the room of 4 x 5 m: 6.56 and 8.2 ft from its corner"""
    rc.main(["depth", walk, str(tmp_path), "--at", "0001", "4"])
    depth = json.loads((tmp_path / "depth.json").read_text())
    assert sorted((depth["place"]["x"], depth["place"]["y"])) == pytest.approx([6.56, 8.2], abs=.05) and depth["place"]["radius"] == pytest.approx(4)
    assert capsys.readouterr().out.count("within 4.0 ft of x ") == 1 and depth["parts"][0]["free_ground_square_ft"] == pytest.approx(np.pi * 16, rel=.05)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_the_pictures_of_the_video(walk, tmp_path, capsys):
    s = rc.Session(walk)
    stream = fusion.Stream(s)
    assert np.allclose(video.times(s.url("video/000.mov")), [r["pts"] for r in stream.rows], atol=1)      # to the microsecond
    some = [stream.rows[i] for i in (3, 4, 60)]
    assert [round((rgb.mean() - 20) / 3) for _, rgb in stream.pictures(some)] == [3, 4, 60]
    rc.main(["frames", walk, str(tmp_path / "f"), "1.0", "40"])
    said = capsys.readouterr()
    assert "NOT NEAR" not in said.out and "1 frames in" in said.out and "t=40.00: no picture" in said.err
    m = json.loads((tmp_path / "f" / "frames.json").read_text())
    assert abs(m[0]["t"] - 1) < .3 and Image.open(tmp_path / "f" / pathlib.Path(m[0]["file"]).name).size == SIZE
