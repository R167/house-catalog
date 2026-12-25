# Building a house model

`house_build` changes and builds a model on the server, with nothing to install, and
`house_model` reads its files. What stands in those files is below, and so are the
commands that do the same on your computer, with the toolkit ([local.md](local.md)).

`scripts/model/` makes `house.glb` and `house.json` of any house from a
description of it: one file, `house.toml`, that holds numbers and words and no
code. `example/house.toml` of the toolkit is an invented house with two floors, a stair that
turns, sloped ceilings, a gable roof, a wing with a roof of its own, a corner window, a fireplace,
a deck, ground with steps and a drive, and a fence. Read it first: it shows the tables in
use.

```bash
M=$SKILL/scripts/model        # $SKILL and $PY: local.md
$PY -I $M/build.py HOUSE                        # HOUSE is the folder with house.toml; writes house.glb and house.json there
$PY -I $M/check.py HOUSE/house.glb HOUSE/house.json
$PY -I $M/look.py HOUSE/house.glb HOUSE/pictures
$PY -I $M/compare.py OLD.glb HOUSE/house.glb    # what a change changed, part by part
$PY -I $M/fit.py HOUSE READINGS...              # moves the walls to the laser readings: new-house.md
```

The folder of a real house stays out of git. Try the tools with
`$PY -I $M/build.py $SKILL/example --out SOME_FOLDER`.

A build that stops says in which line of `house.toml`, which table and which field the mistake is. After each build,
`check.py` must say `ok` four times. A part that is open or has wrong normals is listed
with the place: x, y, z in feet, and how large it is. The usual cause there is two solids
that cross at a very flat angle, or a sliver that a cut left. What it lists as "look at this" is for you
to judge, and the pictures are there to be opened. Magenta is the back of a face,
so a part is open or inside out. Red is two parts in one plane, which flicker in
the viewer.

## The frame

Feet, z up, right-handed: with x to the right, y goes away from you. Put the
origin at an outside corner at the finished floor of the main level, and x along
the longest wall. It never moves again, as everything that the catalog places
hangs on it.

## Numbers

A number is `4.2`, or words in quotes: `"W"`, `"W + .42"`, `"mid(LE, HW)"`,
`"min(A, B)"`, with `+ - * / ( )`.

- `[faces.LEVEL.x]` and `[faces.LEVEL.y]` give every wall face its one number: a
  face in an x table is a wall across x. Rooms, openings and stairs say the name,
  so a wall cannot move on one side only. A name is used once in the whole house.
  Say in a comment where the number is from.
- `fitted.json`, which `fit.py` writes beside `house.toml`, has the last word on a
  face. Delete it to see the house as it was described.
- `[numbers]` has all others that are used twice.

## Tables

What a table takes is checked, so a typing mistake is an error. `conf` says how
sure something is: `laser`, `scan`, `printed` (on a plan), `derived`, `photo`,
`plan`, `assumed`, `datum`. `why` says where it is from. Both go into `house.json`.

