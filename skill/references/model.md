# Changing the house model

The model is built from data: rooms, openings and stairs with their numbers,
each with how sure it is and why. Change the data and rebuild. Never edit the
mesh. The description and the commands are in [building.md](building.md); the
check of a save and the versions are in the descriptions of `house_build` and `house_model`.

Only one agent changes the model at a time. For several at once, see "Several agents on one model".

## With the connector

This is the usual way. `house_model` finds the place in `house.toml`. `house_build`
takes small edits of it, or `fit` after new readings, and says which parts changed,
what disagrees with a measurement and what stays behind. `house_draw` with the try
shows it. Nothing is saved before `save`.

## The commands

The same on your computer, with the toolkit ([local.md](local.md)). `HOUSE` is the
folder of the house, `OUT` another one for what is not live yet.

```bash
M=$SKILL/scripts/model
# edit HOUSE/house.toml; put new readings in HOUSE/readings.jsonl
$PY -I $M/fit.py HOUSE HOUSE/readings.jsonl --dry                      # only after new readings: what would move
$PY -I $M/fit.py HOUSE HOUSE/readings.jsonl                            # the same, kept in HOUSE/fitted.json
$PY -I $M/build.py HOUSE --out OUT
$PY -I $M/check.py OUT/house.glb OUT/house.json                        # ok, four times
$PY -I $M/fit.py HOUSE HOUSE/readings.jsonl --built OUT/house.glb      # every reading agrees
$PY -I $M/compare.py HOUSE/house.glb OUT/house.glb                     # only what you meant to change
$PY -I $M/look.py OUT/house.glb OUT/pictures
```

`look.py`, `--list` and `compare.py` also take the layers of equipment and furniture that the catalog keeps beside the model.

To see what the model has in a place, as text and in house feet. The options go together:

```bash
$PY -I $M/look.py OUT/house.glb --list --room main-hall                # outline, ceiling, openings, and the parts that stand in it
$PY -I $M/look.py OUT/house.glb --list --in=-1,4,0,6,0,8 --name '^walls_'   # X0,X1,Y0,Y1,Z0,Z1
```

To try a change without touching `HOUSE`: build, check and comparison in one command.

```bash
echo '[{"file": "house.toml", "old": "KN = 12.5 ", "new": "KN = 13.0 "}]' > edits.json     # the edits of house_build
$PY -I $M/build.py HOUSE --edits edits.json --out OUT                  # OUT is new or empty
```

`old` has to be in exactly one place of the file, or nothing is written. `OUT` then
holds the changed files and their model. To keep the change, copy the edited file to `HOUSE`.

## The layers of equipment and furniture

They are models of their own, with `attrs.layer` `built_ins` or `furnishings`, and no `house.toml` describes them.
`layer.py` changes one: it drops, moves or adds parts, and takes loose pieces out of a part.

```bash
$PY -I $M/layer.py furniture.glb edits.toml --out NEW.glb              # the top of layer.py says what edits.toml holds
$PY -I $M/look.py OUT/house.glb room.png --with NEW.glb --from 1,2,5 --to 9,9,3   # the house and the layer in one picture
```

It ends with the parts that are gone and new. A record that names a gone one in `geom.model_node`
has to point at another.

## Several agents on one model

Give each agent a part of the house, a folder of its own, and the same `HOUSE`, which nobody changes.
Agree first on who has which corners of an outline that they share. Each writes into its folder
`parts.toml`, `edits.json`, `runs.json` and `layers.toml`, those that it needs; the top of
`join.py` says what they hold. An agent can join its own folder alone, to look at its work.

```bash
$PY -I $M/join.py HOUSE west/ east/ --layer furniture=furniture.glb --out OUT
```

If two of them changed the same thing, it names both and writes nothing. At the end it lists the
parts that are gone, new, or in another layer. A part goes from a layer into the house in one
join: drop it in `layers.toml`, and describe it under the same name in `parts.toml`. To keep the
result, copy `OUT/house.toml` to `HOUSE`.

## What is live

`HOUSE/house.glb` and `house.json` are always what is live: copy the two from
`OUT` when the upload is done, and not before.

## Before

1. Copy `house.toml`, its `more` file, `fit.toml` and `fitted.json` to
   `backup-before-<what>-<date>/` in the same folder.
2. Check that the source agrees with the catalog. A source that was not updated
   after a correction brings the old mistake back on the next build.
3. Collect what else is waiting to change in the walls, and build once.

## Change

- Give each wall face one named number, and let rooms, openings, stairs and
  fixtures refer to it. Then a wall cannot move on one side only.
- Write the reason next to each number: reading, scan or plan. Mark what nothing
  measured.
- An opening keeps its measured width and moves with its wall. Its middle comes
  from a scan, unless a reading gives it.
- Where the trim of an opening gets narrower, make the baseboards beside it reach it.
- What sits on a door's leaf (a handle, a push plate, a kick plate, a sign, the
  bars of a glass door) may be a part of its own: the 3D view finds it by its
  shape, on the shut leaf and within its outline, moves it with the door, and
  draws no second handle from the record. Model it on the leaf, as a closed solid
  that nothing welds to the wall or the casing, and it needs no record.
