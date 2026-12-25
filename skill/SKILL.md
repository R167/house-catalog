---
name: house-capture
description: This skill should be used when the user asks to "process the walk", "I sent a capture", "do a LiDAR walk of this room", "here are my laser readings", "I marked up the floor plan", "give me a plan I can write on", "what should I measure", "fix the walls in the house model", "make a model of my house", "this looks wrong in the 3D view", or when a capture with the tag `new-capture` or an open 3D feedback shows up. Covers turning the owner's walks, photos, laser readings and remarks into a checked house model and catalog records, and how to split that work between agents.
---

# House capture: from walks and readings to a checked model

The owner walks rooms with a phone, measures with a laser and says what is
there. The work is to turn that into catalog records and a 3D model that agree
with the house, with as little of the owner's time as possible.

| Fact | Where it is kept |
|---|---|
| How facts are recorded, and the fields of each type | the instructions of the House Catalog connector, and `catalog_types` |
| What a capture zip holds | [references/capture-format.md](references/capture-format.md) |
| How a house model is described and built | [references/building.md](references/building.md) |
| One house: its description, readings and scans | a folder of its own outside git, `HOUSE` in the commands |
| How to do the work, and what goes wrong | here |

House data never goes in git: no address, plan, size, photo, record code or
name of a person. Examples in this skill are made up. Keep it that way.

## What does the work

**The House Catalog connector does most of it**, with nothing to install: records,
photos and marks of a walk, measuring in a photo, building the model and
drawing it. Its tools begin with `catalog_` and `house_`.

**The toolkit does the rest, on your computer.** It is this skill with its scripts
and an example house. Get it when you

- look at the depth of a whole walk, or make one cloud of it
- take the walls and openings out of a walk
- need frames of a walk's video
- run a workflow: its scripts are in there
- compare a scan with the model
- draw a plan to write on, or ask for a measurement with a picture
- build or fit a model locally

Call `house_download` with `file` "house-capture": it answers with one curl
command. The toolkit needs a shell, Python 3.11 to 3.15, ffmpeg and a C compiler.
[references/local.md](references/local.md) has the setup, how a script gets its
walk or model, and what goes back through the connector. If there is a `scripts/`
folder beside this file, you have the toolkit already.

In the catalog's own repository, its `CLAUDE.md` says what is done differently there.

## Read the part you need

- [references/local.md](references/local.md): the toolkit, and files to and from your computer.
- [references/new-house.md](references/new-house.md): a house that has no model yet, from its captures and readings to the first one in the catalog.
- [references/walks.md](references/walks.md): processing one capture, from the zip to the report. Every walk agent reads it.
- [references/laser.md](references/laser.md): a marked-up plan, transcription, chains, what a fit goes by.
- [references/building.md](references/building.md): the description of a house, and the tools that build, check, draw and compare its model.
- [references/model.md](references/model.md): changing walls, openings and built-ins without breaking what hangs on them.
- [references/looking.md](references/looking.md): comparing what is drawn with the photo, and answering 3D feedback.
- [references/asking.md](references/asking.md): what to ask, how, and what to record without asking.
- [references/showing.md](references/showing.md): what a thing's panel in the app leads with, and what it leaves out.
- [references/capture-format.md](references/capture-format.md): what the file of a walk holds.
- `references/shapes.md`: the language that draws a kind of thing. `house_guide` has it as the page `shapes`.

## Run it as a workflow

**Recording the marks of a walk is one agent's job**, also for a whole walk: it makes the rooms, records,
links things across rooms and closes the walk. Use `record-walk.js` instead when the walls should be measured
at the same time, as for a new house. Split the recording into `parts` only for several walks or well over
150 marks. That limit is a judgment, not measured. In a trial with about 90 marks, recording only, one agent
did as well as five, sooner and with fewer tokens.

**Call Claude Code's Workflow tool for a walk that has to be measured, a new house, a check of a whole
house, or a round of many remarks**, about ten or more or from several rooms. This skill asks for it, and
that is the opt-in that the tool wants, so do not ask the user again. Tell them in one line what starts and
about how many agents it takes.

**Not for** one remark, one question, one record, one photo, or a few remarks on one room. Do those
yourself or with one agent.

| Script in `scripts/workflows/` | What it does | Agents, for one walk and a house in 3 parts |
|---|---|---|
| `record-walk.js` | measures the walks and draws the plan of the walls, and beside that records the marks | 2 |
| `build-model.js` | builds or changes the model, then runs `look-and-fix.js`, which puts everything in its place first and looks at each part as soon as it is placed | 7 to 21 |
| `look-and-fix.js` | compares a house that is drawn already with its photos, fixes it, and looks again at what changed | 3 to 17 |

