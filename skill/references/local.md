# Working on your own computer

You need this page to get a file from the catalog, to send one to it, or to run the
scripts of this skill. Everything else works through the House Catalog connector alone.

## What needs the toolkit

The toolkit is this skill as a folder: its pages, its scripts and an example house.

| To do | Script | What the connector does without it |
|---|---|---|
| Look through a whole walk: speech, photos on one sheet, what its depth covers, its walls | `capture/roomcapture.py start` | `house_measure`: sizes and heights in one photo |
| Take the walls, openings and heights out of a walk, make one cloud of its depth | `capture/roomcapture.py walls`, `fuse` | |
| Take frames out of a walk's video | `capture/roomcapture.py frames` | `house_look`: the photos |
| Place a walk or one photo in the house, by the model, another walk or walls that are known; put a walk right that slid | `missed.py align`, with `--drift` | |
| Measure in house feet: on a known wall, one point in several photos, a box | `capture/roomcapture.py point`, `box`, `quad` with `--place` | `house_measure`: in one photo |
| See the model over a photo, and what of it is behind many pixels | `capture/roomcapture.py over`, `point --each --model` | `house_draw`: the model alone |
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

   One more package is optional. It makes the point cloud of a walk about four times faster and in a
   third of the memory. If this fails, go on without it: the scripts then do the same in Python.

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
   gives the curl command for its zip. The scripts read the zip as it is.
2. ```bash
   $PY -I $SKILL/scripts/capture/roomcapture.py start CP-3.zip cp-3
   ```

   [walks.md](walks.md), "Start here", says what it makes. Its other commands are for a closer look.
   [walks.md](walks.md) and [new-house.md](new-house.md) say how far to trust each.

### How long it takes

Measured on an Apple M1 Max that was busy with other work (in a Linux container with 4 processors, `start` takes about
40 s for each minute of the walk too):

| Command | For each minute of the walk | A walk of 4 min 20 s |
|---|---|---|
| `start` | 40 s; speech and marks at once | 2 min 40 s |
| `walls` | 35 s | 2 min 45 s |
| `fuse` | 30 s, and a second when it was made before | 2 min |
| `depth` | 15 s | 1 min 5 s |
| `sees` | 1 s | 4 s |
| all others | | a second or few |

Run these four in the background and go on. Several walks at once work, each in a process of its own.
Whatever the length of the walk, `start` with all that it runs takes about 4 GB of memory at most: the cells of
the walk are written to disk as it goes, and then worked on square by square. It goes by what there is free, also
under the limit of a container. On Linux with processors and memory to spare, `fuse` works on stretches and squares
side by side. When too many of these commands are at work for the memory, the next one says that it waits.

`walls` and `fuse` make one cloud of the walk. It is kept in `CAPTURE.cache` beside the zip, for
every later command; that folder may be deleted. A changed zip gets a new cloud. `depth` has a coarser cloud
of its own, with what the phone was not sure of, and takes its axes from the first: run alone, it makes that too.

`start` makes the photos and the walls at the same time, then the depth, and says what it is at while it works;
with little memory or one processor, one after the other.

`scripts/capture/synth.py OUT/2030-01-01_100000-walk` makes the walk of a house that does
not exist, to try them on.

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
