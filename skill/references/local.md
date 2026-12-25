# Working on your own computer

You need this page to get a file from the catalog, to send one to it, or to run the
scripts of this skill. Everything else works through the House Catalog connector alone.

## What needs the toolkit

The toolkit is this skill as a folder: its pages, its scripts and an example house.

| To do | Script | What the connector does without it |
|---|---|---|
| Look through a whole walk: speech, photos on one sheet, its walls | `capture/roomcapture.py start` | `house_measure`: sizes and heights in one photo |
| Take the walls, openings and heights out of a walk, make one cloud of its depth | `capture/roomcapture.py walls`, `fuse` | |
| Take frames out of a walk's video | `capture/roomcapture.py frames` | `house_look`: the photos |
| See what lies just outside a photo, from the video | `capture/roomcapture.py around` | `house_look` with `as: "around"` |
| Place a walk or one photo in the house, by the model, another walk or walls that are known; put a walk right that slid, also without a model | `missed.py align`, with `--drift` | |
| Place several walks of a storey beside each other, without a model | `missed.py join` | |
| Measure in house feet: on a known wall, one point in several photos, a box | `capture/roomcapture.py ask` with `--place` | `house_measure`: in one photo |
| See the model over a photo, and what of it is behind many pixels | `capture/roomcapture.py ask --model` | `house_draw`: the model alone |
| Cut parts out of photos, find who shows a place | `capture/roomcapture.py crop`, `sees` | `house_look` with `crop` |
| List where the camera was and which way it looked, second by second | `capture/roomcapture.py path` | |
| Say where a wall, step, floor or ceiling is in a walk, in house feet | `missed.py face` | `house_measure`: one photo |
| Compare the model's walls, floors and ceilings with walks, room by room | `missed.py faces` | `house_model`: with the laser readings |
| Draw a slice through a walk, over the model or alone | `missed.py cut` | |
| Find what a scan shows and the model lacks | `missed.py find` | |
| Draw a plan to write on, or one line to measure | `plan.py` | |
| Build, check, compare and draw a model, fit its walls | `model/build.py`, `check.py`, `compare.py`, `look.py`, `fit.py` | `house_build`, `house_model` and `house_draw` |
| List what the model has in a room or a box | `model/look.py --list` | `house_model`: a room's walls |
| Try edits of `house.toml`: build, check and compare at once | `model/build.py --edits` | `house_build` |
| Change the layer of equipment or furniture; join the work of several agents on one model | `model/layer.py`, `join.py` | |
| Draw a draft of `house_draw` with nobody there | `draw.py` | The user opens the link of the draft |

Records, the marks of a walk, a changed model and answers to remarks go through the
connector in any case.

## Set it up

1. You need a shell with `curl` and `unzip`, and Python 3.11 to 3.15. `ffmpeg` is for a
   walk's video, a C compiler (`cc`) for the pictures of `look.py` and `over`, and `rsvg-convert` for `plan.py`,
   and Chrome or Chromium for `draw.py`, which needs no Python package.

   ```bash
   brew install python@3.13 ffmpeg librsvg && xcode-select --install          # macOS
   sudo apt install python3-venv unzip ffmpeg gcc librsvg2-bin                # Debian, Ubuntu
   ```

2. Call `house_download` with `file` "house-capture". Run the curl command that it answers
   with. It saves `house-capture.zip` and works once, for 15 minutes.
   If you installed the skill as a plugin, or have a clone of its repository, you have these files
   already: `SKILL` is the folder that has `SKILL.md`. Leave out the download and the `unzip` line.
   An update of the plugin comes in a new folder: make the `venv` there again.
