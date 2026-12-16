"""What a real walk shows: recorded and left out, frame rate, tracking, blur expected against seen, video against photos. usage: HOUSE_CAPTURE=the skill .venv/bin/python -B mactools/walk.py CAPTURE.zip OUTDIR"""
import io, json, os, sys; sys.path.insert(0, os.path.join(os.environ.get("HOUSE_CAPTURE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../.claude/skills/house-capture"), "scripts/capture"))
import numpy as np, roomcapture as rc, fusion as fu
from PIL import Image
s, out = rc.Session(sys.argv[1]), sys.argv[2]; os.makedirs(out, exist_ok=True)
for e in s.events:
    if e["type"].startswith(("stream", "video", "pose_jump", "tracking", "highres", "interr", "session_f")): print(f"{e['t']:7.1f} {e['type']} {e.get('detail', '')}")
st = fu.Stream(s); t = np.array([r["t"] for r in st.rows]); gap = np.diff(t)
print(f"{len(t)} rows in {t[-1] - t[0]:.0f} s: {len(gap) / (t[-1] - t[0]):.1f}/s; gaps over 25 ms: {(gap > .025).sum()}, over 100 ms: {(gap > .1).sum()}, longest {1000 * gap.max():.0f} ms")
for k, want in (("video", 30), ("depth", 10)):
    x = np.array([r["t"] for r in st.rows if r.get(k) is not None]); print(f"{k}: {len(x)}, {(len(x) - 1) / (x[-1] - x[0]):.1f}/s, longest gap {1000 * np.diff(x).max():.0f} ms")
print("tracking:", {k: sum(r["tracking"] == k for r in st.rows) for k in {r["tracking"] for r in st.rows}})
size = {}
for n in s.names:
    try: size[n.split("/")[0]] = size.get(n.split("/")[0], 0) + s.size(n)
    except AttributeError: break
if size: print("MB a minute:", {k: round(v / 1e6 / (t[-1] - t[0]) * 60, 1) for k, v in size.items()})
# Blur across the direction of motion cannot be measured directly: the photo and the video frame of the same moment are compared at the video's size.
gray = lambda im: np.asarray(im.convert("L"), float)
sharp = lambda a: float(np.mean(np.abs(np.diff(a, axis=0))[:, :-1] ** 2 + np.abs(np.diff(a, axis=1))[:-1] ** 2)) / (a.std() ** 2 + 1)
film = [r for r in st.rows if r.get("video") is not None]; ft = np.array([r["t"] for r in film]); photos = list(s.stills.values()); near = {}
for x in photos:
    i = int(np.argmin(abs(ft - x.t)))
    if abs(ft[i] - x.t) < .1: near[i] = x
for r, rgb in st.pictures([film[i] for i in sorted(near)]):
    x = near[film.index(r)]; v = Image.fromarray(rgb); p = x.photo(); small = p.resize(v.size, Image.LANCZOS); up = v.resize(p.size, Image.BICUBIC)
    b = x.row["turn_rps"] * x.cam.K[0, 0] * (x.row["photo"].get("exposure_s") or 0)
    print(f"{x.id} {x.kind:8} expected {b:5.1f} px  exposure photo 1/{1 / (x.row['photo'].get('exposure_s') or 1):.0f} video 1/{1 / (r.get('exposure_s') or 1):.0f}  apart {1000 * (r['t'] - x.t):+4.0f} ms"
          f"  detail: photo {sharp(gray(p)):.4f}, video enlarged {sharp(gray(up)):.4f}; at video size photo {sharp(gray(small)):.4f} video {sharp(gray(v)):.4f}")
    w, h = p.size; c = (w // 2 - 500, h // 2 - 500, w // 2 + 500, h // 2 + 500); m = Image.new("RGB", (2010, 1000), "white"); m.paste(p.crop(c), (0, 0)); m.paste(up.crop(c), (1010, 0)); m.save(f"{out}/{x.id}.jpg", quality=90)
