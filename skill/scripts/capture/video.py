"""Pictures out of the video of a walk, by ffmpeg: as many of them side by side as there are processors, each for a short piece of the video.

An ffmpeg goes to the key picture before the first one it is asked for, there is one each second, and stops after the last. It writes to a file, so
that it never waits for its reader. The video is a file from a stranger: ffmpeg opens nothing else, and its pictures and its time have limits."""
import collections, contextlib, re, subprocess, tempfile, time

import numpy as np

import needs
from checked import Broken

INPUT = ["-protocol_whitelist", "file,subfile", "-codec_whitelist", "hevc,h264", "-f", "mov"]      # whatever the file says it is, it is read as a video and opens nothing else
LARGEST = 4096 * 3072                                                    # pixels of a picture that is unpacked. A phone's widest video has 3840 x 2160
APART = 1_200_000                                                        # microseconds: over a longer gap a new ffmpeg is faster than one that reads on
PIECE = 64_000_000                                                       # bytes of pictures that one ffmpeg writes at most
SMALL = 640, 480                                                         # the pictures by which detail is rated
LIST = 60                                                                # seconds for the list of the pictures, which takes 0.1


def said(words):
    """The first line of what a program said, safe to print"""
    return repr(words[:200].decode("ascii", "replace").split("\n")[0])


def times(path):
    """When each picture of a video is, in microseconds from its start. Also works for one that was cut off by a kill."""
    call = ["ffprobe", "-v", "error", *INPUT, "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", "-i", path]
    try:
        run = subprocess.run(call, stdin=subprocess.DEVNULL, capture_output=True, timeout=LIST)
    except subprocess.TimeoutExpired:
        raise Broken(f"ffprobe did not list the pictures of the video in {LIST} s")
    out = sorted(round(float(x.strip(",")) * 1e6) for x in run.stdout.decode("ascii", "replace").split() if re.fullmatch(r"\d{1,9}(\.\d{1,9})?", x.strip(",")))
    if not out:
        raise Broken(f"ffprobe found none and ended with {run.returncode}, {said(run.stderr)}")
    return np.array(out, dtype=np.int64)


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


def detail(grey):
    """Share of fine detail in a small grey picture, for choosing between neighbours that show the same."""
    g = np.asarray(grey, float)
    return float(np.var(4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]))


def pictures(path, at, wanted, w, h, problems, rated=False):
    """(number, RGB array h x w) of each picture wanted, in order; if `rated`, with its detail as the third. `at` is what times gave, `wanted` are places in it, in order.
    Those that cannot be read are left out, and a line about it is added to `problems`."""
    todo = collections.deque(pieces(at, wanted, max(1, PIECE // (3 * w * h))))
    side = max(1, min(8, len(todo), needs.cores(), int(needs.memory() // 500e6)))
    threads, running = str(max(1, needs.cores() // side)), collections.deque()
    try:
        while todo or running:
            while todo and len(running) < side:
                piece, files = todo.popleft(), [tempfile.TemporaryFile() for _ in range(3 if rated else 2)]      # what it says, then what it draws. They have no names, so the system takes them away however this ends
                i, into = piece[0], [f.fileno() for f in files[1:]]
                start = (at[i - 1] + at[i]) / 2e6 if i else 0            # between two pictures, so that no rounding takes the wrong one
                call = ["ffmpeg", "-nostdin", "-v", "error", "-threads", threads, "-max_pixels", str(LARGEST), "-ss", f"{start:.6f}", *INPUT, "-i", path, *_output(piece, w, h, *(f"pipe:{n}" for n in into))]
                running.append((piece, files, time.monotonic(), subprocess.Popen(call, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=files[0], pass_fds=into)))
            piece, files, began, p = running[0]
            limit = patience(at, piece)
            try:
                p.wait(max(0, began + limit - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise Broken(f"ffmpeg was stopped: the pictures from {at[piece[0]] / 1e6:.1f} s to {at[piece[-1]] / 1e6:.1f} s of the video did not come in {limit:.0f} s")
            running.popleft()
            yield from _read(piece, files, at, w, h, p.returncode, problems)
    finally:                                                            # also where nobody asks for the rest
        for *_, p in running:
            p.kill()
        for _, files, _, p in running:
            p.wait(10)
            for f in files:
                f.close()


def _output(piece, w, h, large, small=None):
    """What ffmpeg writes: the pictures, and beside them small ones without colours to rate them by, which it makes in a fraction of the time that we need"""
    raw = ["-fps_mode", "passthrough", "-frames:v", str(len(piece)), "-f", "rawvideo", "-pix_fmt"]
    if not small:
        return ["-map", "0:v:0", "-vf", f"{chosen(piece)},scale={w}:{h}", *raw, "rgb24", large]
    both = f"[0:v:0]{chosen(piece)},split[a][b];[a]scale={w}:{h}[large];[b]extractplanes=y,scale={SMALL[0]}:{SMALL[1]}[small]"
    return ["-filter_complex", both, "-map", "[large]", *raw, "rgb24", large, "-map", "[small]", *raw, "gray", small]


def _read(piece, files, at, w, h, code, problems):
    """What one ffmpeg wrote"""
    with contextlib.ExitStack() as opened:
        words, *drawn = (opened.enter_context(f) for f in files)
        sizes = [3 * w * h, SMALL[0] * SMALL[1]][:len(drawn)]
        for f in files:
            f.seek(0)
        for k, i in enumerate(piece):
            raw = [np.fromfile(f, "u1", size) for f, size in zip(drawn, sizes)]
            if [len(r) for r in raw] != sizes:
                problems.append(f"{len(piece) - k} pictures of the video from {at[i] / 1e6:.1f} s on cannot be read: ffmpeg ended with {code}, {said(words.read(200))}")
                break
            yield (i, raw[0].reshape(h, w, 3), *(detail(r.reshape(SMALL[::-1])) for r in raw[1:]))
