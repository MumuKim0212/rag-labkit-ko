"""The Gemini adapter, against a stand-in client (no network): message mapping, usage, JSON for the filters, and the
cases that must stop instead of giving a quiet wrong result."""

import json
from types import SimpleNamespace

import pytest

from labkit_ko import providers
from labkit_ko.qagen import PROMPTS


class FakeModels:
    def __init__(self, response):
        self.response, self.requests = response, []

    def generate_content(self, model, contents, config):
        self.requests.append({"model": model, "contents": contents, "config": config})
        return self.response


def response(text="답", prompt=40, candidates=5, thoughts=None, version="gemini-3.5-flash-lite", finish="STOP"):
    usage = SimpleNamespace(prompt_token_count=prompt, candidates_token_count=candidates, thoughts_token_count=thoughts,
                            tool_use_prompt_token_count=None)
    candidate = SimpleNamespace(finish_reason=SimpleNamespace(name=finish))
    return SimpleNamespace(text=text, usage_metadata=usage, model_version=version, candidates=[candidate])


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def make(resp):
        models = FakeModels(resp)
        monkeypatch.setattr(providers, "_gemini_client", lambda: SimpleNamespace(models=models))
        return providers.get_provider("gemini", "gemini-3.5-flash-lite"), models
    return make


def test_system_goes_to_system_instruction_and_assistant_turns_become_model_turns(gemini):
    complete, models = gemini(response())
    complete([{"role": "system", "content": "S"}, {"role": "user", "content": "U1"},
              {"role": "assistant", "content": "A1"}, {"role": "user", "content": "U2"}], 0.0)
    req = models.requests[0]
    assert req["config"].system_instruction == "S" and req["config"].temperature == 0.0
    assert [(c.role, c.parts[0].text) for c in req["contents"]] == [("user", "U1"), ("model", "A1"), ("user", "U2")]
    assert req["config"].thinking_config.thinking_level.name == "MINIMAL"


def test_output_tokens_include_the_thinking_tokens_gemini_counts_apart(gemini):
    # Measured 2026-12-01: candidates 3, thoughts 418, total 462 = prompt 41 + 3 + 418. labkit bills output incl. thinking.
    complete, _ = gemini(response(prompt=41, candidates=3, thoughts=418))
    reply = complete([{"role": "user", "content": "q"}], 0.0)
    assert (reply.input_tokens, reply.output_tokens, reply.thinking_tokens) == (41, 421, 418)
    assert reply.model == "gemini-3.5-flash-lite"


