"""Golden-set drafts from chunks: a question and an answer per sampled chunk, using AutoRAG's prompts (en, ko).

The prompts are AutoRAG's, dumped verbatim into autorag_prompts.json (third_party/autorag/README.md); the calls are
rewritten, not copied. AutoRAG's `query_gen_openai_base` appends the user message to the prompt list it was given,
and `factoid_query_gen` passes the module-level list, so the N-th question was generated from the text of all N-1
earlier chunks as well while its `retrieval_gt` named only the N-th. Its OpenAI `concept_completion_query_gen` also
passes the factoid prompt, so the concept prompt was never used on that path. Here every call builds a new
two-message list from the prompt of the kind asked for, and `tests/test_qagen.py` checks both.

Question kinds: `factoid_single_hop`, `concept_completion` (one chunk each). `two_hop_incremental` is in the JSON
but not called: it needs two chunks and its prompt is a few-shot exchange, a design of its own. Answer styles:
`basic`, `concise`.

The model is a parameter: `complete(messages, temperature) -> Reply`. This module calls no provider itself, so it
runs in tests with a fake, and any SDK can be plugged in by a small adapter that returns the token usage the
provider reports. Every call is recorded with labkit.cost.record_call (node `qagen.query` / `qagen.answer`).

A draft is not a golden item. It has no `split`, so labkit refuses it if it is listed in `golden.files`. A person
picks the verbatim `evidence` from `evidence_candidate`, checks the answer against the page, sets `split`, and adds
the unanswerable questions; labkit_ko.qafilter sorts drafts for that review without dropping any. Then
`labkit golden-check`.

Text from the corpus goes into the prompt between <|text_start|> and <|text_end|> (AutoRAG does this for answers only;
here for questions too). That does not make a hostile document safe: the human review is the guard.
"""

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from labkit.cost import record_call

PROMPTS = json.loads((Path(__file__).with_name("autorag_prompts.json")).read_text(encoding="utf-8"))
QUESTION_KINDS = ("factoid_single_hop", "concept_completion")
ANSWER_STYLES = ("basic", "concise")
LANGS = ("en", "ko")


@dataclass
class Reply:
    """What an adapter returns for one call, with the usage the provider reported. `output_tokens` includes
    `thinking_tokens` (billed as output; labkit.cost.record_call), so it can never be smaller."""
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float = 0.0
    thinking_tokens: int = 0

    def __post_init__(self):
        if self.output_tokens < self.thinking_tokens:
            raise ValueError(f"output_tokens {self.output_tokens} < thinking_tokens {self.thinking_tokens}: "
                             "output_tokens must include the thinking tokens")


Complete = Callable[[list[dict], float], Reply]


def _check(value: str, allowed: tuple, what: str) -> None:
    if value not in allowed:
        raise ValueError(f"unknown {what} {value!r}; choose from {list(allowed)}")


def _text_block(text: str) -> str:
    return f"Text:\n<|text_start|>\n{text}\n<|text_end|>"


def question_messages(chunk_text: str, kind: str = "factoid_single_hop", lang: str = "ko") -> list[dict]:
    _check(kind, QUESTION_KINDS, "question kind")
    _check(lang, LANGS, "lang")
    (system,) = PROMPTS["query"][kind][lang]  # one system message for these kinds
    return [{"role": "system", "content": system["content"]},
            {"role": "user", "content": f"{_text_block(chunk_text)}\n\nGenerated Question from the Text:\n"}]


def answer_messages(chunk_text: str, question: str, style: str = "basic", lang: str = "ko") -> list[dict]:
    _check(style, ANSWER_STYLES, "answer style")
    _check(lang, LANGS, "lang")
    return [{"role": "system", "content": PROMPTS["gen_gt"][style][lang]},
            {"role": "user", "content": f"{_text_block(chunk_text)}\n\nQuestion:\n{question}\n\nAnswer:"}]


class UnusableReply(RuntimeError):
    """An adapter refuses a reply it was billed for (another model answered, no text): `reply` holds its usage."""

    def __init__(self, message: str, reply: Reply):
        super().__init__(message)
        self.reply = reply


def _record(steps: dict, node: str, reply: Reply) -> None:
    record_call(steps, node=node, model=reply.model, input_tokens=reply.input_tokens,
                output_tokens=reply.output_tokens, thinking_tokens=reply.thinking_tokens, seconds=reply.seconds)


def call(complete: Complete, messages: list[dict], node: str, steps: dict, temperature: float) -> str:
    """One model call, recorded in steps["calls"] (a refused but billed reply too); returns the reply text, stripped."""
    try:
        reply = complete(messages, temperature)
    except UnusableReply as e:
        _record(steps, node, e.reply)
        raise
    _record(steps, node, reply)
    return reply.text.strip()


def draft_id(chunk_id: str, kind: str = "factoid_single_hop") -> str:
    key = chunk_id if kind == "factoid_single_hop" else f"{kind}:{chunk_id}"  # factoid ids as before
    return "G" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def draft(chunks: list[dict], n: int, seed: int, complete: Complete, steps: dict, temperature: float = 0.0,
          set_name: str = "generated", kind: str = "factoid_single_hop", style: str = "basic",
          lang: str = "ko") -> list[dict]:
    """Sample n chunks with a fixed seed and draft one question and answer for each."""
    _check(kind, QUESTION_KINDS, "question kind")
    _check(style, ANSWER_STYLES, "answer style")
    _check(lang, LANGS, "lang")
    if n > len(chunks):
        raise ValueError(f"asked for {n} drafts from {len(chunks)} chunks")
    picked = random.Random(seed).sample(chunks, n)
    drafts = []
    for chunk in picked:
        question = call(complete, question_messages(chunk["content"], kind, lang), "qagen.query", steps, temperature)
        answer = call(complete, answer_messages(chunk["content"], question, style, lang), "qagen.answer", steps,
                      temperature)
        drafts.append({"qid": draft_id(chunk["chunk_id"], kind), "set": set_name, "question": question,
                       "answerable": True, "expected_behavior": "answer_with_citation", "target_answer": answer,
                       "evidence": [], "evidence_candidate": chunk["content"],
                       "targets": [{"file": chunk["source"], "page": chunk["page"]}],
                       "source_chunk": chunk["chunk_id"], "question_kind": kind, "answer_style": style,
                       "note": f"draft (seed {seed}): pick evidence, set split"})
    return drafts
