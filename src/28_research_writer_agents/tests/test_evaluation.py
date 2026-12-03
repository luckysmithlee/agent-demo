import json

import pytest
import run_eval as evaluation


@pytest.mark.parametrize(("stage", "model_name"), [
    ("research", "_scripted_research"),
    ("writer", "_scripted_writer"),
])
def test_reversed_location_fails_only_the_affected_stage(monkeypatch, stage, model_name):
    original_model = getattr(evaluation, model_name)

    def contradict_location(messages):
        draft = json.loads(original_model(messages)["content"])
        rows = draft["facts"] if stage == "research" else draft["paragraphs"]
        rows[0]["text"] = "开放日地点不在青禾工坊二楼。"
        return {"content": json.dumps(draft)}

    monkeypatch.setattr(evaluation, model_name, contradict_location)
    result = evaluation.run_eval()
    assert {name for name in ("research", "writer") if not result[name]["passed"]} == {stage}