| Table | What it is |
|---|---|
| `[house]` | `name`, `slug`, `origin`, `x` and `y` in words, `north`, `outside_wall`: its thickness where no room shows it (.5), `roof_thick` (.2), `more`: a `.json` file beside `house.toml` with what else `house.json` shall hold, such as words on the sources; a list in it goes on after the build's own |
| `[[level]]` | Lowest first. `name`, `floor`, `top` of its walls, `outline` (outside faces), `under`: the underside of its floor structure, which is the `top` of the level below, `foundation`: how deep the lowest goes, `roofs` that cut its walls, `also`: other outlines that its floors may reach, as in a bay |
| `[[wing]]` | a part of a level whose walls have other heights, such as a garage: `name`, `level`, `outline`, `under`, `top` |
| `[[room]]` | `slug`, `name`, `level`, `outline` (inside faces), `ceiling`: its height over the floor, none if left out, `slope = {axis, at = [[place, height], ...]}`, `kind` (room, hall, closet, stair), `z` where its floor is not the level's, `raised`: tile over the level's floor, `material`, `floor = false`, `floor_outline`, `ceiling_outline`, `ceiling_drawn = false` where the ceiling is another part, such as joists |
| `[[hole]]` | a stairwell: `level` whose floor it is in, `outline`, `in` (structure, floor, ceiling: all three if left out; the ceiling is that of the level below) |
| `[[opening]]` | `slug`, `kind` (door, window, opening, garage-door), `level`, `line` along the middle of the wall, `z` from and to over the floor, or for a slanted head `z = [bottom, [top at the start of the line, top at its end]]` (window, opening), `thick`: how deep it cuts (.6), `rooms`: first the one whose floor runs through it, `panes` side by side in a window, `frame`: the material of a window's frame (white), `material` of a door's leaf, `corner`: the slug of the window round the corner from this one, where only a wooden post stands between the two (it is all that they leave of the wall, from sill to head, so each ends where the post begins), `leaf_out`: how far to the left of `line` a door leaf sits, for one that is not in the middle of its wall, `opens`: the one of its `rooms` into which a door opens. The closed leaf is then flush with the wall on that side, as where its hinges are; `leaf_out` goes before it. Without either the leaf is in the middle |
| `[[stair]]` | `slug`, `level`, `to`, `risers`, and for each `[[stair.flight]]` its `outline` and the front `edges` of its treads, lowest first. Up is to the right of an edge, from its first point to its second. `{first, step, count}` is a straight run. There is one tread fewer than risers. Steps outdoors, or any of uneven width, have a flight without `outline`: each tread is the four corners of its edge and the next, and the last edge is where the upper level begins. They also take `parent = "site"`, `from`, `node`, and `deep`: how far each block goes down from its tread. |
| `[[roof]]` | `slug` (`roof_...`), `outline` with its overhang, `slope`: two places with the height of its top, along `axis` y or x |
| `[[attic]]` | the walls between a flat ceiling and the roof over it: `outline`, `base`, `roofs`, `gables`: pieces with a name of their own. A level with `roofs` needs none. |
| `[[outdoor]]` | a porch, a deck, a drive: `slug`, `name`, `level`, `outline`, `z`, `thick`, or a `sheet` that falls away, with `trim = true` cut to the outline, such as a drive that gets wider. `edge = {wide, material, node, except}` is a row of bricks along its outline, but for the lines in `except`; the parts are `NODE-1` and on |
| `[[deck]]` | what carries an `[[outdoor]]`, and its rails: below |
| `[[fireplace]]` | its brick and its firebox: below |
| `[[ground]]` | the ground around the house: below |
| `[[fence]]` | posts, boards and gates: below |
| `[[part]]` | anything else that stands in the house for good: `name`, `parent`, `material`, `solid`, `less`. Without `solid` it only holds other parts. |
| `[[add]]`, `[[cut]]` | a `solid` joined `to`, or cut `from`, parts by name, such as `walls_main_interior`: a header, a low wall, a niche |
| `[outlines]` | outlines with a name |
| `[materials]` | colors, `name = [red, green, blue]` from 0 to 1, as a screen shows them (sRGB): a color picker's 128 of 255 is .5. Do not turn them into linear ones; `build.py` does. `build.py` has the usual ones. A beam or rafter in a color of bare or stained wood is drawn with a grain; where it is painted, a name with `painted` in it, such as `redwood_painted`, leaves that out. |

A **solid** is a list of these, joined:

| | |
|---|---|
| `{box = [x0, x1, y0, y1, z0, z1]}` | |
| `{prism = OUTLINE, z = [z0, z1]}` | either z may be `{roof = "roof_front", up = -.1}`, or `{line = [[x, y], [x, y]], z = [.0, .5]}`: a height that changes evenly along a line and goes on so past its ends, for a ramp |
| `{across = "x", outline = [[y, z], ...], span = [x0, x1]}` | a side view pushed along x, or `"y"` with `[x, z]`; `holes = [OUTLINE, ...]` in the same view |
| `{bar = [[x, y], [x, y]], wide = .4, z = [z0, z1]}` | a slanted wall, a rail |
| `{hull = [[x, y, z], ...]}` | a hood, a hipped roof |
| `{sheet = {x, y, z, thick}}` | heights over a grid, `z[row of y][column of x]`; with `bottom` in place of `thick` it is ground, and with a negative `thick` a ceiling: the heights are then those of its underside |
| `{edging = OUTLINE, z, high, out}` | crown molding around a room |
| `{openings = "main"}` | the doors and windows of a level, for `less` |
| `{part = "feature_shelf"}` | a wall, or a part that stands before this one in `house.toml`, such as a stud that the laths in `less` go round |