- A scan, its point cloud and the phone's own mesh are for measuring where
  things are and how big. They never go into a model as geometry: a raw scan
  mesh is torn, see-through and full of loose scraps. Draw each thing as a
  modelled shape (`[[part]]`, `[[stair]]`), and furniture from its record.
- A new model keeps every part that a record names in `geom.model_node`, under
  the same name. `house_build` lists the records that would lose theirs as
  `lost_parts`, and refuses the save. Put the part back, or point the record at
  the part that now stands for it. `drop_parts` is only for a part that is gone
  from the house. A part that moves to another layer's file counts as kept when
  that layer is saved first.
- An upload (`house_upload`) is refused the same way, and also for a part that is
  an open mesh, as a scan's is; `attrs.drop_parts` and `attrs.open_meshes` are
  only for what is meant.
- Levels hang together. If a wall or a floor-to-floor height on another level
  does not agree, report it; do not move that level along.
- Rooms that were only seen from outside, such as closets, move with their walls.
  Note that their inside was not measured.

## Check what was built

1. Measure each reading in the new mesh (`fit.py --built`). Do not report what is
   left over in the fit instead.
2. Compare old and new mesh, part by part (`scripts/model/compare.py`): what moved, what is new, what is
   gone. A part that changed without a reason is a bug.
3. Draw the old and the new plan over each other and look at it.
4. Render each changed room from above and from eye level (`look.py`, or
   `house_draw` with the try), and look for gaps, walls through cabinets, doors
   in mid-air, surfaces you can see through, scraps in the air. Do this before
   the save.

## What moves with a wall

Everything that was placed by its distance from that wall: outline and tile of
the rooms on both sides, openings, outlets, switches, wall lights, built-ins,
towel racks, vents, furniture that stands against it.

- Work it out with a script from a fresh export, and write changesets. All of
  them are dry runs until the new model is approved.
- Keep each thing's distance from the wall it is on, and its distance along it
  from the nearest corner that was measured.
- What is `checked` stays as it is unless the owner says that it moved. List it
  if it no longer fits.
- What sits on no wall of its room, or more than a few inches off one, goes on a
  list of doubts. Do not snap it to the nearest wall.
- List what was looked at and left, so the reviewer can see that nothing was
  missed.
- The catalog finds what stayed behind, also along its wall, where it is easiest
  to miss: the reply to the write that moved a wall has it as `moved`, and
  `catalog_review` with `moved` lists it. Each row has how far, and `to`, where the thing would be
  had it moved along. For a thing on that wall `to` is usually right. For one that follows an
  opening or a cabinet (`by` or `also` names it) it was wrong in 3 of 4 cases: look at a photo first. Correct it, or where it is right as it is (a photo or a
  reading shows it) set its `geom.fits` to the row's `changeset`. Never set
  `geom.fits` just to empty the list.

## Going live

The main session looks at the plan over the old one and at the renders, then:

1. Read what the try of `house_build` says about the measurements. An upload runs
   the same check. Do not skip it just to get a model through.
2. Upload the model with the files it was made from (below), save the records, and
   look at the live page at once. Between the two, things hang off their walls.
3. Save the positions and outlines that waited. Then `catalog_review` with
   `moved`: what it still lists from these walls was missed, or is a question for the owner.
4. Draw every changed room again and look.

Fix forward. The backup is for comparing, and for a build that is unusable.

## The files it was made from

The catalog keeps them with the model, so that anybody who may see the model can
build it again and go on from there.

```bash
$PY -I $M/source.py pack HOUSE OUT/source.zip --glb OUT/house.glb   # stops if HOUSE does not build exactly that model
```

It takes what the build reads (`house.toml`, the `more` file that it names,
`fitted.json`), `fit.toml` and `readings.*`. `--also FILE` adds another file of
the folder. `MADE.json` in the zip has the checksum of the model and the versions
of the skill and the libraries. Look at the list that it prints: all of it is
for everybody who may see the house.

`house_build` makes and keeps them by itself. It may cut a part into other triangles
than your computer does, so go by `compare.py` and not by the checksum.

To send a model that you built, use `house_upload` twice: the zip as `model_source`,
then the model as `house_model` with the code of the zip in `attrs.source`. A model
that is there already gets its files with `catalog_apply` and
`{"op": "update", "id": "HM-1", "set": {"attrs.source": "MF-1"}}`.

To build one again, `catalog_get` of the model names its files in
`attrs.source`, and `house_download` with that code gives the zip:

```bash
$PY -I $M/source.py unpack source.zip NEW_FOLDER   # runs nothing, and refuses what would land outside
$PY -I $M/build.py NEW_FOLDER
shasum -a 256 NEW_FOLDER/house.glb                     # glb_sha256 in NEW_FOLDER/MADE.json
```

The build only reads the files and runs nothing in the folder. Where the checksum differs, the skill or a library has another version
than `MADE.json` says: use that one, or go by `compare.py` with the model in the
catalog.
