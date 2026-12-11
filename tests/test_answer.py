"""The answer step of `kiwi-bm25` with a scripted model: what it sends, how it maps sources to pages, when it
abstains, and what it does with a reply it cannot use. The prompt under test is the repository's prompts/answer_v1.md."""

import copy
import json
import shutil
from pathlib import Path

import pytest

from labkit.config import load_config
from labkit.contract import check_result, plain
from labkit_ko import index, promptfile, providers
from labkit_ko.qagen import Reply, UnusableReply
from labkit_ko.system import KiwiBM25

REPO = Path(__file__).resolve().parents[1]
QUESTION = "비밀번호는 최소 몇 자여야 하나요?"


@pytest.fixture
def setup(project, monkeypatch):
    (project / "prompts").mkdir()
    shutil.copy(REPO / "prompts" / "answer_v1.md", project / "prompts" / "answer_v1.md")
    cfg = copy.deepcopy(load_config(project / "configs" / "baseline.yaml"))
    cfg["answer"] = {"provider": "scripted", "model": "answer-model", "prompt": "prompts/answer_v1.md", "temperature": 0}
    index.build(cfg)
    state = {"reply": '{"answerable": true, "answer": "8자 이상입니다.", "sources": [1]}', "sent": [], "raise": None}

    def factory(model):
        def complete(messages, temperature):
            state["sent"].append({"messages": messages, "temperature": temperature})
            reply = Reply(text=state["reply"], model=model, input_tokens=400, output_tokens=30)
            if state["raise"]:
                raise UnusableReply(state["raise"], reply)
            return reply
        return complete
    monkeypatch.setitem(providers.PROVIDERS, "scripted", factory)
    return cfg, state


def test_an_answer_passes_labkit_contract_with_its_sources_mapped_to_pages(setup):
    cfg, state = setup
    system = KiwiBM25(cfg)
    state["reply"] = '{"answerable": true, "answer": "8자 이상입니다.", "sources": [1, 3]}'
    result = system.run(QUESTION, "default")
    assert check_result(plain(result)) is None
    assert result["status"] == "answered"
    ctx = result["context"]
    assert ctx == system.retrieve(QUESTION, "default") and len(ctx) == cfg["retrieval"]["k"]
    assert result["citations"] == [{k: ctx[i][k] for k in ("chunk_id", "source", "page")} for i in (0, 2)]
    assert result["answer"] == (f"8자 이상입니다.\n\n출처: [1] {ctx[0]['source']} p.{ctx[0]['page']}; "
                                f"[3] {ctx[2]['source']} p.{ctx[2]['page']}")
    assert result["steps"]["answer_text"] == "8자 이상입니다."
    (call,) = result["steps"]["calls"]
    assert call["node"] == "answer" and call["model"] == "answer-model"
    assert result["steps"]["pool"] and result["steps"]["index_key"]


def test_the_model_reads_the_numbered_passages_with_file_and_page(setup):
    cfg, state = setup
    result = KiwiBM25(cfg).run(QUESTION, "default")
    (sent,) = state["sent"]
    system, user = sent["messages"]
    assert "<!--" not in system["content"] and "=== USER ===" not in system["content"] + user["content"]
    first = result["context"][0]
    assert f"[1] {first['source']} p.{first['page']}\n{first['content']}" in user["content"]
    assert user["content"].endswith(f"Question: {QUESTION}") and sent["temperature"] == 0.0
    assert not promptfile.PLACEHOLDER.search(system["content"] + user["content"])


def test_not_answerable_is_an_abstention_without_citations(setup):
    cfg, state = setup
    state["reply"] = '{"answerable": false, "answer": "제공된 문서에서 답을 찾을 수 없습니다.", "sources": [2]}'
    result = KiwiBM25(cfg).run(QUESTION, "default")
    assert result["status"] == "abstained" and result["citations"] == []
    assert result["answer"] == result["steps"]["answer_text"] == "제공된 문서에서 답을 찾을 수 없습니다."


def test_a_source_number_outside_the_passages_is_dropped_and_recorded(setup):
    cfg, state = setup
    state["reply"] = '{"answerable": true, "answer": "답", "sources": [0, 2, 9, 2]}'
    result = KiwiBM25(cfg).run(QUESTION, "default")
    assert [c["chunk_id"] for c in result["citations"]] == [result["context"][1]["chunk_id"]]
    assert result["steps"]["invalid_sources"] == [0, 9]
    assert result["answer"].endswith(f"출처: [2] {result['context'][1]['source']} p.{result['context'][1]['page']}")


def test_a_question_that_shares_no_word_with_the_corpus_abstains_without_a_call(setup):
    cfg, state = setup
    result = KiwiBM25(cfg).run("zzzz qqqq", "default")
    assert result["status"] == "abstained" and result["context"] == [] and state["sent"] == []
    assert result["steps"]["calls"] == [] and check_result(plain(result)) is None


@pytest.mark.parametrize("reply", ['{"answerable": "yes", "answer": "a", "sources": []}', '{"answerable": true, "answer": "", "sources": [1]}',
                                   '{"answerable": true, "answer": "a", "sources": ["1"]}', '{"answerable": true, "answer": "a"}',
                                   "8자 이상입니다.", "[1]"])
def test_a_reply_that_is_not_the_answer_object_is_a_failed_question_with_its_call_kept(setup, reply):
    cfg, state = setup
    state["reply"] = reply
    result = KiwiBM25(cfg).run(QUESTION, "default")
    assert result["status"] == "error" and "answer reply" in result["error"]
    assert len(result["steps"]["calls"]) == 1 and check_result(plain(result)) is None


def test_a_refused_reply_is_a_failed_question_and_its_billed_call_is_kept(setup):
    cfg, state = setup
    state["raise"] = "asked answer-model but another model answered"
    result = KiwiBM25(cfg).run(QUESTION, "default")
    assert result["status"] == "error" and "UnusableReply" in result["error"]
    assert result["steps"]["calls"][0]["model"] == "answer-model"


def test_a_broken_answer_prompt_stops_the_batch_before_the_first_question(setup):
    cfg, state = setup
    path = Path("prompts/answer_v1.md")
    path.write_text(path.read_text(encoding="utf-8").replace("{context}", "(passages)"), encoding="utf-8")
    ok, why = KiwiBM25(cfg).ready()
    assert not ok and "missing ['context']" in why


def test_a_retrieval_only_config_without_the_prompt_file_is_still_ready(setup):
    cfg, _ = setup
    Path("prompts/answer_v1.md").unlink()
    assert KiwiBM25(cfg).ready() == (True, "")


def test_the_gemini_adapter_is_asked_for_the_answer_schema(setup):
    cfg, _ = setup
    KiwiBM25(cfg).run(QUESTION, "default")
    system, _ = promptfile.load(Path("prompts/answer_v1.md"), ("question", "context"))
    schema, field = providers._schema_for(system)
    assert field is None and schema["required"] == ["answerable", "answer", "sources"]
