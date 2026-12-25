# house-capture, the library

Turns the LiDAR recording of a walk through a house into one clean point cloud. It is a Rust library with a Python module on
top. A recording is a few thousand depth maps with the phone's position for each, and optionally the video.

Each point of the cloud has a position, the direction its surface faces, a color, and the number of depth maps that saw it.
Sensor noise is averaged out. People who walked by, and stray points in the air, are removed.

- `crates/house-capture`: the library. `crates` is the Cargo workspace
- `python`: the Python module `house_capture`

The skill in [`../skill`](../skill/SKILL.md) uses the module where it is installed, and does the same in Python where it is not.
All commands here run in this folder, `core/`.

## Use from Python

Python 3.11 or newer, with numpy 2.

```python
import house_capture

fusion = house_capture.Fusion(maps=len(rows), first=rows[0].time, last=rows[-1].time)
for row in rows:                                      # in order of time
    mm = house_capture.sure_depth(row.block)          # height x width, uint16 millimeters, 0 where the depth is unsure
    fusion.add(row.time, mm, row.K, row.T, 1.0, (rgb, rgb_K, rgb_T))      # the picture is optional
cloud = fusion.finish()                               # arrays p, n, c and maps
```

Lengths are meters, y is up, and a camera looks along its own -z, as in ARKit. `K` is the 3 x 3 camera matrix and `T` the
4 x 4 pose. Bad input raises `ValueError`.

These functions do single steps of the work. `help(house_capture)` describes their arguments.

| Name | What it does |
|---|---|
| `Cells` | Averages points in small cells |
| `crowd` | Counts the points around each place |
| `around` | Picks the moments that together show the most around a photo |
| `seen_through` | Counts the maps that show a place, and those that look past it |
| `look_through` | Finds where the camera saw through a wall, for doors and windows |
| `splat` | Paints points into an image |
| `sharpness` | Rates how sharp a picture is |
| `sure_depth` | Unpacks one compressed depth map |

## Results

All calls use every processor, or as many threads as `RAYON_NUM_THREADS` says. The number never changes the result, down to the
last bit.

The library replaces a slower numpy version, which remains the reference. Both give the same points, colors and map counts, with
positions within 0.01 µm. This was checked on a generated walk of 34 seconds and on one recording of 4 minutes, and a test
compares them on an invented room. Another recording may differ at single points. Both versions add in 64 bits but not in the
same order, so the last digit of a sum can differ. Where a point lies exactly on the border of a cell, that digit decides
which cell it goes to, and the points within a few centimeters then move by some micrometers.

## Limits

Recordings may come from strangers, so the library checks everything it reads:

- A depth map has at most 640 x 480 pixels, and unpacking stops at that size.
- The cloud has at most 60 million cells and spans at most 200 m.
- Pictures kept for the colors take at most 2 GB in all.

Memory use depends on the size of the house, not on the length of the walk.

## Build and test

```bash
(cd crates && cargo test --release)
pip install maturin pytest pytest-timeout pillow
maturin develop --release -m python/Cargo.toml        # in a virtual environment
pytest python
```

To compare with the numpy version as well, set `HOUSE_CAPTURE_SCRIPTS=$PWD/../skill/scripts/capture`.

## Wheels

One wheel per platform works for every Python from 3.11 on. The `Core` workflow builds and keeps them as artifacts of the run. It
publishes nothing.

| Platform | Built on | Tested in the workflow |
|---|---|---|
| Linux x86-64 | Linux x86-64 | yes |
| Linux arm64 | Linux arm64 | yes |
| macOS arm64 | Linux x86-64, with zig | no |

### The macOS wheel

The workflow has no Mac to run it on. Test it on a Mac before a release:

```bash
python3 -m venv try && try/bin/pip install house_capture-*-macosx_11_0_arm64.whl pytest pytest-timeout pillow
try/bin/pytest python
```

To build it on a Mac instead, keep your home folder's name out of the file:

```bash
RUSTFLAGS="--remap-path-prefix=$HOME=/build" maturin build --locked --release -m python/Cargo.toml
```

### Versions

The version is in `crates/Cargo.toml`. Raise it with every change that changes a cloud: programs that keep clouds use it to tell
when to make them again. Tags are named `core-X.Y.Z`.

## License

[Apache 2.0](../LICENSE)