At most 8 work at once. In the runs so far, one agent used about 250,000 tokens, and one step of a script
took 15 to 40 minutes.

1. **Make the parts** for `build-model.js` and `look-and-fix.js`, whose work divides by rooms. Look at the walk's
   sheet and marks yourself. A part is some rooms beside each other with 20 to 35 marks, 8 parts at most. A small
   room goes with its neighbor and gets no agent of its own. A kitchen, or another room with much built in, is a
   part of its own: the slowest part decides how long the step takes. `record-walk.js` takes no parts, except as said above.
2. **Start it** with the full path of the script and the args as an object, not as a string:
   `Workflow({scriptPath: "/home/you/.claude/skills/house-capture/scripts/workflows/record-walk.js", args: {site: "ST-90", ...}})`.
   The top of each script has an example of its args. `heavy` says how slow commands are run here, `notes` what else
   holds for this house. `files` is a folder outside git, the same for all scripts.
   `look-and-fix.js` also works without `walks`, for a house that was drawn from photos.
3. **After `record-walk.js`, compare `plan/plan.png` in that folder with the photos yourself**, room by room. A wall
   that is wrong there spoils all that is built on it. Say in `changes` what has to be different, then start `build-model.js`.
   With new laser readings, transcribe and record them before that.
4. **Leave the model alone while a script runs.** It has one writer at a time.
5. **Read the result, and open its pictures**, before you tell the user that something is done. `left` has what is not
   fixed, with the reason; `notLooked` the parts that nobody compared. Send what has `by` "code" with `feedback_send`.
   Collect the `questions`, and drop those that another agent answered.

A run that stopped goes on with `resumeFromRunId` and the same args. For work that fits no script, change a copy of one.

**To try `record-walk.js` out**, give it `dry` with a folder that has the walks as zips, such as `CP-90.zip`, and a new
folder as `files`. Tries that run at once also need different `site` names. It then uses no catalog, and writes what it would record to `records/` in `files`.

**Without the Workflow tool**, do the same steps in the same order with subagents, and take the prompts in the
scripts as their briefs. Without subagents, do them alone. In both cases compare the plan with the photos before
you build, and look again at what a fix changed.

## Order of work

1. **See what is there.** Captures tagged `new-capture`, open feedback, the
   newest model, and the readings already taken. Read the live catalog, not
   an old export: a plan drawn from a stale copy shows doors that were
   corrected long ago.
2. **Record and measure the walks** (`record-walk.js`). Confirm the room from the photos, never from the
   capture's name.
3. **Transcribe the readings**, twice and blind (`references/laser.md`).
4. **Fit the walls** from readings, scans and the old plan (`house_build` with `fit`, or
   `scripts/model/fit.py`). This is one job with one owner, and everything that has a position waits for it.
   Then ask the scans what no surface of the model explains: niches, headers,
   steps in a wall (`references/walks.md`, "Find what the wall fit misses").
5. **Check the built model** against every reading, then draw old and new over
   each other and look.
6. **Work out what moves** in the catalog, as dry runs.
7. **Review, then go live**: model first, records in the same sitting, then
   positions, outlines and tile that waited.
8. **Look at each room** beside its photos (`look-and-fix.js`). A room that checks out in numbers
   can still look wrong.
9. **Close the loop**: check that each walk has a plain name and no longer the tag
   `new-capture`, answer feedback with a picture, tell the owner what changed and what only
   they can answer.

**A slow command in the foreground holds up every quick call sent after it.** Run slow ones in the
background. Make the video frames early, in one call with all the seconds that you may want
(`roomcapture.py frames S OUT 12 40-60/2 --sheet`): one call is cheaper than several, and you do not wait again later.

Ship finished work without asking. Ask before what `references/asking.md` lists.

## What to trust

For where a wall stands, best first:

1. A laser reading.
2. A scan, for distances within one walk.
3. A printed size on a sales (MLS) floor plan.
4. A permit drawing. It shows what was planned.
5. A position solved from one listing photo.

- 3 over 4 is what one house showed: wherever the two differed, the sales plan
  was nearer to the scans. Check it again for another house.
- A scan's distances within a walk are good to 1 or 2 cm once drift is taken
  out. Its place in the house is good to 2 or 3 in, because that hangs on the
  alignment. Say which of the two a number is.
- The scan fit and the laser fit stay independent: whoever fits a scan is told
  not to use the readings. Then agreement proves something.
- For outlets, switches and lights that were placed by hand on a plan, the
  scan wins.
- An old house is not square. Two readings of one room that differ by a few
  centimeters may both be right.

## Parallel work

The owner expects everything that can run at once to run at once. The workflows do that for walks and rooms.
For the rest:

