"""workflows/: each script parses, has a literal meta and runs through with the args that its top documents. dry.mjs stands in for the Workflow tool, so no agent starts."""
import json
import os
import pathlib
import re
import shutil
import subprocess

import pytest

HERE = pathlib.Path(__file__).parent / "workflows"
NAMES = ["record-walk.js", "build-model.js", "look-and-fix.js"]
if not shutil.which("node") and not os.environ.get("CI"):
    pytest.skip("needs node", allow_module_level=True)


def example(name):
    return json.loads(re.search(r"^/\* Example args.*?:\n(\{.*?^\})$", (HERE / name).read_text(), re.S | re.M)[1])


def dry(name, answers=None, **changed):
    """what the script did. A process, as only a JavaScript engine can say that a script parses"""
    job = {"script": name, "args": example(name) | changed, "answers": answers or {}}
    got = subprocess.run(["node", HERE / "dry.mjs"], input=json.dumps([job]), capture_output=True, text=True, timeout=15, check=True)
    return json.loads(got.stdout)[0]


def labels(got):
    return [c["label"] for c in got["calls"]]


def finding(by, what="too low", strikes=3):
    return {"what": what, "code": "FX-90", "photo": "CP-90/0012", "fix": "6 in higher", "by": by, "strikes": strikes}


@pytest.mark.parametrize("name", NAMES)
def test_documented_args(name):
    got = dry(name)
    assert "error" not in got and got["result"]
    assert got["meta"]["name"] == name.removesuffix(".js") and got["meta"]["description"]
    assert {c["phase"] for c in got["calls"] if not c["depth"]} <= {p["title"] for p in got["meta"]["phases"]}
    assert len(set(labels(got))) == len(got["calls"])
    for c in got["calls"]:
        assert "undefined" not in c["prompt"] and "[object" not in c["prompt"] and example(name)["notes"] in c["prompt"]


def test_the_shared_part_is_the_same():
    shared = [re.search(r"^// ---- The same.*^// ---- End", (HERE / n).read_text(), re.S | re.M)[0] for n in NAMES]
    assert shared[0] == shared[1] == shared[2]


@pytest.mark.parametrize("changed, says", [
    ({"site": ""}, "args.site"),
    ({"parts": [{"key": f"p{i}", "what": "a room"} for i in range(9)]}, "8 at most"),
    ({"parts": [{"key": "a", "what": "a"}, {"key": "a", "what": "b"}]}, "same key"),
    ({"remarks": [{"part": "attic", "what": "dark"}]}, "Remark 1"),
    ({"rounds": 9}, "args.rounds"),
])
def test_wrong_args_start_no_agent(changed, says):
    got = dry("look-and-fix.js", **changed)
    assert says in got["error"] and not got["calls"]


def test_one_walk_in_one_part_needs_three_agents():
    got = dry("record-walk.js", walks=["CP-90"], parts=[{"key": "all", "what": "all of it"}])
    assert labels(got) == ["rooms", "measure", "record:all"]
    assert "new-capture off" in got["calls"][2]["prompt"]


def test_what_failed_is_named():
    got = dry("record-walk.js", {"record:bedrooms": None, "plan": None})
    assert got["result"]["missing"] == ["bedrooms"] and got["result"]["next"].startswith("Without a plan")


def test_nothing_is_placed_without_a_model():
    assert labels(dry("build-model.js", {"model": {"version": ""}})) == ["model"]


def test_building_hands_on_what_the_model_lacks():
    got = dry("build-model.js", {"place:bedrooms": {"forModel": ["a niche"]}, "place:kitchen-hall": None})
    (inner,) = got["nested"]
    assert [(r["part"], r["what"][:7]) for r in inner["args"]["remarks"]] == [("kitchen-hall", "This pa"), ("bedrooms", "a niche")]
    assert "a niche" in next(c["prompt"] for c in got["calls"] if c["label"] == "look:bedrooms")


def test_fixes_are_looked_at_again():
    got = dry("look-and-fix.js", {
        "look:kitchen-hall": {"findings": [finding("shape"), finding("model"), finding("code")], "remarks": [{"n": 1, "answer": "now a finding"}]},
        "things:1": {"forModel": [{"n": 1, "fix": "take the old lamp out"}], "touched": []},
        "model:1": {"done": [{"n": 1, "what": "gone"}, {"n": 2, "what": "higher"}], "touched": ["bedrooms"]},
    })
    assert labels(got) == ["look:kitchen-hall", "look:bedrooms", "things:1", "model:1", "again:kitchen-hall", "again:bedrooms"]
    assert "take the old lamp out" in got["calls"][3]["prompt"]
    assert [f["by"] for f in got["result"]["left"]] == ["code"]
    assert got["result"]["remarks"][0]["answer"] == "now a finding"


def test_the_model_has_one_writer_at_a_time():
    got = dry("look-and-fix.js", {"look:bedrooms": {"findings": [finding("model", str(i)) for i in range(45)] + [finding("record")]}}, rounds=1)
    writers = [c for c in got["calls"] if c["label"].startswith("model:")]
    assert len(writers) == 3 and not any(c["beside"] for c in writers)


def test_it_stops_after_the_last_round():
    bad = {"findings": [finding("model")]}
    got = dry("look-and-fix.js", {"look:bedrooms": bad, "again:bedrooms": bad, "model:1": {"done": [{"n": 1, "what": "higher"}]}}, rounds=1)
    assert labels(got).count("model:1") == 1
    assert [f["state"] for f in got["result"]["left"]] == ["open"]
