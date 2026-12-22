"""Command ask of roomcapture.py: many questions to one walk, which is opened once. A question is what one would type after `roomcapture.py`, without the walk and its place."""
import contextlib
import io
import json
import re
import shlex
import sys

import roomcapture as rc

QUICK = "point", "box", "quad", "crop", "over", "sees", "frames", "path"       # each takes a few seconds at most, and says all that it found


def questions(text):
    """(number of the line, name, words) of each line that asks something"""
    for n, line in enumerate(text.splitlines(), 1):
        name, asked = re.fullmatch(r"\s*(?:([^:]*):\s)?(.*)", line).groups()
        if asked.strip() and not line.lstrip().startswith("#"):
            yield n, (name or "").strip(), asked


def understood(s, asked, place, models):
    """A question as the command line has it, or ValueError with what is wrong"""
    words = shlex.split(asked)
    if not words or words[0] not in QUICK:
        raise ValueError(f"a question begins with one of {', '.join(QUICK)}")
    said = io.StringIO()
    try:
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(io.StringIO()):
            a = rc.parser().parse_args([words[0], s.path, *words[1:]])
    except SystemExit as e:
        raise ValueError(said.getvalue().strip() or f"{e}: that asks nothing")
    if getattr(a, "place", None):
        raise ValueError("--place is given once, to ask itself")
    if hasattr(a, "model"):
        a.model = a.model or (list(models) if place and not getattr(a, "on", None) and not getattr(a, "join", False) else a.model)
    return a


def short(r):
    """An answer on one line, without the units, which are said once, and the phone's own names of surfaces"""
    if "error" in r:
        raise ValueError(r["error"])
    print(json.dumps(json.loads(json.dumps(rc.plain(r)), object_hook=lambda d: {k: v for k, v in d.items() if k not in ("units", "world", "id")})))


def ask(s, text, place, models=()):
    """Answers each question under its name. One that cannot be answered says so, and the others are answered. Gives the numbers of those lines."""
    import measure
    print(measure.Axes(place).units)
    wrong, some = [], False
    for n, name, asked in questions(text):
        some = True
        print(f"\n== {name or f'line {n}'}: {asked}")
        try:
            a = understood(s, asked, place, models)
            if a.command == "point" and a.model:                          # where it is as well as what is behind it
                files, a.model = a.model, None
                rc.answer(s, a, place, short)
                a.model = files
            rc.answer(s, a, place, short)
        except (SystemExit, ValueError, OSError) as e:
            if isinstance(e, SystemExit) and not isinstance(e.code, str):
                raise                                                      # somebody ends the program
            wrong.append(n)
            print(f"LINE {n} IS NOT ANSWERED: {e}")
        sys.stdout.flush()
    if not some:
        raise SystemExit("ask: there is no question. Each line is one, such as `outlet: point 0012 700 940`")
    return wrong
