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


def edge(at, i):
    """Seconds of the video, half way between picture i and the one before it"""
    if i == 0:
        return 0.
    return (at[i - 1] + at[i]) / 2e6 if i < len(at) else at[-1] / 1e6 + 1


def chosen(at, piece):
    """The filter of ffmpeg that lets the pictures of a piece through. It goes by their time: where one of them is broken and does not come, all after it would be counted wrong"""
    runs, start = [], edge(at, piece[0])
    for i in piece:
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    return "select=" + either([rf"between(t\,{edge(at, a) - start:.6f}\,{edge(at, b + 1) - start:.6f})" for a, b in runs])


def either(terms):
    """The sum of the terms, in halves of halves: ffmpeg refuses an expression that is more than 100 deep, as a sum of 101 terms in a row is"""
    if len(terms) < 3:
        return "+".join(terms)
    half = len(terms) // 2
    return f"({either(terms[:half])})+({either(terms[half:])})"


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
                piece, files = todo.popleft(), [tempfile.TemporaryFile() for _ in range(4 if rated else 3)]      # what it says, when each picture was, and what it draws. They have no names, so the system takes them away however this ends
                start, end, into = edge(at, piece[0]), edge(at, piece[-1] + 1), [f.fileno() for f in files[1:]]
                call = ["ffmpeg", "-nostdin", "-v", "error", "-filter_complex_threads", threads, "-threads", threads, "-max_pixels", str(LARGEST), "-seek_timestamp", "1", "-ss", f"{start:.6f}", "-t", f"{end - start:.6f}", *INPUT, "-i", path, *_output(at, piece, w, h, *(f"pipe:{n}" for n in into))]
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


def _output(at, piece, w, h, moments, large, small=None):
    """What ffmpeg writes: a list with the time of each picture, the pictures, and beside them small ones without colours to rate them by, which it makes in a fraction of the time that we need"""
    # Times in microseconds in all that is written: in pictures per second, two that are almost at once get the same, and ffmpeg complains as if the video were damaged.
    each, raw = ["-fps_mode", "passthrough", "-enc_time_base", "1:1000000", "-frames:v", str(len(piece))], ["-f", "rawvideo", "-pix_fmt"]
    parts = {"large": (f"scale={w}:{h}", [*raw, "rgb24", large]), "moments": ("crop=16:16", ["-f", "framecrc", moments])}
    if small:
        parts["small"] = f"extractplanes=y,scale={SMALL[0]}:{SMALL[1]}", [*raw, "gray", small]
    ways = ";".join(f"[{k}0]{how}[{k}]" for k, (how, _) in parts.items())
    return ["-filter_complex", f"[0:v:0]{chosen(at, piece)},split={len(parts)}{''.join(f'[{k}0]' for k in parts)};{ways}", *(x for k, (_, to) in parts.items() for x in ("-map", f"[{k}]", *each, *to))]


def _read(piece, files, at, w, h, code, problems):
    """What one ffmpeg wrote: each picture under the number of the one that was at its time"""
    with contextlib.ExitStack() as opened:
        words, moments, *drawn = (opened.enter_context(f) for f in files)
        sizes, left = [3 * w * h, SMALL[0] * SMALL[1]][:len(drawn)], list(piece)
        for f in files:
            f.seek(0)
        for line in moments.read().decode("ascii", "replace").splitlines():
            if line.startswith("#"):
                continue
            raw = [np.fromfile(f, "u1", size) for f, size in zip(drawn, sizes)]
            if not left or [len(r) for r in raw] != sizes:
                break
            i = left.pop(int(np.argmin(abs(at[left] - edge(at, piece[0]) * 1e6 - int(line.split(",")[2])))))
            yield (i, raw[0].reshape(h, w, 3), *(detail(r.reshape(SMALL[::-1])) for r in raw[1:]))
        heard = words.read(200)
        if left:
            problems.append(f"{len(left)} pictures of the video, the first at {at[left[0]] / 1e6:.1f} s, cannot be read: ffmpeg ended with {code}, {said(heard)}")
        elif heard:                                                     # it fills in what is broken from the pictures before. It reads some 20 pictures on past the last, and speaks of those too
            problems.append(f"the video is damaged between {at[piece[0]] / 1e6:.1f} and {at[piece[-1]] / 1e6:.1f} s or soon after, and pictures from there can show an earlier moment: ffmpeg says {said(heard)}")