3. Unpack it and install the Python packages. The versions are pinned with their checksums.

   ```bash
   mkdir -p ~/.claude/skills && unzip -qo house-capture.zip -d ~/.claude/skills
   SKILL=~/.claude/skills/house-capture; PY=$SKILL/venv/bin/python
   python3 -m venv $SKILL/venv          # python3 -V has to say 3.11 to 3.15; else name one, such as python3.13
   $PY -m pip install --only-binary :all: --require-hashes -r $SKILL/requirements.txt
   ```

   Claude Code then has the skill in every folder. Any other place works too.
   After an update of the skill, run the last line again: photos in HEIC need `pillow_heif`, which an older environment does not have.

   One more package is optional. With it `walls` takes a quarter of the time. If this fails, go on
   without it: the scripts then do the same in Python, on one processor.

   ```bash
   $PY -m pip install --only-binary :all: --require-hashes --no-deps -r $SKILL/requirements-fast.txt
   ```
4. Try it on the example house:

   ```bash
   $PY -I $SKILL/scripts/model/build.py $SKILL/example --out example-house
   $PY -I $SKILL/scripts/model/check.py example-house/house.glb example-house/house.json
   ```

   `check.py` has to say `ok` four times.

Set `SKILL` and `PY` as above in each command where your shell forgets them between two.
The scripts in `scripts/capture/` find that environment by themselves, whatever Python starts them.
The other pages use both. `--help`, or the top of a script, says what it takes.

The toolkit belongs to the server's version. Get it again before a new job, and unpack it
over the old one. If a `requirements` file changed, run its `pip` line again.

## From a walk to its walls

1. `house_captures` lists the walks. `house_download` with the code of one, such as CP-3,
   gives the curl command for its zip. Put `fetch` and the `sha256` of the same answer before it, and the zip to make
   in place of FILE. If any agent on this computer downloaded that walk before, it is there at once.

   ```bash
   $PY -I $SKILL/scripts/capture/roomcapture.py fetch SHA256 curl -gfsS -H 'Authorization: ...' -o 'CP-3.zip' 'https://...'
   ```

   The scripts read the zip as it is.
2. ```bash
   $PY -I $SKILL/scripts/capture/roomcapture.py start CP-3.zip cp-3
   ```

   [walks.md](walks.md), "Start here", says what it makes. Its other commands are for a closer look.
   [walks.md](walks.md) and [new-house.md](new-house.md) say how far to trust each.

### How long it takes

Measured in a Linux container with 4 processors, with the optional package:

| Command | A walk of 2 min | 4 min | 8 min |
|---|---|---|---|
| `start` | 10 s; speech and marks at once | 18 s | 24 s |
| `walls` | 9 s | 14 s | 20 s |
| `walls` without the package | 35 s | 70 s | 75 s |
| `fuse` with colors | | 30 s | 40 s |
| `depth` of one place | | 30 s | 20 to 50 s |
| `depth` of the whole walk | 55 s | 40 s | 2 min |
| `missed.py align` without the package | | | 40 s |
| `missed.py align --drift` without the package | | | 2 min |
| the same without a model | | | 35 s |
| `missed.py find` without the package | | | 1.5 min |

The time depends on how much was seen, not only on the length. `sees` takes about 1 s for each minute of the walk, `faces` up to 20 s
for a room, `over` 5 to 10 s for four photos, all others a second or few.

**These can take over a minute: `start`, `walls`, `fuse`, `depth`, and `align`, `align --drift` and `find` of `missed.py`.** Start each
as a background command of its own, and go on. Many tools stop waiting for a foreground command after two minutes, also for several
that one command starts side by side and waits for. Several walks at once work, each in a process of its own.
For the longest of these walks `start` takes 2 GB of memory. It goes by what there is free, also under the limit of a
container: with little memory or one processor it makes the photos and the walls one after the other. With less still it
puts the place together in smaller parts, which takes longer, and the walls are the same: 1 GB was enough for the longest.
When too many of these commands are at work for the memory, the next one says that it waits.

`walls` and `fuse` make one cloud of the walk. It is kept in the shared folder (below) for every later command
and every other agent. A changed zip gets a new cloud. `depth` has a coarser cloud
of its own, with what the phone was not sure of, and takes its axes from the first: run alone, it makes that too.

`start` makes the photos and the walls at the same time, and says what it is at while it works.

