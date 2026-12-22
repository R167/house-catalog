"""How much a description may ask for. A slip, such as joists .001 apart, would fill the memory; with this it ends in a line that says what is too much.

The numbers are far over what a house needs. They do not bound how long a build takes: a server that builds what others send stops it after a while, and gives it
so much memory and no more."""
MOST = {
    "bytes in one file": 4 << 20,
    "rows in all tables": 5_000,
    "letters in one number": 500,
    "feet": 10_000,  # how far from the origin anything may be
    "points in one outline": 5_000,  # or in one ground
    "heights in one sheet": 20_000,
    "outlines in one outline": 5_000,
    "outlines inside each other": 40,
    "copies": 2_000,  # of a solid, a tread, a joist, a board of one bay
    "parts": 10_000,
    "triangles": 2_000_000,  # in the whole model, and in the copies of one solid
}


class Mistake(SystemExit):
    """something in the description, said so that it can be corrected"""


def within(what, count, where):
    """count, if it is not too much"""
    if not count <= MOST[what]:  # not a number is too much as well
        raise Mistake(f"{where}: {count:,} {what}; a description may have {MOST[what]:,} (limits.py)")
    return count
