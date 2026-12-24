"""Pictures out of a video. The tests that start ffmpeg do so because its counting and seeking is what they are about."""
import os
import shutil
import subprocess
import time

import numpy as np
import pytest

import video
from checked import Broken

SECOND = 1_000_000
FILM = np.arange(30) * SECOND // 10                                       # three seconds, ten pictures each


def test_near_pictures_go_together_and_a_gap_or_a_full_piece_begins_another():
    assert video.pieces(FILM, [0, 1, 5, 25, 26, 27], 9) == [[0, 1, 5], [25, 26, 27]]
    assert video.pieces(FILM, [0, 1, 2, 3, 4], 2) == [[0, 1], [2, 3], [4]]
    assert video.pieces(FILM, [], 2) == []
    assert video.pieces(FILM, [0, 10, 20, 29], 9) == [[0, 10, 20, 29]]     # 2.9 s in all, but never more than 1 s without a picture


def test_the_filter_goes_by_the_time_from_where_ffmpeg_begins():
    # It begins at 0.65 s, half way between pictures 6 and 7.
    assert video.chosen(FILM, [7, 8, 9, 12]) == r"select=between(t\,0.000000\,0.300000)+between(t\,0.500000\,0.600000)"
    assert video.chosen(FILM, [0, 29]) == r"select=between(t\,0.000000\,0.050000)+between(t\,2.850000\,3.900000)"


def test_ffmpeg_takes_the_filter_of_many_pictures_apart():
    """Every other one of 202 is 101 stretches, one more than ffmpeg takes in a row. It is ffmpeg that says what it takes"""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    wanted = video.chosen(np.arange(202) * SECOND // 10, list(range(0, 202, 2)))
    run = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "nullsrc=s=16x16:r=10:d=20.2", "-vf", wanted, "-fps_mode", "passthrough", "-f", "framecrc", "-"],
                         capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr[-200:]
    assert sum(not line.startswith("#") for line in run.stdout.splitlines()) == 101


def test_patience_grows_with_the_work_and_ends():
    assert 30 < video.patience(FILM, [0, 1]) < video.patience(FILM, [0, 29]) < 60
    assert video.patience(FILM, [0, 400_000]) == 300


DRAWN = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x48:r=10:d=3,format=yuv444p,geq=lum=20+7*N:cb=128:cr=128,format=yuv420p", "-color_range", "tv"]


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    """Three seconds with a key picture each second. The picture with number n has the brightness 20 + 7 n."""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    path = tmp_path_factory.mktemp("film") / "a.mov"
    subprocess.run([*DRAWN, "-g", "10", "-movflags", "+faststart", str(path)], check=True, timeout=20)
    return path


def numbers(path, wanted, problems, at=FILM):
    """Which pictures came, by the number they were given and by what they show"""
    return [(i, round(((rgb.mean() * 219 / 255 + 16) - 20) / 7)) for i, rgb in video.pictures(f"file:{path}", at, wanted, 64, 48, problems)]


def test_each_picture_is_the_one_that_was_asked_for(film):
    problems, wanted = [], [0, 3, 4, 9, 10, 29]
    assert video.times(f"file:{film}").tolist() == FILM.tolist()
    assert numbers(film, wanted, problems) == [(i, i) for i in wanted]
    assert problems == []
    # Beside the pictures come small ones, by which they are rated: these show one flat grey.
    rated = list(video.pictures(f"file:{film}", FILM, wanted, 64, 48, problems, rated=True))
    assert [r[0] for r in rated] == wanted and all(r[2] < .1 for r in rated)
    assert problems == []


def test_pictures_whose_times_are_no_whole_microseconds(tmp_path):
    """fifteen a second, as walks have them"""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    path, problems = tmp_path / "a.mov", []
    subprocess.run([*(a.replace("r=10", "r=15").replace("7*N", "4*N") for a in DRAWN), "-g", "15", str(path)], check=True, timeout=20)
    at = video.times(f"file:{path}")
    assert np.allclose(at, np.arange(45) * SECOND / 15, atol=1)
    assert [(i, round(((rgb.mean() * 219 / 255 + 16) - 20) / 4)) for i, rgb in video.pictures(f"file:{path}", at, [0, 1, 14, 15, 16, 44], 64, 48, problems)] == [(i, i) for i in (0, 1, 14, 15, 16, 44)] and problems == []


def test_a_broken_picture_moves_none_of_those_after_it(tmp_path):
    """Every picture is a key picture here, so that each shows its own number whatever is broken before it."""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    path, problems = tmp_path / "a.mov", []
    subprocess.run([*DRAWN, "-g", "1", str(path)], check=True, timeout=20)
    places = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "packet=size,pos", "-of", "csv=p=0", str(path)], check=True, capture_output=True, text=True, timeout=20).stdout.split()
    film = bytearray(path.read_bytes())
    size, at = map(int, places[4].split(","))
    film[at:at + size] = bytes(size)
    path.write_bytes(film)
    assert numbers(path, [3, 4, 5, 12, 29], problems) == [(i, i) for i in (3, 5, 12, 29)]
    assert len(problems) == 1 and problems[0].startswith("1 pictures of the video, the first at 0.4 s, cannot be read")
    # Nobody asked for the broken one: ffmpeg still says that there is one, and so do we.
    assert numbers(path, [3, 5], problems) == [(3, 3), (5, 5)]
    assert len(problems) == 2 and "damaged between 0.3 and 0.5 s or soon after" in problems[1]


