"""The rewritten filters: two messages per call, nothing dropped, strict verdicts, every call recorded."""

import json
import re

import pytest

from labkit_ko import qafilter
from labkit_ko.qagen import PROMPTS, Reply


def drafts(n: int) -> list[dict]:
    return [{"qid": f"G{i}", "question": f"질문 {i}?", "target_answer": f"답 {i}", "targets": [{"file": "a.pdf", "page": i}]}
            for i in range(n)]


class ScriptedModel:
    """Replies by (filter, qid): the filter is told apart by its system prompt, the qid by the user text."""

    def __init__(self, replies: dict[tuple[str, int], str], default: str = "False"):
        self.replies, self.default, self.sent = replies, default, []

    def __call__(self, messages, temperature):
        self.sent.append([dict(m) for m in messages])
        kind = "dontknow" if messages[0]["content"] == PROMPTS["filter"]["dontknow_filter"]["ko"][0]["content"] \
            else "dependent"
        number = re.search(r"\d+", messages[1]["content"])
        i = int(number.group()) if number else -1  # a text without a number gets the default reply
        return Reply(text=self.replies.get((kind, i), self.default), model="fake-filter", input_tokens=50,
                     output_tokens=1)


def test_every_call_sends_exactly_two_messages():
    model = ScriptedModel({})
    qafilter.sort_drafts(drafts(3), model, steps={}, passage_filter=True)
    assert [len(m) for m in model.sent] == [2] * 6
    assert [m[0]["role"] for m in model.sent] == ["system"] * 6


def test_unanswerable_drafts_are_kept_in_their_own_bucket_not_dropped():
    # AutoRAG's dontknow filter returns False for these rows, and QA.batch_filter drops them.
    model = ScriptedModel({("dontknow", 1): "True", ("dependent", 2): "true"})
    out = qafilter.sort_drafts(drafts(4), model, steps={}, passage_filter=True)
    assert [d["qid"] for d in out["dontknow"]] == ["G1"]
    assert [d["qid"] for d in out["passage_dependent"]] == ["G2"]
    assert [d["qid"] for d in out["keep"]] == ["G0", "G3"]
    assert sum(len(v) for v in out.values()) == 4
    assert out["dontknow"][0]["filter"]["replies"]["dontknow"] == "True"


@pytest.mark.parametrize("reply", ["not true", "True or False?", "It is true.", "", "yes"])
def test_a_reply_that_is_not_true_or_false_goes_to_a_person(reply):
    # AutoRAG's llama_index path: "true" in reply.lower() -> "not true" counted as True.
    out = qafilter.sort_drafts(drafts(1), ScriptedModel({("dontknow", 0): reply}), steps={})
    assert [d["qid"] for d in out["unclear"]] == ["G0"]


@pytest.mark.parametrize("reply,verdict", [("True", True), (" false ", False), ("TRUE.", True), ("False.", False)])
def test_plain_true_and_false_are_read(reply, verdict):
    assert qafilter.parse_verdict(reply) is verdict


def test_the_phrase_rule_marks_dontknow_without_a_model_saying_so():
    d = drafts(1)
    d[0]["target_answer"] = "그건 잘 모르겠습니다."
    out = qafilter.sort_drafts(d, ScriptedModel({}), steps={})
    assert [x["qid"] for x in out["dontknow"]] == ["G0"]
    assert out["dontknow"][0]["filter"]["dontknow"] is False and out["dontknow"][0]["filter"]["dontknow_by_rule"]


def test_every_filter_call_is_recorded():
    steps: dict = {}
    qafilter.sort_drafts(drafts(2), ScriptedModel({}), steps=steps, passage_filter=True)
    assert [c["node"] for c in steps["calls"]] == ["qafilter.dontknow", "qafilter.passage_dependency"] * 2
    assert all(c["model"] == "fake-filter" for c in steps["calls"])


def test_the_passage_filter_is_off_by_default_and_makes_no_call():
    # d001 (2026-12-02): it flagged 22 of 30 drafts on the provided documents, 17 of them questions to keep.
    model, steps = ScriptedModel({("dependent", 1): "true"}), {}
    out = qafilter.sort_drafts(drafts(2), model, steps=steps)
    assert [c["node"] for c in steps["calls"]] == ["qafilter.dontknow"] * 2
    assert all(m[0]["content"] == PROMPTS["filter"]["dontknow_filter"]["ko"][0]["content"] for m in model.sent)
    assert [d["qid"] for d in out["keep"]] == ["G0", "G1"] and out["passage_dependent"] == [] == out["unclear"]
    assert out["keep"][1]["filter"]["passage_dependent"] is None
    assert out["keep"][1]["filter"]["replies"]["passage_dependent"] is None


def test_an_unclear_passage_reply_goes_to_a_person_only_when_the_filter_is_on():
    model = ScriptedModel({("dependent", 0): "maybe"})
    assert [d["qid"] for d in qafilter.sort_drafts(drafts(1), model, steps={}, passage_filter=True)["unclear"]] == ["G0"]


def test_the_shared_prompts_are_not_changed_by_calls():
    before = json.dumps(PROMPTS, ensure_ascii=False)
    qafilter.sort_drafts(drafts(3), ScriptedModel({}), steps={})
    assert json.dumps(PROMPTS, ensure_ascii=False) == before


def test_english_prompts_are_used_for_lang_en():
    model = ScriptedModel({})
    model_en = lambda m, t: (model.sent.append(m), Reply("False", "fake", 1, 1))[1]  # noqa: E731
    qafilter.sort_drafts(drafts(1), model_en, steps={}, lang="en", passage_filter=True)
    assert model.sent[0][0]["content"] == PROMPTS["filter"]["dontknow_filter"]["en"][0]["content"]
    assert model.sent[1][0]["content"] == PROMPTS["filter"]["passage_dependency"]["en"][0]["content"]


def test_an_unknown_language_is_refused():
    with pytest.raises(ValueError, match="unknown"):
        qafilter.sort_drafts(drafts(1), ScriptedModel({}), steps={}, lang="ja")


@pytest.mark.parametrize("reply,verdict", [('{"is_dont_know": true}', True), ('{"is_passage_dependent": false}', False),
                                           (' {"is_dont_know": true} ', True)])
def test_a_one_field_json_verdict_is_read(reply, verdict):
    # AutoRAG's OpenAI path read structured output {"is_dont_know": bool}; an adapter may return that as JSON text.
    assert qafilter.parse_verdict(reply) is verdict


@pytest.mark.parametrize("reply", ['{"is_dont_know": "true"}', '{"a": true, "b": false}', '{}', '[true]', '{"x": 1}'])
def test_json_that_is_not_one_boolean_field_is_unclear(reply):
    assert qafilter.parse_verdict(reply) is None
