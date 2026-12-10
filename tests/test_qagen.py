"""The rewritten question/answer calls: one fresh two-message list per call, every call recorded, drafts labkit
refuses to load as golden items until a person finishes them."""

import json

import pytest

from labkit.golden import read_golden_file
from labkit_ko import qagen
from labkit_ko.qagen import Reply

CHUNKS = [{"chunk_id": f"doc.pdf#p{i}#c0", "source": "doc.pdf", "page": i, "content": f"{i}번 문서의 내용이다."}
          for i in range(1, 6)]


class FakeModel:
    """Records what each call sent; answers with a fixed text and usage."""

    def __init__(self):
        self.sent: list[list[dict]] = []

    def __call__(self, messages, temperature):
        self.sent.append([dict(m) for m in messages])
        return Reply(text=" 질문 또는 답 ", model="fake-model", input_tokens=100, output_tokens=10, seconds=0.1)


def test_every_call_sends_exactly_two_messages_and_only_its_own_chunk():
    # AutoRAG's factoid_query_gen appended to the shared prompt list: calls sent 2, 3, 4, ... messages.
    model = FakeModel()
    drafts = qagen.draft(CHUNKS, n=4, seed=7, complete=model, steps={})
    assert [len(m) for m in model.sent] == [2] * 8  # 4 questions + 4 answers
    for i, d in enumerate(drafts):
        question_call, answer_call = model.sent[2 * i], model.sent[2 * i + 1]
        own = d["evidence_candidate"]
        assert own in question_call[1]["content"] and own in answer_call[1]["content"]
        others = [c["content"] for c in CHUNKS if c["content"] != own]
        assert not any(o in question_call[1]["content"] for o in others)


def test_the_shared_prompts_are_not_changed_by_calls():
    before = json.dumps(qagen.PROMPTS, ensure_ascii=False)
    qagen.draft(CHUNKS, n=3, seed=1, complete=FakeModel(), steps={})
    assert json.dumps(qagen.PROMPTS, ensure_ascii=False) == before


def test_every_call_is_recorded_for_labkit_costing():
    steps: dict = {}
    qagen.draft(CHUNKS, n=2, seed=1, complete=FakeModel(), steps=steps)
    assert [c["node"] for c in steps["calls"]] == ["qagen.query", "qagen.answer"] * 2
    assert all(c["model"] == "fake-model" and c["input_tokens"] == 100 and c["output_tokens"] == 10
               for c in steps["calls"])


def test_the_sample_and_the_qids_repeat_for_one_seed():
    one = qagen.draft(CHUNKS, n=3, seed=42, complete=FakeModel(), steps={})
    two = qagen.draft(CHUNKS, n=3, seed=42, complete=FakeModel(), steps={})
    assert [d["qid"] for d in one] == [d["qid"] for d in two]
    assert [d["source_chunk"] for d in one] == [d["source_chunk"] for d in two]


def test_drafts_carry_page_targets_and_no_split_so_labkit_refuses_them_unfinished(tmp_path):
    drafts = qagen.draft(CHUNKS, n=2, seed=3, complete=FakeModel(), steps={})
    assert all(d["targets"] == [{"file": "doc.pdf", "page": int(d["source_chunk"].split("#p")[1].split("#")[0])}]
               for d in drafts)
    path = tmp_path / "draft.jsonl"
    path.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in drafts), encoding="utf-8")
    with pytest.raises(ValueError, match="split"):
        read_golden_file(path)


def test_more_drafts_than_chunks_is_refused():
    with pytest.raises(ValueError):
        qagen.draft(CHUNKS, n=6, seed=0, complete=FakeModel(), steps={})


@pytest.mark.parametrize("kind", qagen.QUESTION_KINDS)
@pytest.mark.parametrize("lang", qagen.LANGS)
def test_each_question_kind_uses_its_own_prompt(kind, lang):
    # AutoRAG's OpenAI concept_completion_query_gen sent the factoid prompt.
    model = FakeModel()
    qagen.draft(CHUNKS, n=1, seed=0, complete=model, steps={}, kind=kind, lang=lang)
    assert model.sent[0][0]["content"] == qagen.PROMPTS["query"][kind][lang][0]["content"]
    assert len(model.sent[0]) == 2


@pytest.mark.parametrize("style", qagen.ANSWER_STYLES)
def test_each_answer_style_uses_its_own_prompt(style):
    model = FakeModel()
    drafts = qagen.draft(CHUNKS, n=1, seed=0, complete=model, steps={}, style=style, lang="en")
    assert model.sent[1][0]["content"] == qagen.PROMPTS["gen_gt"][style]["en"]
    assert drafts[0]["answer_style"] == style


def test_factoid_and_concept_drafts_of_one_chunk_get_different_qids():
    factoid = qagen.draft(CHUNKS, n=1, seed=0, complete=FakeModel(), steps={})
    concept = qagen.draft(CHUNKS, n=1, seed=0, complete=FakeModel(), steps={}, kind="concept_completion")
    assert factoid[0]["source_chunk"] == concept[0]["source_chunk"] and factoid[0]["qid"] != concept[0]["qid"]


@pytest.mark.parametrize("bad", [{"kind": "two_hop_incremental"}, {"style": "long"}, {"lang": "ja"}])
def test_kinds_styles_and_languages_that_are_not_wired_are_refused(bad):
    with pytest.raises(ValueError, match="unknown"):
        qagen.draft(CHUNKS, n=1, seed=0, complete=FakeModel(), steps={}, **bad)


def test_the_dump_holds_every_prompt_that_was_asked_for():
    p = qagen.PROMPTS
    for lang in ("en", "ko"):
        assert [m["role"] for m in p["query"]["two_hop_incremental"][lang]] == ["system", "user", "assistant"]
        for kind in ("factoid_single_hop", "concept_completion"):
            assert [m["role"] for m in p["query"][kind][lang]] == ["system"]
        for kind in ("dontknow_filter", "passage_dependency"):
            assert [m["role"] for m in p["filter"][kind][lang]] == ["system"]
        assert all(p["gen_gt"][style][lang] for style in ("basic", "concise"))
        assert p["dont_know_phrases"][lang]


def test_thinking_tokens_are_recorded_and_counted_in_output():
    # labkit.cost.record_call: output_tokens must include thinking tokens, which are billed as output.
    steps: dict = {}
    reply = lambda m, t: Reply(text="x", model="m", input_tokens=10, output_tokens=7, thinking_tokens=5)  # noqa: E731
    qagen.call(reply, [{"role": "user", "content": "q"}], "n", steps, 0.0)
    assert steps["calls"][0]["thinking_tokens"] == 5 and steps["calls"][0]["output_tokens"] == 7


def test_a_reply_whose_output_tokens_leave_out_its_thinking_is_refused():
    with pytest.raises(ValueError, match="thinking"):
        Reply(text="x", model="m", input_tokens=10, output_tokens=3, thinking_tokens=5)
