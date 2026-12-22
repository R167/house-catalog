"""The Python that a script runs in. Knows only what comes with Python, and is read by old ones too."""
import os
import sys

SKILL = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def packages(*names):
    """Where the script was started without the packages: starts it again in the skill's own environment, or says how to make that."""
    try:
        for n in names or ("numpy", "PIL"):
            __import__(n)
        return
    except ImportError as e:
        what = e
    venv = os.path.join(SKILL, "venv")
    python = os.path.join(venv, "bin", "python")
    if os.path.exists(python) and os.path.realpath(sys.prefix) != os.path.realpath(venv):
        sys.stdout.flush()
        os.execv(python, [python, "-I", *(["-B"] if sys.flags.dont_write_bytecode else []), *sys.argv])
    raise SystemExit("%s. The scripts need their own environment. Set it up once, with Python 3.11 to 3.15:\n  python3 -m venv '%s' && '%s' -m pip install --only-binary :all: --require-hashes -r '%s'"
                     % (what, venv, python, os.path.join(SKILL, "requirements.txt")))
