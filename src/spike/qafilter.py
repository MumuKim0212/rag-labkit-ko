"""Sort golden-set drafts for review with AutoRAG's two QA filters, without dropping any draft.

The prompts are AutoRAG's, dumped verbatim into autorag_prompts.json (FILTER_PROMPT["dontknow_filter"],
FILTER_PROMPT["passage_dependency"]; the phrase lists of the rule-based filter too). The calls are rewritten:

- AutoRAG's filters return False to drop a row (`QA.batch_filter`). The don't-know filter drops exactly the drafts
  whose answer says the chunk does not answer the question; labkit needs such questions (`answerable: false`,
  near misses). Here every draft lands in one bucket: `keep`, `dontknow`, `passage_dependent` or `unclear`.
- AutoRAG's llama_index path decides with `"true" in reply.lower()`, so "not true" or "True or False?" counts as
  True. Here the reply must be `true` or `false` (case, spaces and one trailing period ignored), or a JSON object
  with one boolean field (AutoRAG's OpenAI path used structured output {"is_dont_know": bool}; an adapter that asks
  for JSON gets fewer unclear replies); anything else is `unclear`, for a person to decide.
- One call per question, a new two-message list each time ([system, user]); every call is recorded with
  labkit.cost.record_call (node `qafilter.dontknow` / `qafilter.passage_dependency`).

Both filters run on every draft, and the verdicts are kept on the draft (`filter`). The bucket is the first that
applies, in this order: unclear (a reply that is not true/false), dontknow (the model or the phrase rule says so),
passage_dependent, keep. A `dontknow` draft is a candidate for the
unanswerable set, not one already: a person checks the page, then sets `answerable: false` and empties the targets.
"""

import json

from .qagen import Complete, LANGS, PROMPTS, call

BUCKETS = ("keep", "dontknow", "passage_dependent", "unclear")


def dontknow_messages(answer: str, lang: str = "ko") -> list[dict]:
    (system,) = PROMPTS["filter"]["dontknow_filter"][lang]
    return [{"role": "system", "content": system["content"]}, {"role": "user", "content": answer}]


def passage_dependency_messages(question: str, lang: str = "ko") -> list[dict]:
    (system,) = PROMPTS["filter"]["passage_dependency"][lang]
    return [{"role": "system", "content": system["content"]},
            {"role": "user", "content": f"Question: {question}\nIs this the question passage dependent?"}]


def parse_verdict(text: str) -> bool | None:
    """True / False for a reply that is exactly `true` or `false`, or a JSON object with one boolean field (as
    AutoRAG's structured output {"is_dont_know": bool}); None for anything else."""
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            value = json.loads(stripped)
        except json.JSONDecodeError:
            return None
        if isinstance(value, dict) and len(value) == 1:
            (field,) = value.values()
            return field if isinstance(field, bool) else None
        return None
    word = stripped.lower().removesuffix(".").strip()
    return {"true": True, "false": False}.get(word)


def dontknow_by_rule(answer: str, lang: str = "ko") -> bool:
    """AutoRAG's rule-based check: the answer contains one of the don't-know phrases. No model call."""
    return any(phrase in answer for phrase in PROMPTS["dont_know_phrases"][lang])


def sort_drafts(drafts: list[dict], complete: Complete, steps: dict, lang: str = "ko",
                temperature: float = 0.0) -> dict[str, list[dict]]:
    if lang not in LANGS:
        raise ValueError(f"unknown lang {lang!r}; choose from {list(LANGS)}")
    buckets: dict[str, list[dict]] = {b: [] for b in BUCKETS}
    for d in drafts:
        dontknow_reply = call(complete, dontknow_messages(d["target_answer"], lang), "qafilter.dontknow", steps,
                              temperature)
        dependent_reply = call(complete, passage_dependency_messages(d["question"], lang),
                               "qafilter.passage_dependency", steps, temperature)
        verdicts = {"dontknow": parse_verdict(dontknow_reply), "passage_dependent": parse_verdict(dependent_reply),
                    "dontknow_by_rule": dontknow_by_rule(d["target_answer"], lang),
                    "replies": {"dontknow": dontknow_reply, "passage_dependent": dependent_reply}}
        if verdicts["dontknow"] is None or verdicts["passage_dependent"] is None:
            bucket = "unclear"
        elif verdicts["dontknow"] or verdicts["dontknow_by_rule"]:
            bucket = "dontknow"
        elif verdicts["passage_dependent"]:
            bucket = "passage_dependent"
        else:
            bucket = "keep"
        buckets[bucket].append({**d, "filter": verdicts, "review": bucket})
    return buckets
