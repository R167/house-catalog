"""Pictures out of the video of a walk, by ffmpeg: as many of them side by side as there are processors, each for a short piece of the video.

An ffmpeg goes to the key picture before the first one it is asked for, there is one each second, and stops after the last. It writes to a file, so
that it never waits for its reader. The video is a file from a stranger: ffmpeg opens nothing else, and its pictures and its time have limits."""
import collections, contextlib, os, re, subprocess, tempfile, time

import numpy as np

import needs
from checked import Broken

INPUT = ["-protocol_whitelist", "file,subfile", "-codec_whitelist", "hevc,h264", "-f", "mov"]      # whatever the file says it is, it is read as a video and opens nothing else
LARGEST = 4096 * 3072                                                    # pixels of a picture that is unpacked. A phone's widest video has 3840 x 2160
APART = 1_200_000                                                        # microseconds: over a longer gap a new ffmpeg is faster than one that reads on
PIECE = 64_000_000                                                       # bytes of pictures that one ffmpeg writes at most
LIST = 60                                                                # seconds for the list of the pictures, which takes 0.1


def times(path):
    """When each picture of a video is, in microseconds from its start. Also works for one that was cut off by a kill."""
    call = ["ffprobe", "-v", "error", *INPUT, "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", "-i", path]
    try:
        out = subprocess.run(call, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=LIST).stdout
    except subprocess.TimeoutExpired:
        raise Broken(f"ffprobe did not list the pictures of the video in {LIST} s")
    return np.array(sorted(round(float(x.strip(",")) * 1e6) for x in out.split() if re.fullmatch(r"\d{1,9}(\.\d{1,9})?", x.strip(","))), dtype=np.int64)


def pieces(at, wanted, most):
    """The numbers of the pictures wanted, in order, as lists for one ffmpeg each: near each other, and `most` at most"""
    out = []
    for i in wanted:
        if out and at[i] - at[out[-1][-1]] <= APART and len(out[-1]) < most:
            out[-1].append(i)
        else:
            out.append([i])
    return out


def chosen(piece):
    """The filter of ffmpeg that lets the pictures of a piece through, which it counts from the first one"""
    runs = []
    for i in (i - piece[0] for i in piece):
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return "select=" + "+".join(rf"between(n\,{a}\,{b})" for a, b in runs)


def patience(at, piece):
    """Seconds after which an ffmpeg is given up: over ten times what it takes, also where others work on the same computer"""
    return min(300, 30 + .5 * (piece[-1] - piece[0] + 1))


def pictures(path, at, wanted, w, h, problems):
    """(number, RGB array h x w) of each picture wanted, in order. `at` is what times gave, `wanted` are places in it, in order.
    Those that cannot be read are left out, and a line about it is added to `problems`."""
    todo = collections.deque(pieces(at, wanted, max(1, PIECE // (3 * w * h))))
    side = max(1, min(8, len(todo), needs.cores(), int(needs.memory() // 500e6)))
    threads, running, number = str(max(1, needs.cores() // side)), collections.deque(), 0
    with tempfile.TemporaryDirectory(prefix="pictures-") as folder:
        try:
            while todo or running:
                while todo and len(running) < side:
                    piece, file, number = todo.popleft(), os.path.join(folder, str(number)), number + 1
                    i = piece[0]
                    start = (at[i - 1] + at[i]) / 2e6 if i else 0        # between two pictures, so that no rounding takes the wrong one
                    call = ["ffmpeg", "-nostdin", "-v", "error", "-threads", threads, "-max_pixels", str(LARGEST), "-ss", f"{start:.6f}", *INPUT, "-i", path, "-map", "0:v:0",
                            "-vf", f"{chosen(piece)},scale={w}:{h}", "-fps_mode", "passthrough", "-frames:v", str(len(piece)), "-f", "rawvideo", "-pix_fmt", "rgb24", file]
                    with open(file + ".said", "wb") as said:
                        running.append((piece, file, time.monotonic(), subprocess.Popen(call, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=said)))
                piece, file, began, p = running[0]
                limit = patience(at, piece)
                try:
                    p.wait(max(0, began + limit - time.monotonic()))
                except subprocess.TimeoutExpired:
                    raise Broken(f"ffmpeg was stopped: the pictures from {at[piece[0]] / 1e6:.1f} s to {at[piece[-1]] / 1e6:.1f} s of the video did not come in {limit:.0f} s")
                running.popleft()
                yield from _read(piece, file, at, w, h, p.returncode, problems)
        finally:                                                        # also where nobody asks for the rest
            for *_, p in running:
                p.kill()
            for *_, p in running:
                p.wait(10)


def _read(piece, file, at, w, h, code, problems):
    """What one ffmpeg wrote, and takes the file away"""
    with open(file, "rb") if os.path.exists(file) else contextlib.nullcontext() as f:
        for k, i in enumerate(piece):
            raw = np.fromfile(f, "u1", 3 * w * h) if f else ()
            if len(raw) < 3 * w * h:
                with open(file + ".said", "rb") as said:
                    why = said.read(200).decode("ascii", "replace").split("\n")[0]
                problems.append(f"{len(piece) - k} pictures of the video from {at[i] / 1e6:.1f} s on cannot be read: ffmpeg ended with {code}, {why!r}")
                break
            yield i, raw.reshape(h, w, 3)
    for name in (file, file + ".said"):
        with contextlib.suppress(FileNotFoundError):
            os.remove(name)
