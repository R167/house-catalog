# The first model of a house

This starts where the captures and the laser readings of a house are in the
catalog. It ends with a model in the catalog that agrees with the readings. It
needs no listing photos, permits or old plans; where there are some, they are
one more source for step 2.

In Claude Code, `record-walk.js` and then `build-model.js` run these steps with several agents: [SKILL.md](../SKILL.md),
"Run it as a workflow".

It needs the toolkit: [local.md](local.md) has the setup and how a walk gets to your
computer. The tools are in `scripts/model/` and read files. Keep a folder for the
house, outside git:

    HOUSE/house.toml       the description
    HOUSE/readings.jsonl   measurements as catalog records (step 3, "Readings")
    HOUSE/readings.csv     readings that are not records yet
    HOUSE/fit.toml         what the fit should know besides
    HOUSE/fitted.json      what the fit found; never edit it

`example/` is such a folder, of a house that does not exist. Run the commands
below on a copy of it first.

## 1. See what there is

- List the floors and rooms by going through every capture: which rooms it saw,
  which walls, doors and windows, and the height of each ceiling. What no capture
  shows goes on a list for the owner.
- Read the records of type `measurement` and of type `floor` (`catalog_search` with
  `type`, then `catalog_get`). Where the readings
  are a drawing or a list instead, transcribe them as in [laser.md](laser.md).
- The owner may have corrected a capture. What a person said or corrected wins
  over what was seen in a scan.

## 2. Write the description

A rough one is right to begin with: the fit moves walls by some inches, but it
does not find a wall that is missing.

1. Choose the frame (building.md, "The frame"). If nothing says where the outside
   of the house is, take an inside corner of the largest room instead, and put the
   outside at a wall's thickness from the rooms.
2. Name the two faces of every wall under `[faces]`, with numbers from the scans.
   A wall that goes up through two floors has one name on both:
   `uHW = "HW"`.
3. Rooms first, then doors, windows and stairs. Build, check and look after each
   level, not at the end.
4. Join the levels by what passes through them: the stairs, a chimney, the outer
   walls. Floor to floor is risers times their height; measure it with the laser
   in the stairwell.

Give each opening its measured width, and its place as a distance from the face
of a wall, such as `["LE + .5", 4]`. Then it moves along with that wall.

### Sizes out of a capture

```bash
R=$SKILL/scripts/capture/roomcapture.py        # $SKILL and $PY: local.md
$PY -I $R walls CAPTURE.zip OUT                              # before there is a description; start does it too
$PY -I $R walls CAPTURE.zip OUT --house HOUSE --room SLUG    # when the room is in it
```

It lists the wall faces, the doors and windows, and the heights of floor and
ceiling, in feet, and draws them in `OUT/walls.png`. Look at that picture beside
the photos before you use a number: a cupboard front or an open door is a flat
upright face too. One that stands close before a wall and ends lower is marked `STANDS CLOSE BEFORE`.
Others get a line like a wall.

A wall that runs along neither axis is listed as `s1`, `s2` with `askew:`, and stands under `slanted` in `walls.json`: its line on the
plan from its left end as the walk saw it, the way it looks, its length. The openings in it count along that line, from the left end.

A floor that is not level is marked `THIS FLOOR IS NOT LEVEL`: [walks.md](walks.md), "A floor that is not level".

- **`WALLS LIE DOUBLE`** at the end means that the phone lost its way on a long walk. Take nothing from the list. Run the
  commands that it prints, and go on with the walls that come out then: [walks.md](walks.md), "A long walk slides away".
- **First run, no house yet.** The frame is the capture's own, and x and y can be
  swapped or turned against the house. Take lengths from it, not places.
- **Second run.** Give it the description and the room where most of the photos
  were taken. It looks for the place where the faces fit the walls, so these must
  be right to about half a foot. `NOT CERTAIN` means that another way to lay it
  fits nearly as well: the room is wrong, or it is nearly square and little was
  seen. Compare the picture with the plan, and pick another way with `--turn`.
  `UNSURE ALONG` means that one wall alone holds it that way, or that its walls disagree.
- **Into the fit.** `OUT/distances.toml` has `[[distance]]` rows with the names of
  your faces. Copy those that are right into `HOUSE/fit.toml` (step 3). A laser
  reading across the same two walls counts for more.

How good it is: in a walk of one room, wall to wall, within about an inch of the
laser. In a walk through several rooms or over stairs, up to 2 or 3 in. The depth
of a phone reads about 0.6% short across a room, and the rows have that added.
Openings are within 2 to 3 in: take a tape or a laser to a door or window whose
size matters. Doors that stand open, and walls behind furniture, are often
missed. What it does not list is not proven absent.

While there are no readings at all, run `fit.py HOUSE` with these distances alone.
Where a room has no reading, ask for one across it in both directions.

