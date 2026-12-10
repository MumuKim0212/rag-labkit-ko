"""The judge: grades one answer against the golden item's reference answer and evidence (labkit.judges contract).

Registered as `rubric-v1`; chosen in the config:

    judge: {name: rubric-v1, provider: gemini, model: gemini-3.6-flash, prompt: prompts/judge_v1.md}

`provider` is a labkit_ko.providers name (default `gemini`). The judge model must differ from `answer.model`: a config
that names the same model for both is refused (labkit's step-1 check says the same).

The prompt file holds every word the model reads: a leading HTML comment (the header, not sent), the system text, a
line `=== USER ===`, then the user text. Its placeholders are exactly {question} {expected_behavior} {target_answer}
{evidence} {status} {answer}; a template missing one or naming another is refused before any call, so a field can
neither go unfilled nor reach the model as a literal `{name}`. Values are filled in one pass, so an answer that
happens to contain `{question}` is not filled again.

The reply is one JSON object {"reason": str, "correctness": 0 | 1 | 2}; the Gemini adapter asks for that schema. A
reply of any other shape raises: labkit saves no grade for that question, and the cost of that one call is not
recorded (the schema makes such a reply rare; a regrade fills the gap).

Citations are not judged here: labkit's citation measure checks them without a model. The judge sees the reference
answer and the evidence quotes, not the retrieved context: it grades correctness, not faithfulness to retrieval.
"""

import json
import re
import threading
from pathlib import Path

from labkit.judges import register_judge
from labkit.paths import project_root
from labkit.project import load_project

from .providers import get_provider, register_json_prompt
from .qagen import call

FIELDS = ("question", "expected_behavior", "target_answer", "evidence", "status", "answer")
USER_MARKER = "=== USER ==="
MAX_SCORE = 2
SCHEMA = {"type": "object",
          "properties": {"reason": {"type": "string"},
                         "correctness": {"type": "integer", "minimum": 0, "maximum": MAX_SCORE}},
          "required": ["reason", "correctness"]}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_HEADER = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)

_models: dict[tuple[str, str], object] = {}
_lock = threading.Lock()


def load_prompt(path: Path) -> tuple[str, str]:
    """(system, user template) from a prompt file; refused if the marker or the placeholders are not exactly right."""
    text = _HEADER.sub("", path.read_text(encoding="utf-8"), count=1)
    if text.count(USER_MARKER) != 1:
        raise ValueError(f"{path}: needs exactly one line {USER_MARKER!r} between the system and the user text")
    system, user = (part.strip() for part in text.split(USER_MARKER))
    found = set(_PLACEHOLDER.findall(system + "\n" + user))
    if found != set(FIELDS):
        missing, unknown = sorted(set(FIELDS) - found), sorted(found - set(FIELDS))
        raise ValueError(f"{path}: placeholders must be exactly {list(FIELDS)}; missing {missing}, unknown {unknown}")
    return system, user


def fill(template: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda m: values[m.group(1)], template)


def item_values(item: dict, run: dict) -> dict[str, str]:
    answerable = item.get("answerable", True)
    behavior = item.get("expected_behavior") or ("answer_with_citation" if answerable else "abstain")
    evidence = item.get("evidence") or []
    target = (item.get("target_answer") or "").strip()
    return {"question": item["question"].strip(), "expected_behavior": behavior,
            "target_answer": target or "(none: the documents do not answer this question)",
            "evidence": "\n".join(f"- {q.strip()}" for q in evidence) or "(none)",
            "status": str(run.get("status") or "(none)"),
            "answer": (run.get("answer") or "").strip() or "(empty)"}


def parse_grade(text: str) -> tuple[int, str]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError(f"judge reply is not JSON: {text[:200]!r}") from None
    if not isinstance(value, dict):
        raise ValueError(f"judge reply is not a JSON object: {text[:200]!r}")
    score, reason = value.get("correctness"), value.get("reason")
    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= MAX_SCORE:
        raise ValueError(f"judge correctness must be a whole number 0..{MAX_SCORE}: {text[:200]!r}")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(f"judge reply has no reason: {text[:200]!r}")
    return score, reason.strip()


def _model(provider: str, model: str):
    with _lock:  # one adapter (and one API client) per model, shared by grading threads
        if (provider, model) not in _models:
            _models[(provider, model)] = get_provider(provider, model)
        return _models[(provider, model)]


@register_judge("rubric-v1")
def grade(item: dict, run: dict, cfg: dict) -> dict:
    judge = cfg.get("judge") or {}
    model, prompt = judge.get("model"), judge.get("prompt")
    if not model or not prompt:
        raise ValueError("judge.model and judge.prompt must be set in the config")
    if model == (cfg.get("answer") or {}).get("model"):
        raise ValueError(f"the judge model {model!r} is also the answer model: the judge must differ")
    root = project_root()
    max_score = load_project(root)["max_score"]
    if max_score != MAX_SCORE:
        raise ValueError(f"rubric-v1 scores 0..{MAX_SCORE}; labkit.yaml max_score is {max_score}")
    system, user = load_prompt(root / prompt)
    register_json_prompt(system, SCHEMA)
    steps: dict = {"calls": []}
    messages = [{"role": "system", "content": system}, {"role": "user", "content": fill(user, item_values(item, run))}]
    text = call(_model(judge.get("provider", "gemini"), model), messages, "judge", steps, temperature=0.0)
    score, reason = parse_grade(text)
    return {"correctness": score, "reason": reason, "calls": steps["calls"]}