**Start slow work in the background, and go on.** `start`, `fuse`, `depth`, `walls`, `missed.py align` and `find`,
a build and a drawing take from 20 seconds to some minutes each, longer for a long walk.

- Start them first, one background command for each walk, all in one turn. Do not put a quick
  command behind a slow one in the same call.
- Meanwhile do what does not need their result: the marks, what was said, the photos,
  the records, open remarks.
- Send calls that do not need each other's answer in one turn: downloads, photo sheets,
  searches.
- Run a slow step once and keep its files. Several agents on one walk share them:
  [references/local.md](references/local.md), "Agents on one walk".

**Beside a workflow** can run the two blind transcriptions of readings, and work on drawing code or the capture app.

**What waits for the final walls**: positions, room outlines, tile outlines, and built-ins against a wall that may
move. Until then keep a position as distances from named wall faces plus a height over the floor. Those stay true
whatever the walls do.

**One owner per record.** Two agents that see the same room from two captures will both create its
floor tile. So one room is in one part, with all its captures. A single photo taken within minutes of a walk
usually belongs to that room.

## Traps

| Trap | What to do |
|---|---|
| "There is no door there" is read as "there is no opening" | Check record, source, photos and any reading that passes through, then change only the door. See `references/asking.md`. |
| A capture's name says one room, its photos show another | The photos win. Report it; the named room still needs a walk. |
| A big residual is spread over the neighbors | A miss over 1 cm is a wall that is crooked, misplaced or assigned to the wrong reading. Find it. |
| A part is called a guess, and a walk has depth on it | Look at the depth of every walk that passes there, the unsure depth too. See `references/walks.md`, "The depth of one place". |
| A scan mesh is put into the model to show a tank, a stair or furniture | A scan, its point cloud and the phone's own mesh are for measuring where things are and how big. They never go into a model as geometry: draw each thing as a modelled shape. A new model keeps every part that a record names. Look at the pictures (`house_draw`) before saving. See `references/model.md`, "Change". |
| The solver's residuals are small, so the model is right | Measure the built geometry. Code between solver and mesh can move a wall. |
| The walls move and the outlets stay | List all that hangs on a moved wall, and move it along, in both directions. `catalog_review` with `moved` lists what was missed. |
| Each correction becomes its own model version | Collect wall corrections into one rebuild. |
| A refused action is tried another way | Stop, and ask once in plain words. |
| A room built from one listing photo looks off | More tuning does not fix it. Ask for a walk of that room. |

## Scripts

They come with the toolkit. In the commands of all pages, `$SKILL` is the folder of
this skill and `$PY` the Python of its environment ([references/local.md](references/local.md)).
Output shows the inside of a house, so write it to a folder outside git.

- `scripts/plan.py`: a clean plan of each level as PNG, to write on. With
  `--ask` it draws one red line with "? m" and crops to it, which is how to ask
  for a measurement. Needs `rsvg-convert`.

  ```bash
  $PY -I $SKILL/scripts/plan.py HOUSE/house.json OUTDIR [--level main] [--ask X0,Y0,X1,Y1]
  ```

- `scripts/workflows/`: the three scripts of "Run it as a workflow".

- `scripts/model/`: `build.py` makes the house model from its description,
  `fit.py` moves its walls to the laser readings, `check.py` checks it, `look.py`
  draws it, `compare.py` lists what a change changed, `layer.py` changes the layers of equipment and
  furniture, `join.py` joins the work of several agents, `source.py` packs the files a model was
  made from for the catalog, and unpacks them (`references/model.md`). `references/building.md` and
  `references/new-house.md` have the commands; `example/` is a house to
  try them on.

- `scripts/capture/roomcapture.py`: reads a capture zip. `start` comes first: it prints
  all speech and the marks, and makes a sheet of the photos and
  the walls ([references/walks.md](references/walks.md), "Start here"). Then `ask` takes many questions in one call: the point behind a
  pixel, the size of a thing in a box, one point in several photos, parts of photos, the model over a photo, where the camera
  was, who shows a place, pictures out of the video. Others say what the depth holds, and make one cloud and the walls. All in feet of the house
  once the walk is placed. `--help` lists them, `COMMAND --help` says more.

- `scripts/missed.py`: places a walk in the house, also one that slid on its way, with a model or without (`align`), or several beside each other without a model (`join`), says where a surface
  is in it (`face`) and how far the model's walls are off (`faces`), lists what the
  clouds of all walks show and neither the model nor a record draws (`find`), and
  draws a slice of a cloud, over the model or alone (`cut`). `--help` works for each.

To wait for a new walk, a remark or a reading, use the tool `house_wait`.

## Not here yet

- **Automatic photos.** `TODO(house-capture-video)`: walks have video and depth
  from start to end, and the scripts use both. Settle from real walks whether the
  automatic photos are still worth taking.
