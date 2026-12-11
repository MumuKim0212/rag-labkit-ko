"""Paired comparison of two configs over their repeated runs, with judge-only changes counted apart. No LLM calls.

A card may run each answer config twice and judge it by every pairing of an A run with a B run, deciding on the
smallest net. `labkit compare` counts every score change. This counts a change as
**judge-only** when both runs gave the same answer (same status, same text), so the judge alone moved the score, and
as **answer-changed** otherwise; the answer-changed net is the one a card compares with its bar.

The answer text is the model's own text without the source line (`출처: [1] 파일 p.3`) that the system appends:
a run that cites other passage numbers with the same words did not change its answer. It is `steps["answer_text"]`
where the run recorded it, else the `answer` field with the source line cut off (results from before that step).

    python -m labkit_ko.pairs --a dev_008_answer_v4 dev_008_answer_v4_r2 --b dev_009_hybrid dev_009_hybrid_r2
    python -m labkit_ko.pairs --a test_000_baseline --b test_009_hybrid --final

For each pairing it prints the questions compared, labkit's paired diff with its 95% CI (all changes), the
judge-only and the answer-changed questions in each direction with their IDs, and the answer-changed net (questions
B does better minus questions A does better). The last line is the smallest answer-changed net over the pairings.
Only the runs that were graded count: runs.jsonl may also hold smoke and superseded rows. A test experiment needs
--final, as in `labkit compare`.
"""

import argparse
import sys
from pathlib import Path

from labkit.eval import load_jsonl, load_summary
from labkit.eval.paired import compare
from labkit.harness import guard_test
from labkit.paths import check_experiment_name, results_dir

from .system import SOURCES_PREFIX


def answer_text(run: dict) -> str:
    """The model's own answer: steps["answer_text"] if recorded, else `answer` without the appended source line."""
    steps = run.get("steps") or {}
    if steps.get("answer_text") is not None:
        return steps["answer_text"].strip()
    answer = run.get("answer") or ""
    if run.get("status") == "answered" and SOURCES_PREFIX in answer:
        answer = answer.rpartition(SOURCES_PREFIX)[0]
    return answer.strip()


def load_experiment(name: str, final: bool = False, root: Path | None = None) -> tuple[dict, dict]:
    """(summary, {qid: (score, run row)}) for the graded runs of one experiment."""
    check_experiment_name(name)
    folder = results_dir(root) / name
    for file in ("summary.json", "grades.jsonl", "runs.jsonl"):
        if not (folder / file).exists():
            raise FileNotFoundError(f"{folder / file} does not exist: run `labkit evaluate --experiment {name}` first")
    summary = load_summary(folder / "summary.json")
    guard_test(summary.get("split") or name.split("_", 1)[0], final)
    if summary.get("retrieval_only"):
        raise ValueError(f"{name} is a retrieval-only result: it has no answers to compare")
    grades = {g["qid"]: g for g in load_jsonl(folder / "grades.jsonl") if g.get("correctness") is not None}
    runs = {r["run_id"]: r for r in load_jsonl(folder / "runs.jsonl")}
    missing = sorted(q for q, g in grades.items() if g["run_id"] not in runs)
    if missing:
        raise ValueError(f"{name}: graded runs missing from runs.jsonl for {', '.join(missing[:5])}")
    return summary, {q: (g["correctness"], runs[g["run_id"]]) for q, g in grades.items()}


def same_answer(a: dict, b: dict) -> bool:
    return a.get("status") == b.get("status") and answer_text(a) == answer_text(b)


def pair(a: dict, b: dict, max_score: float) -> dict:
    """a, b: {qid: (score, run)}. Changed questions sorted into judge-only and answer-changed, by direction."""
    stats = compare({q: s for q, (s, _) in a.items()}, {q: s for q, (s, _) in b.items()}, max_score=max_score)
    split = {"judge_only": {"b_better": [], "a_better": []}, "answer_changed": {"b_better": [], "a_better": []}}
    for q in sorted(a.keys() & b.keys()):
        (score_a, run_a), (score_b, run_b) = a[q], b[q]
        if score_a != score_b:
            kind = "judge_only" if same_answer(run_a, run_b) else "answer_changed"
            split[kind]["b_better" if score_b > score_a else "a_better"].append(q)
    changed = split["answer_changed"]
    return {**stats, **split, "net": len(changed["b_better"]) - len(changed["a_better"])}


def max_score_of(summaries: list[dict]) -> float:
    scales = {s["max_score"] for s in summaries if s.get("max_score") is not None}
    if len(scales) != 1:
        raise ValueError(f"the results were scored on {'different scales ' + str(sorted(scales)) if scales else 'no recorded scale'}: "
                         "their grades cannot be paired")
    return float(scales.pop())


def compare_runs(a_names: list[str], b_names: list[str], final: bool = False, root: Path | None = None) -> list[dict]:
    """One result per pairing of an A experiment with a B experiment, in the order given."""
    loaded = {n: load_experiment(n, final, root) for n in dict.fromkeys(a_names + b_names)}
    max_score = max_score_of([s for s, _ in loaded.values()])
    return [{"a": x, "b": y, **pair(loaded[x][1], loaded[y][1], max_score)} for x in a_names for y in b_names]


def _ids(qids: list[str]) -> str:
    return f" [{', '.join(qids)}]" if qids else ""


def report(results: list[dict]) -> str:
    lines = []
    for r in results:
        j, c = r["judge_only"], r["answer_changed"]
        lines += [
            f"{r['a']} -> {r['b']}: n={r['n']}  all changes: B better {len(r['b_better'])} / A better "
            f"{len(r['a_better'])}  diff {r['diff']:+.3f}  95% CI [{r['ci95'][0]:+.3f}, {r['ci95'][1]:+.3f}]",
            f"  judge-only (same answer): B better {len(j['b_better'])}{_ids(j['b_better'])}, "
            f"A better {len(j['a_better'])}{_ids(j['a_better'])}",
            f"  answer changed: B better {len(c['b_better'])}{_ids(c['b_better'])}, "
            f"A better {len(c['a_better'])}{_ids(c['a_better'])}",
            f"  answer-changed net {r['net']:+d}",
        ]
        if r["only_in_a"] or r["only_in_b"]:
            lines.append(f"  WARNING: not paired: {r['only_in_a']} questions only in {r['a']}, "
                         f"{r['only_in_b']} only in {r['b']}")
    low = min(results, key=lambda r: r["net"])
    lines.append(f"smallest answer-changed net: {low['net']:+d} ({low['a']} -> {low['b']}, "
                 f"of {len(results)} pairing{'s' if len(results) > 1 else ''})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m labkit_ko.pairs", description=__doc__.split("\n")[0])
    parser.add_argument("--a", nargs="+", required=True, help="experiments of config A (the base), e.g. two runs")
    parser.add_argument("--b", nargs="+", required=True, help="experiments of config B (the change)")
    parser.add_argument("--final", action="store_true", help="allow test experiments (workflow step 8 only)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(report(compare_runs(args.a, args.b, args.final)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