@pytest.mark.parametrize("kind", ["dontknow_filter", "passage_dependency"])
def test_filter_prompts_ask_for_a_one_boolean_json_object(gemini, kind):
    complete, models = gemini(response(text='{"verdict": false}'))
    system = PROMPTS["filter"][kind]["ko"][0]["content"]
    complete([{"role": "system", "content": system}, {"role": "user", "content": "x"}], 0.0)
    config = models.requests[0]["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema["required"] == ["verdict"]


@pytest.mark.parametrize("system,field", [
    (PROMPTS["query"]["factoid_single_hop"]["ko"][0]["content"], "query"),
    (PROMPTS["query"]["concept_completion"]["en"][0]["content"], "query"),
    (PROMPTS["gen_gt"]["basic"]["ko"], "answer"),
    (PROMPTS["gen_gt"]["concise"]["en"], "answer")])
def test_questions_and_answers_come_back_as_one_string_field_like_autorags_structured_output(gemini, system, field):
    # AutoRAG's OpenAI path parsed Response(query: str) / Response(answer: str). In plain text, 2 of 7 real drafts
    # (2026-12-01) came back as a bulleted list of several questions.
    complete, models = gemini(response(text=json.dumps({field: "  한 문장  "}, ensure_ascii=False)))
    reply = complete([{"role": "system", "content": system}, {"role": "user", "content": "x"}], 0.0)
    config = models.requests[0]["config"]
    assert config.response_mime_type == "application/json" and config.response_json_schema["required"] == [field]
    assert reply.text == "한 문장"


@pytest.mark.parametrize("text", ['not json', '{"other": "x"}', '{"query": 3}', '{"query": ""}'])
def test_a_reply_without_the_field_is_refused_and_still_recorded(gemini, text):
    from labkit_ko.qagen import call

    complete, _ = gemini(response(text=text, prompt=20, candidates=6))
    steps: dict = {}
    system = PROMPTS["query"]["factoid_single_hop"]["ko"][0]["content"]
    with pytest.raises(RuntimeError, match="query"):
        call(complete, [{"role": "system", "content": system}, {"role": "user", "content": "x"}], "qagen.query", steps, 0.0)
    assert len(steps["calls"]) == 1


def test_other_prompts_get_plain_text(gemini):
    complete, models = gemini(response())
    complete([{"role": "system", "content": "anything else"}, {"role": "user", "content": "x"}], 0.0)
    assert models.requests[0]["config"].response_mime_type is None


def test_a_reply_from_another_model_is_refused(gemini):
    # Google routes some deprecated ids to newer models (gemini-2.5-flash -> gemini-3.5-flash-lite from 2026-12-01).
    complete, _ = gemini(response(version="gemini-3.8-flash"))
    with pytest.raises(RuntimeError, match="gemini-3.8-flash"):
        complete([{"role": "user", "content": "q"}], 0.0)


def test_an_empty_or_stopped_reply_is_refused_not_kept_as_an_empty_question(gemini):
    complete, _ = gemini(response(text=None, finish="SAFETY"))
    with pytest.raises(RuntimeError, match="SAFETY"):
        complete([{"role": "user", "content": "q"}], 0.0)


def test_a_missing_key_is_refused_before_any_call(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(providers, "setup_env", lambda: None)  # no .env loading in this test
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        providers.get_provider("gemini", "gemini-3.5-flash-lite")([{"role": "user", "content": "q"}], 0.0)


def test_the_adapter_reports_its_settings_for_the_draft_summary(gemini):
    complete, _ = gemini(response())
    assert complete.settings == {"thinking_level": "minimal"}


def test_a_refused_reply_is_still_recorded_because_it_was_billed(gemini):
    from labkit_ko.qagen import call

    complete, _ = gemini(response(version="gemini-3.8-flash", prompt=30, candidates=4))
    steps: dict = {}
    with pytest.raises(RuntimeError):
        call(complete, [{"role": "user", "content": "q"}], "qagen.query", steps, 0.0)
    assert [(c["node"], c["input_tokens"], c["output_tokens"]) for c in steps["calls"]] == [("qagen.query", 30, 4)]


def test_threads_that_call_at_once_share_one_client(monkeypatch):
    # dev_000_baseline (2026-12-10): 4 threads made their first call together, each made a client, and a replaced
    # client was closed under the thread still using it ("Cannot send a request, as the client has been closed").
    import threading
    import time
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    made, models = [], FakeModels(response())

    def slow_client():
        time.sleep(0.05)  # creating a real client takes time, which opens the window
        made.append(1)
        return SimpleNamespace(models=models)
    monkeypatch.setattr(providers, "_gemini_client", slow_client)
    complete = providers.get_provider("gemini", "gemini-3.5-flash-lite")
    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        complete([{"role": "user", "content": "q"}], 0.0)
    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(made) == 1 and len(models.requests) == 8


class FlakyModels:
    """Raises the given errors in order, then returns the response."""

    def __init__(self, errors_first, resp):
        self.errors, self.resp, self.calls = list(errors_first), resp, 0

    def generate_content(self, model, contents, config):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return self.resp


def api_error(kind, code, status):
    from google.genai import errors

    return getattr(errors, kind)(code, {"error": {"code": code, "message": "test", "status": status}})


@pytest.fixture
def flaky(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    waits = []
    monkeypatch.setattr(providers, "_sleep", waits.append)

    def make(errors_first, resp=None):
        models = FlakyModels(errors_first, resp or response())
        monkeypatch.setattr(providers, "_gemini_client", lambda: SimpleNamespace(models=models))
        return providers.get_provider("gemini", "gemini-3.5-flash-lite"), models, waits
    return make


def test_a_503_or_429_is_retried_with_backoff_and_the_reply_kept(flaky):
    http = providers._http_modules()[0]  # the HTTP library google-genai uses here

    complete, models, waits = flaky([api_error("ServerError", 503, "UNAVAILABLE"),
                                     api_error("ClientError", 429, "RESOURCE_EXHAUSTED"),
                                     http.ConnectError("reset")])
    reply = complete([{"role": "user", "content": "q"}], 0.0)
    assert reply.text == "답" and models.calls == 4 and waits == [1, 2, 4]


def test_a_bad_request_is_not_retried(flaky):
    from google.genai import errors

    complete, models, waits = flaky([api_error("ClientError", 400, "INVALID_ARGUMENT")])
    with pytest.raises(errors.ClientError):
        complete([{"role": "user", "content": "q"}], 0.0)
    assert models.calls == 1 and waits == []


def test_a_transient_error_that_lasts_raises_after_the_last_attempt(flaky):
    from google.genai import errors

    complete, models, waits = flaky([api_error("ServerError", 503, "UNAVAILABLE")] * providers.GEMINI_ATTEMPTS)
    with pytest.raises(errors.ServerError):
        complete([{"role": "user", "content": "q"}], 0.0)
    assert models.calls == providers.GEMINI_ATTEMPTS and waits == [1, 2, 4, 8]
