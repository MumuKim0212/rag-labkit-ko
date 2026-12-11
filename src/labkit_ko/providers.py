"""Model adapters for labkit_ko.qagen / labkit_ko.qafilter: a name -> a `complete(messages, temperature) -> Reply` function.

- `fake`: a deterministic stand-in for dry runs and tests, which calls nothing.
- `gemini`: Google's Gemini API through the google-genai SDK; the key is GEMINI_API_KEY (.env, labkit.env).
  * System messages go to `system_instruction`, assistant turns become `model` turns.
  * Thinking is pinned to `minimal` (GEMINI_THINKING_LEVEL; the default of gemini-3.5-flash-lite, written out so a
    changed default cannot change the drafts); `complete.settings` reports it for the draft summary.
  * Usage: Gemini's `candidates_token_count` leaves out `thoughts_token_count` (measured 2026-12-01: prompt 41,
    candidates 3, thoughts 418, total 462), while labkit counts thinking inside output_tokens. So output_tokens =
    candidates + thoughts, thinking_tokens = thoughts.
  * JSON output with one field, as AutoRAG's OpenAI path asked for structured output: questions `{"query": str}`
    and answers `{"answer": str}` (the string is returned as the reply text; in plain text 2 of 7 real drafts came
    back as a list of several questions), filters `{"verdict": bool}` (labkit_ko.qafilter.parse_verdict reads the JSON).
    A reply without the field is refused (and still recorded: it was billed).
  * Refused instead of kept quietly: a reply whose `model_version` is another model (Google routes some deprecated
    ids to newer models), and a reply with no text (a safety stop, a length stop), naming the finish reason.
  * Transient API errors are retried (`with_retry`, also used by the embedding adapter): HTTP 429, 500, 502, 503,
    504 and connection or timeout errors, up to GEMINI_ATTEMPTS calls with 1, 2, 4, 8 s between them (the API answered 503 while card 006's run 2 was graded,
    2026-12-11, and the batch had to be rerun by hand). Any other error (a bad request, a missing key, a refused
    reply) raises at once. A failed attempt returned no reply, so there is nothing to record or bill; `seconds` is
    the successful call's own time.

A further provider is one function registered here (WORKFLOW.md "Project facts" names the models): it sends the messages,
reads the API key with labkit.env.require_env, and returns a Reply with the token usage the provider reported (never
an estimate), `output_tokens` including any thinking tokens. Asking the provider for JSON or structured output
for the filters ({"is_dont_know": bool}) gives fewer `unclear` verdicts (labkit_ko.qafilter.parse_verdict reads both).

    @register_provider("my-api")
    def make_my_api(model: str) -> Complete:
        def complete(messages, temperature):
            ...
            return Reply(text=..., model=model, input_tokens=..., output_tokens=..., seconds=...)
        return complete
"""

import json
import threading
import time
from typing import Callable

from .qagen import PROMPTS, Complete, Reply, UnusableReply

PROVIDERS: dict[str, Callable[[str], Complete]] = {}


def register_provider(name: str):
    def wrap(factory):
        if name in PROVIDERS:
            raise ValueError(f"provider {name!r} is registered twice")
        PROVIDERS[name] = factory
        return factory
    return wrap


def get_provider(name: str, model: str) -> Complete:
    if name not in PROVIDERS:
        raise ValueError(f"unknown provider {name!r}; registered: {sorted(PROVIDERS)} (add one in labkit_ko/providers.py)")
    return PROVIDERS[name](model)


_FILTER_SYSTEMS = {m["content"] for kind in PROMPTS["filter"].values() for msgs in kind.values() for m in msgs}