Any of them also takes `under = ["roof_front"]`: it is cut off below that roof,
`repeat = {step = [x, y, z], count = 15}`: laths, joists, and `only = [SOLIDS]`:
what of it, repeated or not, lies in these. The outline of `across` may have a name.
The openings are out of the walls when parts are made, what `[[cut]]` takes is not yet. An
**outline** is points, `"room SLUG"`, `"rooms LEVEL"`, `"level LEVEL"`, a name
from `[outlines]`, or `{of = OUTLINE, grow = .1, also = [...], only = [...],
minus = [...]}`.

## Stairs with all their parts

Without more, a stair is one solid, two risers deep, which may have `boards`. With `tread = {thick, nose}`
it has treads that stand out over their risers, and an underside that climbs
along, also where the stairs turn. Each flight needs its `outline`.

| | |
|---|---|
| `tread` | `thick`, `nose`: how far it stands out, `risers`: their material, `round`: how far its edges are rounded off, `molding = {high, back}`: a strip under its nose, and how far that is behind the edge |
| `free`, `over` | of a flight: the line along which its treads end in the air, such as the open side or the cut corners of a wide lowest tread. They are rounded there too, and a riser closes that side. What is under them ends `over` behind that line, or as far as `nose`. A wide step goes on beside the next flight where its `outline` does. |
| `under` | how far the underside is below the slope through the edges of the treads (1) |
| `boards` | `lines`: the walls with a board along the steps, from one corner to the next, `high`: how far it goes over the slope, `deep`: how far down it goes from there into the steps (1.2 risers), `thick`, `bead = [high, out]`: a strip along its upper edge that stands out from it, `material`, `conf`, `node = {name, parent}` for another name than `NODE-boards` |

A board that does not follow the steps of its flight, such as a level one at a
turn, is given point by point: in place of the two corners a line is
`{line = [[x, y], [x, y]], side = "left", at = [[feet along the line, risers up], ...]}`.
`side` is where the stairs are for somebody who walks along it. A board that is level over the
seventh tread stays at 7. A third number is how high it is there, where that is
not `high`.

The edges of a turn may meet in one point. Measure each edge at both ends.

## A fireplace

`[[fireplace]]` has a `slug` and a `level`, and:

| | |
|---|---|
| `face` | the front of the brick, two points |
| `side` | where the brick is for somebody who walks from the first to the second: `right`, unless you say `left` |
| `deep` or `outline` | how far the brick goes back, or its plan, such as a corner. A facing of .05 before a wall is fine: the firebox goes on behind it. |
| `top` | its height over the floor |
| `firebox` | its plan: `[feet along the face, feet behind it]`, from one side of the opening to the other |
| `high` | the height of the opening |
| `lintel`, `cap` | how high the bricks on end are over the opening and at the top, if there are any |
| `over` | how far those at the top stand out before the face |
| `cut` | what else the firebox goes into: walls, such as `walls_main_exterior`, or parts, such as the boards of a mantel |
| `firebox_node` | `{name, parent}` of the firebox, where the catalog knows it by another name than `feature_SLUG-firebox` |

Mantel, hearth and chimney are parts of their own (`[[part]]`).

## A deck

`[[deck]]` with `of`, the slug of its `[[outdoor]]`. The outline, the height and
the thickness of the boards come from there. A board runs round the edge by
itself. The rest is left out where nobody has seen it:

| | |
|---|---|
| `joists` | `at`: where each begins, a list or `{from, apart}`; `under`: the height of their underside; `along` y or x |
| `wide` | how thick the joists are (.125) |
| `boards` | `{from, apart, gap}`: how they look from below. From above the deck stays plain. |
| `beam` | `lines` along the middle of each, `wide`, `under` |
| `posts` | `at`, `wide`, `z` from and to |
| `rail` | `lines` along its posts, with a gap where the steps are; `high`, `bars`: the height of each thin bar, `apart`: from post to post at most about this (7), `post`, `bar`, `cap = [wide, thick]` |

Each takes a `material`. The parts are `deck_frame`, `deck_boards`, `deck_gaps`,
`deck_beams`, `deck_posts` and `deck_rail`; a second deck needs a `name`. What is
odd about one deck, such as a thicker post, is an `[[add]]` to one of them.

## The ground

`[[ground]]` has a `name` (`terrain_...`), `bottom`, and `at`: known heights,
`[x, y, z]`. It is flat between each three that lie next to each other, and
reaches as far as they do, so give its corners too. `follow` names steps
outdoors, drives and paths, by slug:

- Under each edge of the steps the ground is a little lower than the tread below
  it. It goes level from there for `beside` feet (1) to both sides, and on to the
  next known height.
- At the edge of a drive or a path it is a little under its top.

Heights of your own inside one of them are not used. If the ground still comes
over a tread, `build.py` says so: give heights beside that place. `less` is the
house, `[{prism = "level main", z = [...]}]`: from under `bottom` to over the
floor, or a skin of ground stays in it. `foundation` of the level must go below
the lowest ground at the wall.

`outline` says how far it reaches, where that is less than its heights do, such as
a yard beside a drive that lies lower behind its edge: two grounds, each cut to
its side. `pieces` gives parts of it a name, a color or a source of their own,
such as a bed: `[{name, outline, material, conf}]`. Each is cut from what the
ones before it leave, and the rest keeps the name of the ground.

## A fence

`[[fence]]` has a `name`, `from`: the middle of its first post, and `bays`, one
for each stretch from there to the next post:

| | |
|---|---|
| `to` | the middle of the post at its end |
| `top`, `bottom` | heights of the top and of the underside of the boards, each a number where the bay is level, or `[at its start, at its end]` |
| `kind` | `gate`, with `hinge` at its `start` or `end`: the brace climbs from there. `gap`: nothing between the two posts. |

Most fences are level from post to post and step with the ground, so a photo gives
one `top` for each bay. The rest is the same for the whole fence, and has usual
sizes that a photo can correct:

| | |
|---|---|
| `side` | where the boards are, `left` or `right` for somebody who walks from the first post to the last |
| `posts` | `wide`, `into`: how far under the boards they go, `up`: how far over the top, where there is no cap |
| `boards` | `wide`, `gap`, `thick`. They are made a little wider or narrower, so that whole ones fill the bay. |
| `cap` | a board that lies on top: `wide`, `thick`, `over`: how far it goes past a post, `gap`: how far it is open under it, with a block in the middle of a bay over 4 ft. `{}` takes the usual sizes; without `cap` there is none. |
| `rail` | a board on edge on top of the others, under the cap: `high`, `deep`. As with `cap`. |
| `stringers` | the two boards behind that hold the others: `high`, `thick`, `over`: how far the lower one is over the bottom |

It takes a `material` and a `gate_material`. The parts are `feature_fence-NAME` and
in it `feature_fence-NAME-gate`. If the boards hang over the ground or are in it,
`build.py` says where: correct the heights of the ground there.

## What the viewer expects

`build.py` sees to it. A `[[part]]` has to keep to it:

- The house holds `level_*`, `roof` and `site`, and everything is in one of them.
- `room_SLUG` holds `floor_SLUG` and `ceil_SLUG`. A door is `door_SLUG` with a
  `leaf_`, a window `win_SLUG` with a `frame_` and a `glass_`, a doorway
  `open_SLUG`.
- The 3D view tells by a room's floor which room a thing is in and which wall it
  is on. So a room gets its whole floor: a `floor_outline` that leaves some out,
  for a ramp drawn as a `[[part]]` or a stair, is a doubt of `house_build`. What
  hangs on the walls there then goes by the outline on the room's record, if it
  has one.