def test_two_pictures_almost_at_once_are_no_damage(tmp_path):
    """A walk now and then has two pictures much nearer to each other than the rest. ffmpeg counted the time of what it writes in pictures per second, gave both
    the same, and complained, which was reported as a damaged video. Picture 6 comes 1 ms after picture 5 here"""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    path, problems = tmp_path / "a.mov", []
    subprocess.run([*DRAWN, "-vf", r"settb=1/1000000,setpts=if(eq(N\,6)\,0.501\,N/10)/TB", "-fps_mode", "passthrough", "-enc_time_base", "1:1000000", "-video_track_timescale", "1000000", "-g", "10", "-bf", "0", str(path)], check=True, timeout=20)
    at = video.times(f"file:{path}")
    assert at[4:8].tolist() == [400_000, 500_000, 501_000, 700_000]
    assert numbers(path, [4, 5, 6, 7], problems, at) == [(i, i) for i in (4, 5, 6, 7)] and problems == []


def test_a_video_that_does_not_begin_at_0(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    path, problems = tmp_path / "a.mov", []
    subprocess.run([*DRAWN, "-g", "10", "-output_ts_offset", "0.5", str(path)], check=True, timeout=20)
    at = video.times(f"file:{path}")
    assert at[0] == SECOND // 2
    assert numbers(path, [2, 25], problems, at) == [(2, 2), (25, 25)] and problems == []


def test_what_is_listed_and_not_there_is_told_and_the_rest_comes(tmp_path):
    """Twelve seconds, as ffmpeg reads some 20 pictures past the last one that it is asked for: the end is out of reach of the first two. Picture 30 is as dark as picture 0 again"""
    if not shutil.which("ffmpeg"):
        pytest.skip("no ffmpeg")
    path, problems = tmp_path / "cut.mov", []
    subprocess.run([*(a.replace("d=3", "d=12").replace("7*N", "7*mod(N\\,30)") for a in DRAWN), "-g", "10", "-movflags", "+faststart", str(path)], check=True, timeout=20)
    path.write_bytes(path.read_bytes()[:-200])
    assert numbers(path, [0, 1, 31, 119], problems, np.arange(120) * SECOND // 10) == [(0, 0), (1, 1), (31, 1)]
    assert len(problems) == 1 and problems[0].startswith("1 pictures of the video, the first at 11.9 s, cannot be read")


def test_a_file_that_is_no_video_is_refused_with_the_reason(film):
    with pytest.raises(Broken, match="found none and ended with 1, .+"):
        video.times(f"file:{__file__}")


@pytest.fixture
def started(monkeypatch, tmp_path):
    """Puts a script in the place of ffmpeg; gives what makes it, and the processes that were started"""
    processes, real = [], subprocess.Popen

    def popen(*a, **k):
        processes.append(real(*a, **k))
        return processes[-1]

    def instead(script):
        (tmp_path / "ffmpeg").write_text(f"#!/bin/sh\n{script}\n")
        (tmp_path / "ffmpeg").chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setattr(video.subprocess, "Popen", popen)
        return processes
    return instead


def test_one_that_hangs_is_stopped_with_the_others(started, monkeypatch):
    processes = started("exec tail -f /dev/null")
    monkeypatch.setattr(video, "patience", lambda at, piece: 0)
    with pytest.raises(Broken, match="did not come"):
        list(video.pictures("x", FILM, [0, 25], 64, 48, []))
    assert processes and all(p.returncode is not None for p in processes)


def test_one_that_dies_is_noticed_at_once(started):
    started("echo no such thing >&2; exit 3")
    problems, began = [], time.monotonic()
    assert list(video.pictures("x", FILM, [0], 64, 48, problems)) == []
    assert time.monotonic() - began < 5
    assert "ended with 3, 'no such thing'" in problems[0]


def test_nothing_goes_on_when_nobody_asks_for_the_rest(started, monkeypatch):
    # The first piece is there at once, with its time; the second never comes.
    processes = started('''for a; do case "$last" in rgb24) into=${a#pipe:};; framecrc) times=${a#pipe:};; esac; last=$a; done
case "$*" in *"-ss 0.0"*) head -c 9216 /dev/zero > /dev/fd/$into; echo "0, 0, 0, 1, 768, 0x0" > /dev/fd/$times;; *) exec tail -f /dev/null;; esac''')
    monkeypatch.setattr(video.needs, "cores", lambda: 2)
    reader = video.pictures("x", FILM, [0, 25], 64, 48, [])
    assert next(reader)[0] == 0
    reader.close()
    assert len(processes) == 2 and all(p.returncode is not None for p in processes)


def test_ffmpeg_begins_between_two_pictures(monkeypatch):
    """picture 7 is at .7 s and the one before it at .6. Nothing is started: the stand-in ends the test"""
    def popen(call, **_):
        raise RuntimeError(call[call.index("-ss") + 1])
    monkeypatch.setattr(video.subprocess, "Popen", popen)
    for wanted, start in ((7, "0.650000"), (0, "0.000000")):
        with pytest.raises(RuntimeError, match=f"^{start}$"):
            list(video.pictures("x", FILM, [wanted], 64, 48, []))


@pytest.fixture
def asked(monkeypatch):
    """Stand-ins for ffmpeg that write nothing and are done at once. Gives what each was called with, how many ran beside each other at most, and how long each was waited for, on a clock that each start moves on by 10 s"""
    seen = dict(calls=[], most=0, waits=[], now=0, running=0)

    class Done:
        returncode = 0

        def __init__(self, call, **_):
            seen["calls"].append(call)
            seen["now"] += 10
            seen["running"] += 1
            seen["most"] = max(seen["most"], seen["running"])

        def wait(self, limit):
            seen["waits"].append(limit)
            seen["running"] -= 1

    monkeypatch.setattr(video.subprocess, "Popen", Done)
    monkeypatch.setattr(video.time, "monotonic", lambda: seen["now"])
    monkeypatch.setattr(video.needs, "cores", lambda: 3)
    monkeypatch.setattr(video.needs, "memory", lambda: 1.2e9)
    return seen


def test_no_ffmpeg_writes_more_than_a_piece(asked, monkeypatch):
    """A picture of 64 x 48 has 9216 bytes: two go into 20,000, and four pictures take two calls"""
    monkeypatch.setattr(video, "PIECE", 20_000)
    list(video.pictures("x", FILM, [0, 1, 2, 3], 64, 48, []))
    assert [c[c.index("-frames:v") + 1] for c in asked["calls"]] == ["2", "2"]
    assert [(c[c.index("-ss") + 1], c[c.index("-t") + 1]) for c in asked["calls"]] == [("0.000000", "0.150000"), ("0.150000", "0.200000")]


@pytest.mark.parametrize("cores, memory, most", [(3, 1.2e9, 2), (3, 9e9, 3), (2, 9e9, 2), (3, 1e8, 1)])
def test_as_many_side_by_side_as_there_are_cores_and_half_gigabytes(asked, monkeypatch, cores, memory, most):
    monkeypatch.setattr(video.needs, "cores", lambda: cores)
    monkeypatch.setattr(video.needs, "memory", lambda: memory)
    list(video.pictures("x", FILM * 20, [0, 5, 10, 15, 20], 64, 48, []))
    assert len(asked["calls"]) == 5 and asked["most"] == most


def test_each_is_waited_for_from_when_it_began(asked, monkeypatch):
    """Starts at 0 and at 10 s, and it is 20 s when the first is waited for: 80 and 90 of their 100 s are left"""
    monkeypatch.setattr(video, "patience", lambda at, piece: 100)
    list(video.pictures("x", FILM, [0, 25], 64, 48, []))
    assert asked["waits"] == [80, 90]


def test_a_video_from_a_stranger_opens_nothing_else_and_has_a_largest_picture(asked):
    list(video.pictures("x", FILM, [0], 64, 48, []))
    call = asked["calls"][0]
    before = call[:call.index("-i")]
    for name, value in (("-protocol_whitelist", "file,subfile"), ("-codec_whitelist", "hevc,h264"), ("-f", "mov"), ("-max_pixels", "12582912")):
        assert before[before.index(name) + 1] == value


def test_the_small_picture_for_the_rating_is_wide_and_not_high(asked):
    """640 wide and 480 high, as it is read again; without colours. The large one as asked for"""
    list(video.pictures("x", FILM, [0], 64, 48, [], rated=True))
    ways = asked["calls"][0][asked["calls"][0].index("-filter_complex") + 1]
    assert "[small0]extractplanes=y,scale=640:480[small]" in ways and "[large0]scale=64:48[large]" in ways


def test_detail_by_hand():
    """one pixel of 1: in the 3 x 3 inside the edge that gives 4 and four times -1, whose squares are 20 of 9. A slope has none"""
    one = np.zeros((5, 5))
    one[2, 2] = 1
    assert video.detail(one) == pytest.approx(20 / 9) and video.detail(np.arange(25).reshape(5, 5)) == 0


def test_more_detail_counts_for_more():
    lines = np.tile(np.array([0, 0, 200, 200], "u1"), (480, 160))
    assert video.detail(np.full((480, 640), 90, "u1")) == 0 < 1000 < video.detail(lines)