@register_provider("fake")
def make_fake(model: str = "fake-model") -> Complete:
    """Questions and answers made from the text itself; every filter verdict `False`. Usage counts characters / 2."""

    def complete(messages: list[dict], temperature: float) -> Reply:
        system, user = messages[0]["content"], messages[-1]["content"]
        if system in _FILTER_SYSTEMS:
            text = "False"
        else:
            block = user.split("<|text_start|>", 1)[-1].split("<|text_end|>", 1)[0].strip()
            first = block.split(". ")[0].strip()[:60]
            text = f"{first}?" if "Question:" not in user else first
        chars = sum(len(m["content"]) for m in messages)
        return Reply(text=text, model=model, input_tokens=chars // 2, output_tokens=max(1, len(text) // 2))

    return complete


GEMINI_THINKING_LEVEL = "minimal"


def _one_field(name: str, kind: str) -> dict:
    return {"type": "object", "properties": {name: {"type": kind}}, "required": [name]}


_QUESTION_SYSTEMS = {m["content"] for kind in PROMPTS["query"].values() for msgs in kind.values() for m in msgs
                     if m["role"] == "system"}
_ANSWER_SYSTEMS = {text for style in PROMPTS["gen_gt"].values() for text in style.values()}


_JSON_SYSTEMS: dict[str, dict] = {}


def register_json_prompt(system: str, schema: dict) -> None:
    """A system prompt whose reply must be a JSON object of this schema; the adapter returns the JSON text as is.
    labkit_ko.judge registers the judge prompt this way (the prompt lives in a file, not in autorag_prompts.json)."""
    _JSON_SYSTEMS[system] = schema


def _schema_for(system: str | None) -> tuple[dict | None, str | None]:
    """The JSON schema for a prompt, and the string field to return as the reply text (None: return the JSON)."""
    if system in _JSON_SYSTEMS:
        return _JSON_SYSTEMS[system], None
    if system in _FILTER_SYSTEMS:
        return _one_field("verdict", "boolean"), None
    if system in _QUESTION_SYSTEMS:
        return _one_field("query", "string"), "query"  # AutoRAG: Response(query: str)
    if system in _ANSWER_SYSTEMS:
        return _one_field("answer", "string"), "answer"  # AutoRAG: Response(answer: str)
    return None, None


def setup_env() -> None:
    from labkit.env import setup

    setup()


GEMINI_ATTEMPTS = 5
TRANSIENT_HTTP = {429, 500, 502, 503, 504}
_sleep = time.sleep  # replaced in tests


def is_transient(e: Exception) -> bool:
    """An error worth retrying: an API error with a transient HTTP code, or a connection or timeout error."""
    from google.genai import errors

    if isinstance(e, errors.APIError):
        return e.code in TRANSIENT_HTTP
    transport = tuple(m.TransportError for m in _http_modules())  # connection resets, timeouts, protocol errors
    return isinstance(e, transport + (TimeoutError, ConnectionError))


def with_retry(call: Callable):
    """`call()` with transient errors retried (GEMINI_ATTEMPTS calls, waits 1, 2, 4, 8 s); returns (result, seconds of
    the successful call). The google-genai SDK retries nothing unless HttpRetryOptions is set, so this is the only
    retry. Used by every Gemini call: answers, judge, drafts (make_gemini) and embeddings (labkit_ko.embeddings)."""
    for attempt in range(GEMINI_ATTEMPTS):
        start = time.perf_counter()
        try:
            result = call()
            return result, time.perf_counter() - start
        except Exception as e:
            if attempt == GEMINI_ATTEMPTS - 1 or not is_transient(e):
                raise
            _sleep(2 ** attempt)
    raise AssertionError("unreachable")


def _http_modules() -> list:
    """The HTTP libraries google-genai may use: httpx2 in the installed version, httpx in others."""
    found = []
    for name in ("httpx2", "httpx"):
        try:
            found.append(__import__(name))
        except ImportError:
            pass
    return found


def _gemini_client():
    from google import genai
    from labkit.env import require_env

    setup_env()
    return genai.Client(api_key=require_env("GEMINI_API_KEY"))


@register_provider("gemini")
def make_gemini(model: str) -> Complete:
    from google.genai import types

    client = None
    lock = threading.Lock()

    def complete(messages: list[dict], temperature: float) -> Reply:
        nonlocal client
        # One client per adapter, made once: labkit calls from several threads, and a second client that replaced
        # the first closed it while another thread was using it ("the client has been closed", dev_000_baseline
        # A002/A004/A006, 2026-12-10).
        with lock:
            if client is None:
                client = _gemini_client()
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system") or None
        contents = [types.Content(role="model" if m["role"] == "assistant" else "user", parts=[types.Part(text=m["content"])])
                    for m in messages if m["role"] != "system"]
        schema, field = _schema_for(system)
        config = types.GenerateContentConfig(
            system_instruction=system, temperature=temperature,
            thinking_config=types.ThinkingConfig(thinking_level=GEMINI_THINKING_LEVEL),
            response_mime_type="application/json" if schema else None, response_json_schema=schema)
        r, seconds = with_retry(lambda: client.models.generate_content(model=model, contents=contents, config=config))
        u = r.usage_metadata
        thoughts = (u.thoughts_token_count or 0) if u else 0
        reply = Reply(text=r.text or "", model=model,
                      input_tokens=((u.prompt_token_count or 0) + (u.tool_use_prompt_token_count or 0)) if u else 0,
                      output_tokens=((u.candidates_token_count or 0) if u else 0) + thoughts, thinking_tokens=thoughts,
                      seconds=seconds)
        version = getattr(r, "model_version", None)
        if version and not version.startswith(model):
            raise UnusableReply(f"asked {model!r} but {version!r} answered (Google may route a deprecated id to another "
                                "model): pin a current model id in the pricing file and the command", reply)
        if not r.text:
            finish = r.candidates[0].finish_reason.name if r.candidates and r.candidates[0].finish_reason else "unknown"
            raise UnusableReply(f"{model} returned no text (finish reason {finish}); the call is recorded, its text "
                                "is not kept", reply)
        if field:
            try:
                value = json.loads(r.text).get(field)
            except (json.JSONDecodeError, AttributeError):
                value = None
            if not isinstance(value, str) or not value.strip():
                raise UnusableReply(f"{model} did not return a non-empty string `{field}`: {r.text[:200]!r}", reply)
            reply.text = value.strip()
        return reply

    complete.settings = {"thinking_level": GEMINI_THINKING_LEVEL}
    return complete
