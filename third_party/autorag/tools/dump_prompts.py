"""Dump AutoRAG's QA prompts (en, ko) verbatim to JSON. Run with a venv where AutoRAG (commit in ../README.md) is
installed, not this project's, and -I:

    <autorag-venv>/python -I third_party/autorag/tools/dump_prompts.py src/labkit_ko/autorag_prompts.json

Messages are written as {"role", "content"}; plain strings stay strings. Also writes the phrase lists of the
rule-based don't-know filter. `--verify <file>` re-reads a dump and checks every text against the live objects.
"""

import json
import sys

from autorag.data.qa.filter.dontknow import dont_know_phrases
from autorag.data.qa.filter.prompt import FILTER_PROMPT
from autorag.data.qa.generation_gt.prompt import GEN_GT_SYSTEM_PROMPT
from autorag.data.qa.query.prompt import QUERY_GEN_PROMPT

LANGS = ("en", "ko")
SOURCE = {
    "query": "autorag/data/qa/query/prompt.py QUERY_GEN_PROMPT",
    "gen_gt": "autorag/data/qa/generation_gt/prompt.py GEN_GT_SYSTEM_PROMPT",
    "filter": "autorag/data/qa/filter/prompt.py FILTER_PROMPT",
    "dont_know_phrases": "autorag/data/qa/filter/dontknow.py dont_know_phrases",
}


def messages(value):
    return [{"role": m.role.value, "content": m.content} for m in value]


def build() -> dict:
    return {
        "source": "AutoRAG legacy, commit 4b71027 (2026-11-27), https://github.com/Marker-Inc-Korea/AutoRAG",
        "license": "Apache-2.0, Copyright (c) 2025 NomaDamas / Marker Inc.; see third_party/autorag/LICENSE",
        "files": SOURCE,
        "query": {kind: {lang: messages(QUERY_GEN_PROMPT[kind][lang]) for lang in LANGS}
                  for kind in ("factoid_single_hop", "concept_completion", "two_hop_incremental")},
        "gen_gt": {style: {lang: GEN_GT_SYSTEM_PROMPT[style][lang] for lang in LANGS} for style in ("basic", "concise")},
        "filter": {kind: {lang: messages(FILTER_PROMPT[kind][lang]) for lang in LANGS}
                   for kind in ("dontknow_filter", "passage_dependency")},
        "dont_know_phrases": {lang: list(dont_know_phrases[lang]) for lang in LANGS},
    }


def main(argv: list[str]) -> int:
    if argv[0] == "--verify":
        with open(argv[1], encoding="utf-8") as f:
            dumped = json.load(f)
        live = build()
        ok = all(dumped[k] == live[k] for k in ("query", "gen_gt", "filter", "dont_know_phrases"))
        print("verbatim:", ok)
        return 0 if ok else 1
    out = build()
    with open(argv[0], "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    texts = [m["content"] for kind in out["query"].values() for msgs in kind.values() for m in msgs]
    texts += [m["content"] for kind in out["filter"].values() for msgs in kind.values() for m in msgs]
    texts += [t for style in out["gen_gt"].values() for t in style.values()]
    print("ok", len(texts), "texts,", sum(len(t) for t in texts), "chars")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
