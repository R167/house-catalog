# Looking at what is drawn

Nothing that the 3D view draws is done until somebody has compared it with a
photo. Fields can all be right and the drawing wrong. The tool is `house_draw`:
`things` draws each close up, beside a photo of it, and `views` from a place that you
choose. With `ops` or `try` it draws what is not saved yet. Run the command that
it answers with (`draw_here`, which needs the toolkit and Chrome: `local.md`), or have the
user open the link. Then a second call with `draft` gives the pictures. `fit` lists what
is drawn more than 1 in from where its record has it, and why, and what hangs in the air or
stands in another thing.

## Compare in this order

1. Is it there, and once? Two records of one thing lie on top of each other.
   What is set into something or shut behind a door is not missing: draw a view with `open`, or
   from the other side, before you call it a fault.
2. Which way does it lie or face? Is it on the right side of its wall?
3. Height over the floor. Something without a height is drawn at a usual one or
   on the floor.
   Compare gaps too, in the photo and in the drawing: from a plate to the trim, from a shelf to
   the window. Where one differs, measure the opening's edges and trim before you move the
   thing beside it (`walks.md`, "Wall fit").
4. Proportions and count: panes, drawers, shelves, tiles, steps.
5. How it is mounted, and whether it runs into something.
6. Color and finish. These come last, as photos change them.

Look from where somebody would stand as well as close up. For a tricky shape,
draw it from the place where the walk took its photo and put the two side by
side.

A difference from the photo that somebody would notice is fixed, or told to the owner
as open, before a room is called done. That the catalog cannot draw it yet is no reason
to leave it out: say so. A part that no photo shows is a question for the owner.

## What is drawn, and what is not

- What is there for good: furniture, fixtures, what hangs on a wall. Not what
  lies on a shelf or a bed, and nothing that is there for a while.
- What the owner is only thinking of buying or building is drawn for a picture
  (`house_draw` with `ops`) and never saved. It becomes a record when it is there.
- One look for several things: draw a few that differ in size before it goes on
  all of them.

## Where did this come from?

Be able to say for each thing in a room whether it came from a walk, a listing
photo, the plan, or a usual size. If the owner says that a room looks off, start
there. A room drawn from one listing photo and a floor plan has wrong
proportions all over. Say so and ask for a walk of it, as correcting it item by
item does not end.

When something is drawn badly, decide which it is:

- **The record is wrong or empty**: correct the fields.
- **The code cannot draw it and it stands by itself** (a table, a lamp, a
  plant): write a shape (`house_guide`, page `shapes`).
- **The code cannot draw it and it is part of the house, or many have it** (a
  sloping rail, a door's handle): the catalog's code has to change, so that every
  house gains from it. Report it with `feedback_send`, and record the fields that
  describe the thing. In the code, never special-case one record.
- **The model is wrong**: `model.md`.

## Answering feedback

`catalog_review` with `feedback` "open" lists the remarks. Correct what is wrong, draw it
again with `house_draw` and the remark as a view, and answer with that picture
(`house_answer`). Learned on top of that:

- Read the picture of what was drawn before the comment. "This is wrong" with a
  picture is often about something next to what was selected.
- What the owner says about their house is right. Find out why the view differs.
- Look at the same kind of thing elsewhere in the house. If one lamp is drawn as
  the wrong kind, so are its siblings.
- Answer with the new picture, after it is live, in one or two sentences.
- Several notes about one room are one job for one agent. Many notes, or notes about several rooms, are a job for
  `look-and-fix.js` ([SKILL.md](../SKILL.md), "Run it as a workflow").
