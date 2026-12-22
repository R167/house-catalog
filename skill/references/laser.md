# Laser readings

## How the owner measures

- A hand laser with no connection to anything. One reading at a time.
- The device is held flat against a wall, so each reading is square to that
  wall. Never ask for a diagonal, or for the distance to a point in the open
  such as the middle of a plate.
- Both ends must be flat faces square to the beam. These cannot be measured:
  a reading onto or from a slanted wall or its corner, and one that ends at the
  bare edge of a window or an opening, where there is nothing to hit. Jamb to
  jamb is fine, and so are two slanted faces that are parallel.
- Beams go where there is a clear line: through doorways, across open plans,
  over several rooms. A reading does not belong to one room.
- The owner draws on a clean plan (`scripts/plan.py` of the toolkit) with a pen: a line from
  wall to wall with the number beside it, in meters or inches.

How to read the drawing, in the owner's terms:

| Drawn | Means |
|---|---|
| A line that ends over a doorway | It ends on the flat wall above the door, which was the easiest spot. It is not the distance to the door. |
| A hump in a line | It hops over another line. Nothing else. |
| `~` before a number | Approximate. |
| A short line across an opening | Usually jamb to jamb: at a door, from the hinge jamb to the latch jamb, where the leaf sits. Between the door stops it is narrower. Find out which one the owner measures. |

## Transcribe twice, blind

Two agents read the picture separately. Each is told not to look at the other's
file. Neither is told what the plan would make of a number until it has written
down what it sees. Each saves one JSON list, with per reading:

`id`, `axis`, `from` and `to` (named wall faces), `from_ft`, `to_ft`, `at_ft`
(where along the wall the line is), `rooms`, `written_m`, `alternatives` (digits
that could be read another way), `approx`, `plan_m`, `diff_m`, `confidence`,
`note`.

- The value stays as written. A number that does not fit is marked, never
  replaced by one that does.
- Compare the two lists by machine. Where they differ, look at the picture
  again, close up. Both the number and the two ends count: a right number
  between the wrong walls is the worse mistake.

## Chains

Readings along one axis that share walls must add up, with a wall thickness
between rooms:

    room A + wall + room B = reading through both

With made-up numbers: 2.100 + wall + 4.000 = 6.220 leaves 0.120 m, which is a
believable inside wall. A chain that leaves 0.02 or 0.40 has a wrong reading or
a wrong wall. A reading through two rooms also proves that there is an opening
on that line, whatever the plan says.

A chain says how far apart two walls are. It does not say which one is in the
wrong place.

## Fit

`house_build` with `fit` does it, or `scripts/model/fit.py` of the toolkit, for any house that has a description:
[new-house.md](new-house.md), step 3, has its commands and what it prints. What it
goes by:

- Weigh a reading at about 3 mm and a `~` one at about 10 mm. The laser is
  better than that (about 1/32 in by its maker); the walls are not that flat.
- Each wall face is one unknown. Readings and scan distances are equations
  between two faces, and the old plan is a weak prior on each.
- Something has to stay where it is, or the whole house can slide. Hold the
  outside of the building and its origin corner.
- Solve outside wall thickness as one value for the house, instead of letting
  each wall have its own.
- Keep walls straight and parallel unless readings at two spots of the same wall
  say otherwise. Then look at a photo or the scan: a jog or an angled piece is
  as likely as a skewed wall.
- The target is every reading within 1 cm. Many land within a few millimeters,
  partly because some faces hang on a single reading. That one is then not
  checked by anything, so say which those are.

A reading that misses by more than 1 cm is, in the order worth checking: ended
on another face than was assumed (a casing, a bay, a chimney, a cabinet),
misread, a slip of the device, or a wall that really is crooked. If photos and
scans do not settle it, ask for it again with a picture (`asking.md`). That has
turned up a plain slip before.

Keep the readings, both transcriptions and `fit.toml` together in the folder of
the house, with the picture they came from. Once the
model fits, save the readings in the catalog too, as records of type
`measurement` (`catalog_types` has the fields): it then refuses a model that drifts from them. Do it yourself,
with the owner in `by` and the day they measured: never ask the owner to enter
or upload what they already gave you.

## What laser and scan are each for

The laser gives a few exact distances. The scan gives everything else: which
walls exist, angles, jambs, sills, heights, where things hang. The laser sets
the long distances and the scan fills in between.

Wall to wall, a phone's depth reads short: all 20 distances over 5 walks of one
house, typically by 0.6%, and more where a walk drifts. Taking each walk's scale
from the laser distances of the other four cut the median error from 21 to 8 mm.
So where a length has only a scan, add 0.6%, keep it `likely`, and write the
correction in the reason. It may be about 1 cm for each wall instead of a scale,
so do not carry it over to door and window widths, or to heights.

A width from a scan can include the lip of the molding. Check that its edges are
the jambs.