`scripts/capture/synth.py OUT/2030-01-01_100000-walk` makes the walk of a house that does
not exist, to try them on.

### Agents on one walk

All agents of a user on one computer share one folder: `~/Library/Caches/house-capture` on a Mac,
`~/.cache/house-capture` elsewhere (under `XDG_CACHE_HOME` if that is set), or the one that `HOUSE_CAPTURE_CACHE` names.
What lies there goes by the content of the walk, so the name and the folder of your zip do not matter.

- **The walk and its cloud** come from there by themselves: a command says `used again` and the path. If another agent is
  downloading the walk or making the cloud right now, yours says that it waits, and takes the result.
- **A result that others need**, such as the place of the walk after `align --drift`, you leave there, with what it was made from:

  ```bash
  R=$SKILL/scripts/capture/roomcapture.py
  $PY -I $R leave CP-3.zip walk.npz 'place in the house, drift put right' --from house.glb
  $PY -I $R left CP-3.zip                    # what others left: look here before you make your own
  ```

  Use the path that `left` prints, as `--place` or as a WALK.npz. When somebody leaves a newer one of the same name, the
  commands refuse the old one and name the new one. When a file of `--from` has changed, they say `OUTDATED`: ask who left it.
- **On another computer**, or in another pod, there is another shared folder. `pack` and `unpack` take what was left, the clouds and what `join` found in the photos
  there ([walks.md](walks.md), "Several walks"). Do not copy the folder by hand: its notes name the paths of the first computer.
- **Do not save all points of a walk** as a pickle or npz in your own folder: that is gigabytes. Reading
  every depth map again (`fusion.stream_maps`) takes about 10 s for a walk of 8 minutes. Keep the numbers that you got from them.

What nobody used for 7 days is deleted there, and before that what was used longest ago, if all of it is over 5 GB
or over a quarter of the free disk. What was used within the hour stays. You may delete the folder at any time;
only what was left with `leave` cannot be made again from the walk.

## From the catalog's model to a local one

1. `house_model` names the newest version, such as HM-1. `house_download` with that code gives
   `house.glb`. `catalog_get` with it names its files in `attrs.source`, and `house_download`
   with that gives their zip.
2. ```bash
   $PY -I $SKILL/scripts/model/source.py unpack source.zip HOUSE
   $PY -I $SKILL/scripts/model/build.py HOUSE        # writes house.glb and house.json
   ```

3. A fit takes the measurements on record as `HOUSE/readings.jsonl`. The zip has those of
   the last fit. Add newer ones as `readings.csv` ([new-house.md](new-house.md), "Readings"),
   or let `house_build` with `fit` take them from the catalog.

[model.md](model.md) has the order of the work.

## Draw a draft yourself

`house_draw` answers with a command, `draw_here`. Run it as it is, in the background if you
can: a drawing takes a minute or two. It starts a Chrome of its own that nobody sees, and
sends the pictures to the draft. Then call `house_draw` with the draft. The command works
once, for 15 minutes; `house_draw` with the draft alone gives a new one.

A computer that has Chrome and no network can do the drawing: `draw.py --pack ZIP --draft
DRAFT --to FILE` draws from a zip that another one fetched, and writes what that one is to
send. It reads no key.

## Back to the catalog

- A change of the model: `house_build` with the edits, as a try first.
- A model that you built: `house_upload`, first its files, then the model
  ([model.md](model.md), "The files it was made from").
- A photo or paper: `house_upload`. It needs a shell with curl and nothing else. Without a
  shell, or for a file on the user's phone, `house_upload_link` gives them a page to add it on.
- What a walk shows: `catalog_apply`, with `mark` for a mark of the walk.

## If curl does not reach the host

Your shell may be limited to certain hosts. Tell the user which one to allow. The user can also
open the file on its page in the catalog, and download the toolkit under Agents, "Skill".

Only `house_upload`, `house_download` and `house_draw` answer with a key. It takes or gives one file,
or one drawing, once.
