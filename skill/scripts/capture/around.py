"""What lies just outside a photo of a walk: the few pictures of the video, from the seconds around it, that together show the most of that. Used by roomcapture.py around, and by the catalog.

They are chosen by the depth map of each moment and by where the phone was, in the module house_capture. What the depth shows to have moved since is left out: a door that was still shut."""
import numpy as np

import fusion

SECONDS = 5.0                                                            # before and after the photo
MOST = 3
MOMENTS = 200                                                            # looked at, at most: the phone writes 100 depth maps in these seconds, but a file from a stranger may say anything
NEAR = 0.12                                                              # seconds: of the pictures so close to the one chosen, the sharpest is taken
OLD = "this needs the package house_capture, 0.4.0 or newer, which is optional for the rest: references/local.md, \"Set up\", has the line that installs it"


def smear(before, after, cam, far, exposure):
    """Pixels by which a picture is unsharp, as the phone turned and moved between two rows of frames.jsonl around it"""
    A, B, dt = np.array(before["T"], float), np.array(after["T"], float), after["t"] - before["t"]
    if dt <= 0:
        return 0.
    turn = np.arccos(np.clip((np.trace(A[:3, :3].T @ B[:3, :3]) - 1) / 2, -1, 1))
    return float((turn + np.linalg.norm(B[:3, 3] - A[:3, 3]) / far) / dt * exposure * cam.K[0, 0])


def side(right, down):
    """Where something lies from the middle of an upright picture, in words"""
    words = [w for v, w in ((-down, "above"), (down, "below"), (-right, "to the left"), (right, "to the right")) if v > .38]      # less is within 22 degrees of the other axis
    return " and ".join(words)


def moments(st, photo):
    """The rows of the video with depth around a photo, each with its map, its camera and how unsharp it is. Of too many, some spread evenly; no depth is read before that"""
    fit = [i for i, r in enumerate(st.rows) if abs(r["t"] - photo.t) <= SECONDS and r["world"] == photo.world and r["tracking"] == "normal" and r.get("video") is not None and r.get("depth")]
    if len(fit) > MOMENTS:
        fit = [fit[k * (len(fit) - 1) // (MOMENTS - 1)] for k in range(MOMENTS)]
    out = []
    for i in fit:
        r = st.rows[i]
        m = next(iter(st.maps([r])), None)
        if m is None:
            continue
        near = [q for q in st.rows[max(0, i - 1):i + 2] if q["world"] == r["world"]]
        known = m.mm[m.mm > 0]
        out.append((r, m, smear(near[0], near[-1], st.camera(r), max(.3, np.median(known) / 1000) if len(known) else 2., r.get("exposure_s") or 1 / 60)))
    return out


def around(s, photo, out):
    """Writes the pictures into the folder out, as roomcapture.py frames does, the one that adds most first. Returns a row for each, and the seconds before or after the photo that were left out as something had moved."""
    if not getattr(fusion.house_capture, "around", None):
        raise SystemExit(OLD)
    st = fusion.Stream(s, (photo.t - SECONDS, photo.t + SECONDS))
    seen = moments(st, photo)
    if not seen:
        raise SystemExit(f"there is no video with depth within {SECONDS:.0f} s of photo {photo.id}")
    now = min(range(len(seen)), key=lambda i: abs(seen[i][0]["t"] - photo.t))
    best, moved = fusion.house_capture.around((photo.cam.w, photo.cam.h, photo.cam.K, photo.cam.T), [(m.mm, m.cam.K, m.T) for _, m, _ in seen], [u for *_, u in seen], now, MOST)
    known = len(s.problems)
    made = fusion.save_frames(s, out, [seen[i][0]["t"] for i, *_ in best], NEAR, stream=st, photos=False) if best else []
    if len(made) < len(best):
        raise SystemExit(f"{len(best) - len(made)} of the {len(best)} pictures around photo {photo.id} cannot be taken out of the video: {'; '.join(s.problems[known:]) or 'it has none at that time'}")
    for m, (_, adds, right, down) in zip(made, best):
        up = {0: (right, down), 90: (-down, right), 180: (-right, -down), 270: (down, -right)}[photo.rot]
        m |= dict(seconds=round(m["t"] - photo.t, 1), side=side(*up), adds=round(adds, 2))
    return made, [seen[i][0]["t"] - photo.t for i in moved]


def when(seconds):
    return "at the same moment" if not seconds else f"{abs(seconds):.1f} s {'after' if seconds > 0 else 'before'} the photo"


def left_out(seconds):
    """What to say of the moments that were left out"""
    spans = []
    for t in sorted(seconds):
        if spans and t - spans[-1][1] < .5:
            spans[-1][1] = t
        else:
            spans.append([t, t])
    return "" if not spans else ("left out, as something had moved, such as a door, or a mirror confused the depth: " + ", ".join(f"{a:+.1f} to {b:+.1f} s" if round(a, 1) != round(b, 1) else f"{a:+.1f} s" for a, b in spans))
