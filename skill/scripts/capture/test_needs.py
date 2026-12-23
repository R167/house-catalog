"""needs.py: the Python that a script runs in. Nothing is started: os.execv is a stand-in."""
import os

import pytest

import needs


def test_what_is_there_needs_nothing(monkeypatch):
    monkeypatch.setattr(needs.os, "execv", lambda *_: pytest.fail("started again"))
    needs.packages()


def test_without_an_environment_it_says_how_to_make_one(monkeypatch, tmp_path):
    monkeypatch.setattr(needs, "SKILL", str(tmp_path))
    with pytest.raises(SystemExit) as e:
        needs.packages("no_such_package")
    assert "no_such_package" in str(e.value) and f"-m venv '{tmp_path}/venv'" in str(e.value) and "requirements.txt" in str(e.value)


def test_without_what_opens_heic_it_says_how_to_get_it(monkeypatch):
    monkeypatch.setitem(needs.sys.modules, "pillow_heif", None)                 # as an environment from before has it
    with pytest.raises(SystemExit) as e:
        needs.heic()
    assert "HEIC" in str(e.value) and needs.sys.executable in str(e.value) and "requirements.txt" in str(e.value)


def test_with_one_it_starts_again_in_it(monkeypatch, tmp_path):
    """needs an empty file where that Python would be, as it looks whether there is one"""
    python = tmp_path / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    began = []
    monkeypatch.setattr(needs, "SKILL", str(tmp_path))
    monkeypatch.setattr(needs.os, "execv", lambda *a: began.append(a))
    monkeypatch.setattr(needs.sys, "argv", ["roomcapture.py", "info", "walk.zip"])
    with pytest.raises(SystemExit):                                        # as the stand-in comes back
        needs.packages("no_such_package")
    (what, words), = began
    assert what == str(python) and words[:2] == [str(python), "-I"] and words[-3:] == ["roomcapture.py", "info", "walk.zip"]


def test_it_does_not_start_again_for_ever(monkeypatch, tmp_path):
    python = tmp_path / "venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    monkeypatch.setattr(needs, "SKILL", str(tmp_path))
    monkeypatch.setattr(needs.sys, "prefix", os.path.join(tmp_path, "venv"))
    monkeypatch.setattr(needs.os, "execv", lambda *_: pytest.fail("started again"))
    with pytest.raises(SystemExit):
        needs.packages("no_such_package")


# ---- memory and processors, in a container too. The files of /proc and /sys are made up in a folder

def computer(root, monkeypatch, files, cores=8):
    """A computer of 16 GiB and 8 processors, with these files"""
    for name, words in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(words)
    monkeypatch.setattr(needs.os, "sysconf", {"SC_PHYS_PAGES": 4 * 2 ** 20, "SC_PAGE_SIZE": 4096}.__getitem__)
    monkeypatch.setattr(needs.os, "sched_getaffinity", lambda _: set(range(cores)), raising=False)
    return root


FREE = {"proc/meminfo": "MemTotal:       16777216 kB\nMemFree:         1000000 kB\nMemAvailable:   12000000 kB\n"}      # 12,288,000,000 bytes
POD = {**FREE, "proc/self/cgroup": "0::/pod/one\n"}
UP = "sys/fs/cgroup/"
OLD = {**FREE, "proc/self/cgroup": "5:cpu,cpuacct:/pod\n4:memory:/pod\n"}


@pytest.mark.parametrize("files, free", [
    ({}, 17_179_869_184), (FREE, 12_288_000_000),
    ({**POD, UP + "pod/one/memory.max": "6000000000\n", UP + "pod/one/memory.current": "2000000000\n", UP + "pod/one/memory.stat": "anon 7\ninactive_file 500000000\n"}, 4_500_000_000),      # files that were read are given back
    ({**POD, UP + "pod/one/memory.max": "6000000000\n", UP + "pod/one/memory.current": "2000000000\n"}, 4_000_000_000),
    ({**POD, UP + "pod/one/memory.max": "max\n", UP + "pod/one/memory.current": "2000000000\n"}, 12_288_000_000),
    ({**POD, UP + "pod/one/memory.max": "max\n", UP + "pod/one/memory.current": "1\n", UP + "pod/memory.max": "3000000000\n", UP + "pod/memory.current": "1000000000\n"}, 2_000_000_000),      # the limit of the one over it
    ({**POD, UP + "pod/one/memory.max": "1000\n", UP + "pod/one/memory.current": "2000\n"}, 0),
    ({**OLD, UP + "memory/pod/memory.limit_in_bytes": "6000000000\n", UP + "memory/pod/memory.usage_in_bytes": "5000000000\n", UP + "memory/pod/memory.stat": "inactive_file 7\ntotal_inactive_file 250000000\n"}, 1_250_000_000)])
def test_memory_is_the_least_that_anybody_leaves(monkeypatch, tmp_path, files, free):
    assert needs.memory(computer(tmp_path, monkeypatch, files)) == free


@pytest.mark.parametrize("files, cores", [
    ({}, 8), ({**POD, UP + "pod/one/cpu.max": "400000 100000\n"}, 4), ({**POD, UP + "pod/one/cpu.max": "250000 100000\n"}, 2), ({**POD, UP + "pod/one/cpu.max": "50000 100000\n"}, 1),
    ({**POD, UP + "pod/one/cpu.max": "max 100000\n"}, 8), ({**POD, UP + "pod/one/cpu.max": "1600000 100000\n"}, 8), ({**POD, UP + "pod/cpu.max": "300000 100000\n"}, 3),
    ({**OLD, UP + "cpu/pod/cpu.cfs_quota_us": "200000\n", UP + "cpu/pod/cpu.cfs_period_us": "100000\n"}, 2), ({**OLD, UP + "cpu/pod/cpu.cfs_quota_us": "-1\n", UP + "cpu/pod/cpu.cfs_period_us": "100000\n"}, 8)])
def test_processors_by_the_share_of_a_container(monkeypatch, tmp_path, files, cores):
    assert needs.cores(computer(tmp_path, monkeypatch, files)) == cores