- A ceiling's name begins with `ceil_`, and it is under a level. A wall's begins
  with `walls_LEVEL_`: the catalog measures readings between those and
  `foundation_`. A deck's begins with `deck_` and the ground's with `terrain_`,
  both in `site`. Other parts are `feature_...`.
- What hangs under a ceiling, such as a lowered ceiling or a soffit, would hide
  its room from above. Draw it as a part named `ceil_...` inside its `feature_`
  part, which has no `solid`. The 3D view and `look.py` leave it out wherever they
  leave out the ceilings:

  ```toml
  [[part]]
  name = "feature_den-soffit"
  parent = "level_main"

  [[part]]
  name = "ceil_den-soffit"
  parent = "feature_den-soffit"
  material = "ceiling"
  solid = [{box = [0, 8, 0, 3, 7, 7.5]}]
  ```
- Every mesh is a closed solid, so that the viewer can cut it anywhere.

In the catalog each floor, room, door and window has the name of its node in
`geom.model_node`, and a floor has its `geom.level`.

Not in the model, as the catalog draws them from records: furniture, cabinets,
appliances, railings indoors, outlets and lights, and what is on a door or a window. The
model has one closed leaf for each door, also for a pair or a glass one, and the viewer opens
it. A leaf drawn open, or a second one, would be there twice. Say it in the record of the
opening instead:

| | |
|---|---|
| a pair | `doors`: 2, `knob_leaf`; `lock_leaf`: which of the two has the lock, where both have a knob |
| the plate behind a knob | `knob_plate`: `round`, `arched` or `square`. Of the last two `knob_plate_height`, 5.5 in if left out, and `knob_plate_below`: from its lower end to the middle of the knob |
| glass | `pane_rows`: the panes of each row, over `panel_rows`; `frame_width` where it is all glass in a frame; `pane_rail`: the wood between panes, and `pane_bottom`: from the door's own bottom to its lowest pane, both in inches. Give `pane_bottom` with panels too: without it the panes over them begin at the knob |
| the way it opens | `opens_into`, `hinges` (left or right as seen from there) |
| trim | `casing_color`, `casing_width`; `casing_head_height`: how high the board over the opening is, where that is not `casing_width`; `casing_head`: how far that board goes past those at the sides; `casing_outside` around a door to the outside; `casing_left` or `casing_right` false where there is none on that side, seen from the room it is filed in. Both false on a door between two fixed panes leave only the strip over it |
| a window | `color`, `color_inside`, `pane_rows`, `sashes`, `sill` |

The catalog also draws these from other records:

- A finish: `tile_layout` may be `hexagon`, `diamond` or `columns`, the last with `tile_width_2`, the width of every second column.
- A shade or blind: `lowered`, 0 to 100 percent.
- A cabinet: a row of its `sections` may have its own `handle_length`. A `false_front` has a handle only with one.
- A cover plate larger than usual: `plate_width` and `plate_height`. Of a plate that several records share, the size of all of it, on any one of them.
- A switch: `switch_style` `square` is a square button in a plate without screws, whose gangs share one wide opening.
- A `smart_device`: `width`, `height`, `depth`, `color` and `shape`.

## Rules that avoid faults

- A roof that meets a higher wall goes 0.1 ft into it, never only up to it.
- Nothing shares a face with the wall it stands at: let it go into the wall, or
  stop short.
- Walls of two levels meet at the underside of the structure between them, so
  nothing of it shows outside.

## What only one house has

It is said in the tables, too: a description is only data, and the build runs no
code from its folder, so that a server can build what somebody uploads. For a shape
that no table has, put one together from `[[part]]`, `[[add]]` and `[[cut]]`. If that
takes many numbers that follow from each other, or a second house would want it, give
the builder a new key or table, with a made-up example in `test_shapes.py`.

A `house.toml` with `plugin` in `[house]` is from before. The build refuses it and
names the commit of the skill that made it, where `MADE.json` has it.

`limits.py` holds how much one description may ask for: copies, parts, triangles
and so on. They are far above what a house needs, so a build that stops there has
most likely a slip in a distance or a count.
