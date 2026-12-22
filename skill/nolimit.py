"""nolimit.py FOLDER...: calls that wait without a limit, which ruff has no rule for. A line passes with `# no limit: ` and its reason."""
import ast
import pathlib
import sys


def waits(text):
    """(line, what) of each call that waits for ever if what it waits for does not come"""
    lines = text.splitlines()
    for n in ast.walk(ast.parse(text)):
        if not isinstance(n, ast.Call) or not isinstance(n.func, ast.Attribute) or "# no limit: " in lines[n.end_lineno - 1]:
            continue
        name, on, given = n.func.attr, ast.unparse(n.func.value), any(k.arg == "timeout" for k in n.keywords)
        if name in ("run", "call", "check_call", "check_output") and on == "subprocess" or name == "urlopen" or name == "wait" and on.endswith("futures"):
            wrong = not given
        elif name in ("wait", "join", "communicate", "result"):
            wrong = not given and not n.args
        else:
            wrong = name == "flock" and not any(w in ast.unparse(n) for w in ("LOCK_NB", "LOCK_UN"))
        if wrong:
            yield n.lineno, f"{on}.{name}"


if __name__ == "__main__":
    found = [f"{f}:{line}: {what} has no limit" for top in sys.argv[1:] for f in sorted(pathlib.Path(top).rglob("*.py")) for line, what in waits(f.read_text())]
    print("\n".join(found))
    sys.exit(bool(found))
