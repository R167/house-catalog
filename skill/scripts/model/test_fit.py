"""fit.py: what it says of the readings, with the answer of the solver made up. `python -m pytest`, from skill/."""
import fit


def test_each_reading_beside_what_all_else_says(capsys):
    """A reading that is half of its own answer and 1 mm off it is 2 mm off all else. 3 mm with a quarter: 4 mm. 6 mm with two fifths: 10 mm. The last is the only one to know its length"""
    f = object.__new__(fit.Fit)
    given = dict(half=(1, .5), quarter=(3, .25), fifths=(-6, .4), lonely=(0, .999))
    f.more, f.unused, f.equations, f.free = {}, [], [], []
    f.readings = [fit.Reading(n, "main", "x", "x_1", "x_2", 10., fit.READING) for n in given]
    f.walls, f.linear = lambda: None, lambda s: {}
    f.solve = lambda: ({"": 0.}, {}, {f"reading {n}": (mm / fit.MM, own) for n, (mm, own) in given.items()})
    f.run()
    said = capsys.readouterr().out
    assert "typically 4.0 mm off, at most 10.0 mm (fifths); 3 of 4 readings" in said and said.count("a slip would not show") == 1
