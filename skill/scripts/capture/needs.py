"""The Python that a script runs in. Knows only what comes with Python, and is read by old ones too."""
import os
import re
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


def heic():
    """Teaches pillow to open HEIC, which is asked for by the first such photo: an environment from before photos were HEIC still reads every older capture."""
    try:
        import pillow_heif
    except ImportError as e:
        raise SystemExit("%s. The photos of this capture are HEIC, and an ffmpeg such as 7.1 takes only one tile out of them. Install the package that opens them whole:\n  '%s' -m pip install --only-binary :all: --require-hashes -r '%s'"
                         % (e, sys.executable, os.path.join(SKILL, "requirements.txt"))) from None
    pillow_heif.register_heif_opener(thumbnails=False)


def _text(path):
    try:
        with open(path) as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _groups(root):
    """The folders of the control groups that this process is in, its own first and those over it: (folder, version)"""
    out = []
    for line in _text(os.path.join(root, "proc/self/cgroup")).splitlines():
        number, names, path = (line.split(":", 2) + ["", ""])[:3]
        if number == "0" and not names:
            tops = [("sys/fs/cgroup", 2)]
        else:
            tops = [(f"sys/fs/cgroup/{n}", 1) for n in names.split(",") if n in ("memory", "cpu")]
        for top, version in tops:
            parts = [p for p in path.strip().split("/") if p not in ("", "..")]
            out += [(os.path.join(root, top, *parts[:i]), version) for i in range(len(parts), -1, -1)]
    return out


def memory(root="/"):
    """Bytes of memory that may still be used: what the computer has, what it has free, and what is left under the limit of a container,
    which the computer's own numbers do not show."""
    free = [os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")]
    if found := re.search(r"MemAvailable:\s+(\d+) kB", _text(os.path.join(root, "proc/meminfo"))):
        free.append(int(found[1]) * 1024)
    for folder, version in _groups(root):
        limit, used, name = ("memory.max", "memory.current", "inactive_file") if version == 2 else ("memory.limit_in_bytes", "memory.usage_in_bytes", "total_inactive_file")
        limit, used = _text(os.path.join(folder, limit)).strip(), _text(os.path.join(folder, used)).strip()
        if limit.isdigit() and used.isdigit():
            cached = re.search(rf"^{name} (\d+)", _text(os.path.join(folder, "memory.stat")), re.M)      # files read, which it gives back when asked
            free.append(max(0, int(limit) - int(used) + int(cached[1] if cached else 0)))
    return min(free)


def cores(root="/"):
    """Processors that may be used, also where a container has a share of more than it sees"""
    n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    for folder, version in _groups(root):
        quota = _text(os.path.join(folder, "cpu.max")).split() if version == 2 else [_text(os.path.join(folder, "cpu.cfs_quota_us")).strip(), _text(os.path.join(folder, "cpu.cfs_period_us")).strip()]
        if len(quota) == 2 and all(q.isdigit() for q in quota) and int(quota[1]):
            n = min(n, max(1, int(quota[0]) // int(quota[1])))
    return n
