#!/usr/bin/env python3
"""Print one version's section of a changelog: changelog.py FILE VERSION, such as `app/CHANGELOG.md Unreleased`."""

from pathlib import Path
import re
import sys


def section(text: str, version: str) -> str:
    """Give what is under `## [version]`, or "" when it is missing or has no entry."""
    found = re.search(rf"^## \[{re.escape(version)}\](?: - .*)?$", text, re.MULTILINE)
    if not found:
        return ""
    # It ends at the next version, or at the links at the bottom.
    body = re.split(r"^(?:## |\[[^\]]+\]: )", text[found.end() :], maxsplit=1, flags=re.MULTILINE)[0].strip()
    return body if any(line.strip() and not line.startswith("#") for line in body.splitlines()) else ""


def main(args: list[str]) -> int:
    """Run the command: 1 when there is nothing to print."""
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    body = section(Path(args[0]).read_text(encoding="utf-8"), args[1])
    if not body:
        print(f"{args[0]} has no entries for [{args[1]}]", file=sys.stderr)
        return 1
    print(body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
