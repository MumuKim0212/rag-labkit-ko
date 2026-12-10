"""Non-content pages: pages that list what other pages say (contents, question lists, source lists) and answer
nothing themselves. Left out of the index when a config names rules under `corpus.exclude`; off by default.

Why: in the sample task's baseline (2026-12, report/PROCESS.md §5) such pages filled the top 5 in 16 of 31 retrieval
misses. A question-list page repeats question titles ("…할 수 있나?"), so BM25 ranks it high for any question of
the same form, and it holds no answer. The rules read page structure only, never a question or a result:

- `questions`: 6 or more question marks on the page (contents and FAQ indexes);
- `sources`: a "출처 목록" heading or 5 or more URLs (source lists of article titles and links);
- `dot_leaders`: 5 or more runs of 6+ dots or middle dots (contents pages with leaders: "제1장 서론 ······ 3").

Check before use that no golden target is on an excluded page (`labkit golden-check` does not know about the index;
the index build reports the excluded pages in build.json).
"""

import re

RULES = {
    "questions": lambda t: t.count("?") >= 6,
    "sources": lambda t: "출처 목록" in t or len(re.findall(r"https?://", t)) >= 5,
    "dot_leaders": lambda t: len(re.findall(r"[·.…]{6,}", t)) >= 5,
}


def check_rules(rules: list[str]) -> list[str]:
    if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
        raise ValueError("corpus.exclude must be a list of rule names")
    unknown = sorted(set(rules) - set(RULES))
    if unknown:
        raise ValueError(f"corpus.exclude: unknown rule(s) {unknown}; known: {sorted(RULES)}")
    return sorted(set(rules))


def reasons(text: str, rules: list[str]) -> list[str]:
    """The rules this page's text meets (empty: keep the page)."""
    return [r for r in check_rules(rules) if RULES[r](text)]
