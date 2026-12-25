"""The repair loop with a scripted model: no network, but real builds and real Databroker runs."""

import json

from releaselane import workspace
from releaselane.repair import llm, loop

CANDIDATES = json.loads((workspace.ROOT / "corpus/candidates.json").read_text())["candidates"]


class Scripted:
    model = "scripted"

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def complete(self, system, user):
        self.prompts.append(user)
        edits = self.answers[min(len(self.prompts), len(self.answers)) - 1]
        return llm.Reply({"explanation": "scripted", "edits": edits}, self.model, 1, 10, 10)


def edits(case_id, candidate):
    return next(c["edits"] for c in CANDIDATES[case_id] if c["id"] == candidate)


def test_failure_evidence_reaches_the_model_and_a_corrected_answer_is_accepted():
    model = Scripted(edits("C07", "odometer-only"), edits("C07", "reference"))
    result = loop.repair(workspace.case("C07"), model, "loop")
    assert [a["decision"] for a in result["attempts"]] == ["hold", "approve"]
    assert result["accepted_in_loop"]
    assert "trip_km" in model.prompts[1] and "expected" in model.prompts[1]
    assert "holdout" not in model.prompts[1] and "winter" not in model.prompts[1]


def test_the_loop_stops_when_the_model_repeats_itself():
    model = Scripted(edits("C07", "odometer-only"))
    result = loop.repair(workspace.case("C07"), model, "loop")
    assert len(result["attempts"]) == 2 and result["attempts"][1]["repeat"]
    assert not result["accepted_in_loop"] and result["patch"] == result["attempts"][0]["patch"]


def test_an_edit_that_does_not_apply_is_reported_back_instead_of_guessed():
    model = Scripted([{"file": "src/app.py", "find": "no such line", "replace": "x"}], edits("C07", "reference"))
    result = loop.repair(workspace.case("C07"), model, "loop")
    assert result["attempts"][0]["apply_errors"] and result["attempts"][0]["decision"] is None
    assert "edit rejected" in model.prompts[1] and result["accepted_in_loop"]