What is only supposed has `conf = "assumed"` and goes on the list for the owner.

## 3. Fit the walls to the readings

```bash
M=$SKILL/scripts/model
$PY -I $M/fit.py HOUSE HOUSE/readings.jsonl HOUSE/readings.csv   # writes HOUSE/fitted.json; --dry only prints
$PY -I $M/build.py HOUSE
$PY -I $M/check.py HOUSE/house.glb HOUSE/house.json
$PY -I $M/fit.py HOUSE HOUSE/readings.jsonl HOUSE/readings.csv --built HOUSE/house.glb
```

Every face whose value is a plain number may move. A face that is an expression
follows the others. The rest of the house hangs on the faces and moves with them.
`build.py` uses `fitted.json` by itself. The numbers in `house.toml` stay as
they were before the fit.

### Readings

| File | What is in it |
|---|---|
| `.json`, `.jsonl` | The catalog's records, as a list, as `{"items": [...]}`, or one on each line. Of a `measurement` it uses `attrs.from_line` and `to_line`: the two walls as `x1 y1 x2 y2` in feet, `from_at`: inches along the first, and `distance` in inches. Of a pair that was measured again, the newest counts. The `floor` records say which level each belongs to, by `geom.model_node` = `level_NAME`. |
| `.csv` | `id,from,to,distance,unit,approx`: `from` and `to` are names of faces, the unit is m, cm, mm, in or ft, and `approx` is `yes` for a number that the owner marked as about |
| `.json` | a transcription as in laser.md: `id`, `from`, `to`, `written_m`, `approx` |

### What else it knows

Walls keep the thickness that the description gives them, within half an inch.
The outside of the house stays where it is, and all outer walls may be thicker
or thinner by one amount. Every face would rather stay where it was, within 2 or
3 in. All this gives way to a reading, which counts as 3 mm, or 10 mm for one
marked as about.

`fit.toml` adds to it. All of it may be left out:

```toml
hold = ["W", "S"]          # faces that stay: where nothing says where the outside is, one of each direction
wall_give = 0.04           # ft, how much an inside wall may differ from the described thickness
outside_give = 0.08        # ft, how much all outer walls together may
plan_give = 0.2            # ft, how far from the truth the numbers in house.toml usually are
give = {KN = 0.5}          # the same for one face that is hardly known

[[distance]]               # from a scan, or two faces that are one straight wall: feet = 0
from = "uCN"
to = "uHS"
feet = 0.4
give_in = 0.5
why = "thickness of the closet's wall at its door, scan"

[reading.MS-4]             # ended on another face than its line says; or skip = "why", or give_mm = 15
from = "W"
to = "HE"
```

Give a scan's distances within one walk, not its places in the house.

### Read what it prints

1. **The mapping.** Each reading says which two faces it was taken for. Go
   through all of them: a right number between the wrong walls bends the house.
2. **NOT USED**, with the reason. Heights and readings to things are never used:
   put a height in `house.toml` yourself.
3. **LOOK AT**: a reading that the others contradict, with the length that they
   expect. The first is the likeliest to be wrong. Find out why before you change
   anything: laser.md, "Fit", has the usual reasons. A wall that is missing or in
   the wrong place in the description looks the same.
4. **A slip would not show**: nothing else says how long this is to better than an
   inch. Ask for a second reading there if it matters.
5. **Each reading beside what all else says of it**: the middle and the worst difference when a reading is left
   out and the rest of the fit has to say its length. This is how well the walls predict a length that nobody measured.
6. **On no reading**: the face is where the description has it.

Then the built model has to agree with every reading within 1/4 in, which is also
what the catalog asks. One that cannot be measured in it has no wall there at any
height: look whether the description lacks one.

## 4. Show it to the owner, and ask

- `scripts/plan.py` draws each level from `house.json`. With `--ask` it asks for
  one distance. The faces to ask for are those on no reading that other things
  hang on.
- Open the pictures of `look.py`, and compare each room with its photos
  ([looking.md](looking.md)).
- New readings go into the files, and everything in step 3 runs again. It always
  starts from `house.toml`, so the order does not matter.

## 5. Into the catalog

1. The house is a place with its floors and rooms. Each floor has `geom.level` and
   `geom.model_node` (`level_main`), each room `geom.model_node`
   (`room_main-hall`) and its `geom.outline` from `house.json`. Doors and windows
   have theirs too.
2. Pack the files that the model was made from, and send them and `house.glb` with
   `house_upload` ([model.md](model.md), "The files it was made from"). The upload
   checks the model against the measurements on record.
3. Save the readings that were in a table as records of type `measurement`, with
   the lines of their two faces. From then on the catalog refuses a model that
   drifts from them.
4. Positions of things come after the walls.

After that, [model.md](model.md) is how the house changes.
