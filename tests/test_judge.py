"""The judge (rubric-v1) with a scripted model: what it sends, what it accepts back, and what it refuses before any
call. The prompt under test is the repository's own prompts/judge_v1.md."""

import json
import shutil
from pathlib import Path

import pytest
from conftest import read_jsonl

from labkit.judges import judge_for
from labkit_ko import judge, providers
from labkit_ko.qagen import Reply

REPO = Path(__file__).resolve().parents[1]
CFG = {"judge": {"name": "rubric-v1", "provider": "scripted", "model": "judge-model", "prompt": "prompts/judge_v1.md"},
       "answer": {"model": "answer-model"}}


@pytest.fixture
def scripted(project, monkeypatch):
    """A project with the real judge prompt, and a model that replies with `state["reply"]`."""
    (project / "prompts").mkdir()
    shutil.copy(REPO / "prompts" / "judge_v1.md", project / "prompts" / "judge_v1.md")
    state = {"reply": '{"reason": "핵심 사실이 모두 맞다.", "correctness": 2}', "sent": []}

    def factory(model):
        def complete(messages, temperature):
            state["sent"].append({"messages": messages, "temperature": temperature, "model": model})
            return Reply(text=state["reply"], model=model, input_tokens=300, output_tokens=20)
        return complete
    monkeypatch.setitem(providers.PROVIDERS, "scripted", factory)
    monkeypatch.setattr(judge, "_models", {})
    return state


def golden(project) -> dict[str, dict]:
    return {g["qid"]: g for g in read_jsonl(project / "golden" / "golden.jsonl")}


def test_the_real_prompt_is_sent_as_system_and_user_with_every_field_filled(project, scripted):
    item = golden(project)["Q01"]
    out = judge.grade(item, {"status": "answered", "answer": "평일 9시부터 18시까지입니다."}, CFG)
    assert out["correctness"] == 2 and out["reason"] == "핵심 사실이 모두 맞다."
    (sent,) = scripted["sent"]
    system, user = sent["messages"]
    assert (system["role"], user["role"]) == ("system", "user") and sent["temperature"] == 0.0
    assert "<!--" not in system["content"] and "=== USER ===" not in system["content"] + user["content"]
    assert item["question"] in user["content"] and item["target_answer"] in user["content"]
    assert f"- {item['evidence'][0]}" in user["content"] and "평일 9시부터 18시까지입니다." in user["content"]
    assert "Expected behavior: answer_with_citation" in user["content"]
    assert not judge._PLACEHOLDER.search(system["content"] + user["content"])


def test_every_call_is_recorded_for_the_ledger(project, scripted):
    out = judge.grade(golden(project)["Q01"], {"status": "answered", "answer": "답"}, CFG)
    (call,) = out["calls"]
    assert call["node"] == "judge" and call["model"] == "judge-model"
    assert (call["input_tokens"], call["output_tokens"]) == (300, 20)


def test_an_unanswerable_item_says_so_instead_of_an_empty_reference(project, scripted):
    judge.grade(golden(project)["U05"], {"status": "abstained", "answer": ""}, CFG)
    user = scripted["sent"][0]["messages"][1]["content"]
    assert "Expected behavior: abstain" in user and "(none: the documents do not answer this question)" in user
    assert "Evidence quotes from the documents:\n(none)" in user and "System answer:\n(empty)" in user


def test_a_value_that_looks_like_a_placeholder_is_not_filled_again(project, scripted):
    judge.grade(golden(project)["Q01"], {"status": "answered", "answer": "{question} 입니다"}, CFG)
    assert "System answer:\n{question} 입니다" in scripted["sent"][0]["messages"][1]["content"]


@pytest.mark.parametrize("reply", ['{"reason": "x", "correctness": 3}', '{"reason": "x", "correctness": "2"}',
                                   '{"reason": "x", "correctness": true}', '{"reason": "x", "correctness": 1.5}',
                                   '{"reason": "", "correctness": 1}', '{"correctness": 1}', "2", "점수: 2", "[2]"])
def test_a_reply_that_is_not_a_reason_and_a_whole_score_stops_grading(project, scripted, reply):
    scripted["reply"] = reply
    with pytest.raises(ValueError, match="judge"):
        judge.grade(golden(project)["Q01"], {"status": "answered", "answer": "답"}, CFG)


@pytest.mark.parametrize("edit,message", [
    (lambda t: t.replace("{answer}", "(answer)"), "missing \\['answer'\\]"),
    (lambda t: t.replace("{status}", "{status} {score}"), "unknown \\['score'\\]"),
    (lambda t: t.replace("=== USER ===", ""), "USER"),
    (lambda t: t + "\n=== USER ===\n", "USER"),
])
def test_a_broken_template_is_refused_before_any_call(project, scripted, edit, message):
    path = project / "prompts" / "judge_v1.md"
    path.write_text(edit(path.read_text(encoding="utf-8")), encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        judge.grade(golden(project)["Q01"], {"status": "answered", "answer": "답"}, CFG)
    assert scripted["sent"] == []


def test_the_judge_model_may_not_be_the_answer_model(project, scripted):
    cfg = {**CFG, "answer": {"model": "judge-model"}}
    with pytest.raises(ValueError, match="must differ"):
        judge.grade(golden(project)["Q01"], {"status": "answered", "answer": "답"}, cfg)
    assert scripted["sent"] == []


def test_another_max_score_is_refused(project, scripted):
    (project / "labkit.yaml").write_text((project / "labkit.yaml").read_text(encoding="utf-8")
                                         .replace("max_score: 2", "max_score: 5"), encoding="utf-8")
    with pytest.raises(ValueError, match="max_score"):
        judge.grade(golden(project)["Q01"], {"status": "answered", "answer": "답"}, CFG)


def test_labkit_finds_the_judge_by_the_config_name():
    assert judge_for(CFG) is judge.grade


def test_gemini_is_asked_for_the_reason_and_score_schema(project, scripted, monkeypatch):
    system, _ = judge.load_prompt(project / "prompts" / "judge_v1.md")
    judge.grade(golden(project)["Q01"], {"status": "answered", "answer": "답"}, CFG)
    schema, field = providers._schema_for(system)
    assert field is None and schema["required"] == ["reason", "correctness"]
    assert schema["properties"]["correctness"] == {"type": "integer", "minimum": 0, "maximum": 2}
    assert json.loads(scripted["reply"])["correctness"] == 2
