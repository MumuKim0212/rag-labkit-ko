"""Draft golden-set questions from the extracted pages and sort them for review: the one entry point that calls a
model for the golden set.

    python -m spike.drafting --name draft_001 --n 20 --seed 1 --provider fake --model fake-model
        [--pages corpus/pages.jsonl] [--kind factoid_single_hop] [--style basic] [--lang ko]
        [--pricing configs/pricing.yaml] [--passage-filter]

Writes out/drafts/<name>/ (local, not committed; never overwritten):
- keep.jsonl, dontknow.jsonl, passage_dependent.jsonl, unclear.jsonl: the drafts by review bucket (spike.qafilter;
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
import sys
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


def run(name: str, n: int, seed: int, provider: str, model: str, pages_file: str = "corpus/pages.jsonl",
        kind: str = "factoid_single_hop", style: str = "basic", lang: str = "ko",
        pricing: str | None = None, root: Path | None = None, passage_filter: bool = False) -> Path:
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
    units = page_units(read_pages(pages_path))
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
                   "style": style, "lang": lang, "passage_filter": passage_filter, "pages_file": pages_file,
                   "pages_sha256": hashlib.sha256(pages_path.read_bytes()).hexdigest(), "pages_used": len(units),
                   "buckets": {b: len(buckets[b]) for b in BUCKETS}, "calls": len(steps["calls"]),
                   "cost": totals(steps["calls"], prices) if priced else None}
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m spike.drafting")
    parser.add_argument("--name", required=True)
    parser.add_argument("--n", type=int, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--pages", default="corpus/pages.jsonl")
    parser.add_argument("--kind", default="factoid_single_hop", choices=QUESTION_KINDS)
    parser.add_argument("--style", default="basic", choices=ANSWER_STYLES)
    parser.add_argument("--lang", default="ko", choices=LANGS)
    parser.add_argument("--pricing", default=None, help="default: configs/pricing.yaml")
    parser.add_argument("--passage-filter", action="store_true",
                        help="also run the passage-dependency filter (off by default; spike.qafilter says why)")
    args = parser.parse_args(argv)
    out = run(args.name, args.n, args.seed, args.provider, args.model, args.pages, args.kind, args.style, args.lang,
              args.pricing, passage_filter=args.passage_filter)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    cost = "not priced (fake)" if summary["cost"] is None else f"{summary['cost']['usd']:.4f} USD"
    print(f"{out}: {summary['buckets']}, {summary['calls']} calls, {cost}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
