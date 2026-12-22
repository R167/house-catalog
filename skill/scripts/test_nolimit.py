"""nolimit.py, which the Skill workflow runs over all scripts: what waits for ever is named, and what has a limit is not."""
import pytest

import nolimit


@pytest.mark.parametrize("call", ["subprocess.run(['a'])", "subprocess.check_output(['a'], text=True)", "p.wait()", "thread.join()", "p.communicate()", "job.result()", "concurrent.futures.wait(jobs)", "fcntl.flock(f, fcntl.LOCK_EX)", "urllib.request.urlopen(url)"])
def test_a_call_without_a_limit(call):
    (line, _), = nolimit.waits(f"\nx = {call}\n")
    assert line == 2 and not list(nolimit.waits(f"x = {call}  # no limit: it is done\n"))


@pytest.mark.parametrize("call", ["subprocess.run(['a'], timeout=9)", "p.wait(9)", "thread.join(timeout=9)", "' '.join(words)", "concurrent.futures.wait(jobs, timeout=9)", "fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)", "fcntl.flock(f, fcntl.LOCK_UN)", "urllib.request.urlopen(url, timeout=9)"])
def test_a_call_that_has_one(call):
    assert not list(nolimit.waits(call))
