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


def dry(name, answers=None, slow=(), **changed):
    """what the script did. A process, as only a JavaScript engine can say that a script parses"""
    job = {"script": name, "args": example(name) | changed, "answers": answers or {}, "slow": slow}
    got = subprocess.run(["node", HERE / "dry.mjs"], input=json.dumps([job]), capture_output=True, text=True, timeout=15, check=True)
    return json.loads(got.stdout)[0]


PARTS = [{"key": "kitchen-hall", "what": "CP-90"}, {"key": "bedrooms", "what": "CP-91"}]


def labels(got):
    return [c["label"] for c in got["calls"]]


def call(got, label):
    return next(c for c in got["calls"] if c["label"] == label)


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


@pytest.mark.parametrize("parts", [[], PARTS[:1]])
def test_one_agent_records_a_whole_walk(parts):
    got = dry("record-walk.js", walks=["CP-90"], parts=parts)
    assert labels(got) == ["measure", "record:all"]
    measure, record = got["calls"]
    assert measure["beside"] == ["record:all"] and "make no record" in measure["prompt"]
    assert "make the levels and rooms" in record["prompt"] and "new-capture off" in record["prompt"]


def test_parts_split_the_recording():
    got = dry("record-walk.js", parts=PARTS)
    assert sorted(labels(got)) == sorted(["rooms", "measure:CP-90", "measure:CP-91", "plan", "record:kitchen-hall", "record:bedrooms", "links"])
    closing = [c["label"] for c in got["calls"] if "new-capture off" in c["prompt"]]
    assert closing == ["links"]


@pytest.mark.parametrize("name", ["build-model.js", "look-and-fix.js"])
def test_work_by_rooms_needs_parts(name):
    got = dry(name, parts=[])
    assert "args.parts" in got["error"] and not got["calls"]


def test_what_failed_is_named():
    got = dry("record-walk.js", {"record:bedrooms": None, "plan": None}, parts=PARTS)
    assert got["result"]["missing"] == ["bedrooms"] and got["result"]["next"].startswith("Without a plan")


def test_nothing_is_placed_without_a_model():
    assert labels(dry("build-model.js", {"model": {"version": ""}})) == ["model"]


def test_building_hands_on_what_the_model_lacks():
    got = dry("build-model.js", {"place:bedrooms": {"forModel": ["a niche"]}, "place:kitchen-hall": None})
    assert [(r["part"], r["what"][:7]) for r in got["result"]["looked"]["remarks"]] == [("kitchen-hall", "This pa"), ("bedrooms", "a niche")]
    assert "a niche" in call(got, "look:bedrooms")["prompt"] and "a niche" not in call(got, "look:kitchen-hall")["prompt"]
    assert [p["part"] for p in got["result"]["placed"]] == ["kitchen-hall", "bedrooms"] and "placed" not in got["result"]["looked"]


def test_a_part_is_looked_at_before_the_slowest_is_placed():
    got = dry("build-model.js", {"look:bedrooms": {"findings": [finding("model")]}}, slow=["place:kitchen-hall"])
    early, late = call(got, "look:bedrooms"), call(got, "look:kitchen-hall")
    assert "place:kitchen-hall" in early["beside"] and "still placing the things of: kitchen-hall (" in early["prompt"]
    assert "still placing" not in late["prompt"]
    assert labels(got).index("model:1:1") > labels(got).index("look:kitchen-hall") and not call(got, "model:1:1")["beside"]


def test_fixes_are_looked_at_again():
    got = dry("look-and-fix.js", {
        "look:kitchen-hall": {"findings": [finding("shape"), finding("model"), finding("code")], "remarks": [{"n": 1, "answer": "now a finding"}]},
        "things:1:1": {"forModel": [{"n": 1, "fix": "take the old lamp out"}], "touched": []},
        "model:1:1": {"done": [{"n": 1, "what": "gone"}, {"n": 2, "what": "higher"}], "touched": ["bedrooms"]},
    })
    assert labels(got) == ["look:kitchen-hall", "look:bedrooms", "things:1:1", "model:1:1", "again:1:kitchen-hall", "again:1:bedrooms"]
    assert "take the old lamp out" in got["calls"][3]["prompt"]
    assert [f["by"] for f in got["result"]["left"]] == ["code"]
    assert got["result"]["remarks"][0]["answer"] == "now a finding"


def test_the_model_has_one_writer_at_a_time():
    got = dry("look-and-fix.js", {"look:bedrooms": {"findings": [finding("model", str(i)) for i in range(45)] + [finding("record")]}}, rounds=1)
    writers = [c for c in got["calls"] if c["label"].startswith("model:")]
    assert len(writers) == 3 and not any(c["beside"] for c in writers)


def test_it_stops_after_the_last_round():
    bad = {"findings": [finding("model")]}
    fixed = {f"model:{r}:1": {"done": [{"n": r, "what": "higher"}]} for r in (1, 2, 3)}
    for rounds in (1, 2):
        got = dry("look-and-fix.js", {"look:bedrooms": bad, "again:1:bedrooms": bad, "again:2:bedrooms": bad, **fixed}, rounds=rounds)
        assert len([w for w in labels(got) if w.startswith("model:")]) == rounds
        assert [f["state"] for f in got["result"]["left"]] == ["open"]
        names(got)


def names(got):
    """the name that each agent gives to what it starts: all of them differ"""
    said = [re.search(r"Your name is ([a-z0-9-]+), and", c["prompt"])[1] for c in got["calls"]]
    assert len(set(said)) == len(said)
    return said


def test_each_agent_has_a_name_of_its_own():
    assert "st-90-measure-cp-91" in names(dry("record-walk.js"))
    assert "st-90-look-bedrooms" in names(dry("build-model.js"))


def test_a_house_drawn_from_photos_has_no_walks():
    got = dry("look-and-fix.js", walks=[])
    assert "error" not in got and all("It has no walks" in c["prompt"] for c in got["calls"])
    assert "args.walks" in dry("record-walk.js", walks=[])["error"]


def test_a_trial_adds_to_the_prompts_and_changes_nothing_else():
    real, trial = dry("record-walk.js"), dry("record-walk.js", dry="/home/you/frozen")
    assert labels(real) == labels(trial)
    for name, r, t in zip(names(trial), real["calls"], trial["calls"]):
        assert t["prompt"].startswith(r["prompt"] + "\n\nThis run is a trial") and "is a trial" not in r["prompt"]
        assert f"/home/you/houses/example/records/{name}.jsonl" in t["prompt"]
    assert "trial" in trial["result"] and "trial" not in real["result"]


@pytest.mark.parametrize("name", ["build-model.js", "look-and-fix.js"])
def test_a_script_that_saves_refuses_a_trial(name):
    got = dry(name, dry="/home/you/frozen")
    assert "dry" in got["error"] and not got["calls"]
