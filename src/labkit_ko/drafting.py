"""Draft golden-set questions from the extracted pages and sort them for review: the one entry point that calls a
model for the golden set.

    python -m labkit_ko.drafting --name draft_001 (--n 20 | --per-file 12) --seed 1 --provider fake --model fake-model
        [--min-chars 200] [--pages corpus/pages.jsonl] [--kind factoid_single_hop] [--style basic] [--lang ko]
        [--pricing configs/pricing.yaml] [--passage-filter]

Which pages: `--n N` draws N pages from all of them, so long documents dominate (d001, 2026-12-02: 19 of 30 drafts
from the two longest of 23 files). `--per-file K` draws up to K pages from every file instead (all of a file's
pages when it has K or fewer), so every document is in the golden set and the split can be stratified by document.
`--min-chars C` leaves out pages shorter than C characters (covers, section dividers: d001 asked for the title of a
chapter from one). Both draws use one random.Random(seed), files in name order, so a run is repeatable.

Writes out/drafts/<name>/ (local, not committed; never overwritten):
- keep.jsonl, dontknow.jsonl, passage_dependent.jsonl, unclear.jsonl: the drafts by review bucket (labkit_ko.qafilter;
  passage_dependent.jsonl stays empty unless --passage-filter is given);
- calls.jsonl: every model call (labkit.cost.record_call records) for the LLM call ledger in report/PROCESS.md;
- summary.json: the settings, the pages file's hash, the counts per bucket and the cost (labkit.cost.totals).

Drafts are taken from pages, not from the baseline's chunks: a question written to fit one 80-character chunk would
favor that chunk size in every later chunking experiment. Empty pages are skipped. The model must have a price in
the pricing file before the first call is made (the fake provider may stay unpriced: its cost is reported as null).
labkit.env.setup() runs first, so tracing is off and .env is loaded, as for every labkit entry point.
"""

import argparse
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

from labkit.cost import load_prices, totals
from labkit.env import setup
from labkit.paths import project_root

from .index import read_pages
from .providers import get_provider
from .qafilter import BUCKETS, sort_drafts
from .qagen import ANSWER_STYLES, LANGS, QUESTION_KINDS, draft


def page_units(pages: list[dict]) -> list[dict]:
    return [{"chunk_id": f"{p['file']}#p{p['page']}", "source": p["file"], "page": p["page"],
             "content": " ".join(p["text"].split())} for p in pages if p["text"].strip()]


def pick_per_file(units: list[dict], per_file: int, seed: int) -> list[dict]:
    """Up to `per_file` units from every file (all of them when a file has fewer), files in name order."""
    if per_file < 1:
        raise ValueError("--per-file must be at least 1")
    rng, picked = random.Random(seed), []
    for source in sorted({u["source"] for u in units}):
        of_file = [u for u in units if u["source"] == source]
        picked += rng.sample(of_file, min(per_file, len(of_file)))
    return picked


def run(name: str, n: int | None, seed: int, provider: str, model: str, pages_file: str = "corpus/pages.jsonl",
        kind: str = "factoid_single_hop", style: str = "basic", lang: str = "ko",
        pricing: str | None = None, root: Path | None = None, passage_filter: bool = False,
        per_file: int | None = None, min_chars: int = 1) -> Path:
    if (n is None) == (per_file is None):
        raise ValueError("give exactly one of n and per_file")
    root = root or project_root()
    setup(root)
    out = root / "out" / "drafts" / name
    if out.exists():
        raise FileExistsError(f"{out} exists; drafts are never overwritten: use another --name")
    complete = get_provider(provider, model)
    pricing_path = root / (pricing or "configs/pricing.yaml")
    prices = load_prices(pricing_path) if pricing_path.exists() else {}
    priced = model in prices
    if not priced and provider != "fake":
        raise ValueError(f"no price for {model!r} in the pricing file: add it before any call is made")
    pages_path = root / pages_file
    eligible = [u for u in page_units(read_pages(pages_path)) if len(u["content"]) >= min_chars]
    units = eligible
    if per_file is not None:
        units = pick_per_file(eligible, per_file, seed)
        n = len(units)  # draft() then draws all of them, in its own seeded order
    steps: dict = {"calls": []}
    buckets: dict[str, list[dict]] = {b: [] for b in BUCKETS}
    status, error = "complete", None
    out.mkdir(parents=True)
    try:
        drafts = draft(units, n=n, seed=seed, complete=complete, steps=steps, kind=kind, style=style, lang=lang)
        buckets = sort_drafts(drafts, complete, steps, lang=lang, passage_filter=passage_filter)
    except Exception as e:  # the calls made so far were paid for: keep them in the ledger, then stop
        status, error = "failed", f"{type(e).__name__}: {e}"
        raise
    finally:
        for bucket in BUCKETS:
            with (out / f"{bucket}.jsonl").open("w", encoding="utf-8", newline="\n") as f:
                for d in buckets[bucket]:
                    f.write(json.dumps(d, ensure_ascii=False) + "\n")
        with (out / "calls.jsonl").open("w", encoding="utf-8", newline="\n") as f:
            for call in steps["calls"]:
                f.write(json.dumps(call, ensure_ascii=False) + "\n")
        summary = {"name": name, "status": status, "error": error, "n": n, "seed": seed, "provider": provider,
                   "model": model, "provider_settings": getattr(complete, "settings", {}), "kind": kind,
                   "style": style, "lang": lang, "passage_filter": passage_filter, "per_file": per_file,
                   "min_chars": min_chars, "pages_file": pages_file,
                   "pages_sha256": hashlib.sha256(pages_path.read_bytes()).hexdigest(), "pages_used": len(eligible),
                   "drafts_per_file": dict(sorted(Counter(d["targets"][0]["file"] for b in BUCKETS
                                                          for d in buckets[b]).items())),
                   "buckets": {b: len(buckets[b]) for b in BUCKETS}, "calls": len(steps["calls"]),
                   "cost": totals(steps["calls"], prices) if priced else None}
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m labkit_ko.drafting")
    parser.add_argument("--name", required=True)
    how_many = parser.add_mutually_exclusive_group(required=True)
    how_many.add_argument("--n", type=int, help="pages drawn from all pages")
    how_many.add_argument("--per-file", type=int, help="pages drawn from every file (all of them if fewer)")
    parser.add_argument("--min-chars", type=int, default=1, help="leave out pages shorter than this (default 1)")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--pages", default="corpus/pages.jsonl")
    parser.add_argument("--kind", default="factoid_single_hop", choices=QUESTION_KINDS)
    parser.add_argument("--style", default="basic", choices=ANSWER_STYLES)
    parser.add_argument("--lang", default="ko", choices=LANGS)
    parser.add_argument("--pricing", default=None, help="default: configs/pricing.yaml")
    parser.add_argument("--passage-filter", action="store_true",
                        help="also run the passage-dependency filter (off by default; labkit_ko.qafilter says why)")
    args = parser.parse_args(argv)
    out = run(args.name, args.n, args.seed, args.provider, args.model, args.pages, args.kind, args.style, args.lang,
              args.pricing, passage_filter=args.passage_filter, per_file=args.per_file, min_chars=args.min_chars)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    cost = "not priced (fake)" if summary["cost"] is None else f"{summary['cost']['usd']:.4f} USD"
    print(f"{out}: {summary['buckets']}, {summary['calls']} calls, {cost}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
