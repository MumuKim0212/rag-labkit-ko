"""The drafting entry point, with the fake provider and a counting test provider: nothing is lost, every call is
kept and costed, an unpriced model is refused before the first call, drafts come from pages."""

import json
import os

import pytest
from conftest import read_jsonl

from labkit.cost import load_prices, totals
from labkit_ko import drafting, providers
from labkit_ko.qagen import Reply


def write_pricing(project, models: dict) -> str:
    lines = ["models:"] + [f"  {m}: {{input: {p[0]}, output: {p[1]}}}" for m, p in models.items()]
    (project / "configs" / "pricing.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return "configs/pricing.yaml"


def test_a_dry_run_writes_every_draft_into_one_bucket_and_every_call_into_the_ledger(project):
    pricing = write_pricing(project, {"fake-model": (1.0, 2.0)})
    out = drafting.run("d1", n=5, seed=3, provider="fake", model="fake-model", pricing=pricing)
    buckets = {b: read_jsonl(out / f"{b}.jsonl") for b in ("keep", "dontknow", "passage_dependent", "unclear")}
    assert sum(len(v) for v in buckets.values()) == 5
    calls = read_jsonl(out / "calls.jsonl")
    assert len(calls) == 5 * 3  # question, answer and the don't-know filter per draft
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["calls"] == 15 and summary["buckets"] == {b: len(v) for b, v in buckets.items()}
    assert summary["cost"]["usd"] == pytest.approx(totals(calls, load_prices(project / pricing))["usd"])
    assert summary["cost"]["usd"] > 0
    assert summary["passage_filter"] is False and buckets["passage_dependent"] == []


def test_the_passage_filter_runs_only_when_asked_and_is_recorded(project):
    pricing = write_pricing(project, {"fake-model": (1.0, 2.0)})
    out = drafting.run("d1p", n=5, seed=3, provider="fake", model="fake-model", pricing=pricing, passage_filter=True)
    calls = read_jsonl(out / "calls.jsonl")
    assert len(calls) == 5 * 4 and sum(c["node"] == "qafilter.passage_dependency" for c in calls) == 5
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["passage_filter"] is True


def test_the_command_line_flag_turns_the_passage_filter_on(project, monkeypatch):
    write_pricing(project, {"fake-model": (1.0, 2.0)})
    monkeypatch.chdir(project)
    seen = {}
    real = drafting.run
    monkeypatch.setattr(drafting, "run", lambda *a, **k: (seen.update(k), real(*a, **k))[1])
    drafting.main(["--name", "d1c", "--n", "1", "--seed", "0", "--provider", "fake", "--model", "fake-model",
                   "--passage-filter"])
    assert seen["passage_filter"] is True


def test_drafts_come_from_whole_pages_and_skip_empty_ones(project):
    pricing = write_pricing(project, {"fake-model": (1.0, 2.0)})
    out = drafting.run("d2", n=7, seed=0, provider="fake", model="fake-model", pricing=pricing)
    drafts = [d for b in ("keep", "dontknow", "passage_dependent", "unclear") for d in read_jsonl(out / f"{b}.jsonl")]
    pages = {(p["file"], p["page"]): p["text"] for p in read_jsonl(project / "corpus" / "pages.jsonl")}
    assert len(drafts) == 7 == sum(1 for t in pages.values() if t)  # the 8th page is empty
    for d in drafts:
        (target,) = d["targets"]
        assert d["source_chunk"] == f"{target['file']}#p{target['page']}"
        assert d["evidence_candidate"] == " ".join(pages[(target["file"], target["page"])].split())


def test_an_unpriced_model_is_refused_before_any_call(project, monkeypatch):
    write_pricing(project, {"fake-model": (1.0, 2.0)})
    calls = []
    monkeypatch.setitem(providers.PROVIDERS, "counting",
                        lambda model: lambda m, t: (calls.append(m), Reply("False", model, 1, 1))[1])
    with pytest.raises(ValueError, match="no price"):
        drafting.run("d3", n=2, seed=0, provider="counting", model="real-model-1")
    assert calls == [] and not (project / "out" / "drafts" / "d3").exists()


def test_the_fake_provider_may_run_unpriced_and_reports_no_cost(project):
    out = drafting.run("d4", n=2, seed=0, provider="fake", model="fake-model")
    assert json.loads((out / "summary.json").read_text(encoding="utf-8"))["cost"] is None


def test_drafts_are_never_overwritten(project):
    drafting.run("d5", n=1, seed=0, provider="fake", model="fake-model")
    with pytest.raises(FileExistsError):
        drafting.run("d5", n=1, seed=0, provider="fake", model="fake-model")


def test_tracing_is_off_after_the_entry_point_ran(project, monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    drafting.run("d6", n=1, seed=0, provider="fake", model="fake-model")
    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_an_unknown_provider_is_refused(project):
    with pytest.raises(ValueError, match="unknown provider"):
        drafting.run("d7", n=1, seed=0, provider="nope", model="fake-model")


def test_a_run_that_stops_halfway_keeps_the_calls_it_paid_for(project, monkeypatch):
    write_pricing(project, {"flaky-model": (1.0, 2.0)})
    n = {"calls": 0}

    def flaky(model):
        def complete(m, t):
            n["calls"] += 1
            if n["calls"] == 3:
                raise RuntimeError("network down")
            return Reply("False", model, 10, 2)
        return complete
    monkeypatch.setitem(providers.PROVIDERS, "flaky", flaky)
    with pytest.raises(RuntimeError, match="network down"):
        drafting.run("d8", n=3, seed=0, provider="flaky", model="flaky-model")
    out = project / "out" / "drafts" / "d8"
    assert len(read_jsonl(out / "calls.jsonl")) == 2
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "failed" and "network down" in summary["error"] and summary["cost"]["usd"] > 0


def test_the_summary_records_the_adapter_settings(project, monkeypatch):
    def with_settings(model):
        def complete(m, t):
            return Reply("False", model, 1, 1)
        complete.settings = {"thinking_level": "minimal"}
        return complete
    monkeypatch.setitem(providers.PROVIDERS, "set", with_settings)
    write_pricing(project, {"m": (1.0, 1.0)})
    out = drafting.run("d9", n=1, seed=0, provider="set", model="m")
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["provider_settings"] == {"thinking_level": "minimal"} and summary["status"] == "complete"


def test_per_file_draws_from_every_file_and_all_pages_of_a_short_one(project):
    pricing = write_pricing(project, {"fake-model": (1.0, 2.0)})
    out = drafting.run("pf2", n=None, per_file=2, seed=0, provider="fake", model="fake-model", pricing=pricing)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    # 보안정책 2 pages, 복리후생 2, 취업규칙 3 non-empty of 4
    assert summary["drafts_per_file"] == {"보안정책.pdf": 2, "복리후생.pdf": 2, "취업규칙.pdf": 2}
    out = drafting.run("pf5", n=None, per_file=5, seed=0, provider="fake", model="fake-model", pricing=pricing)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["drafts_per_file"] == {"보안정책.pdf": 2, "복리후생.pdf": 2, "취업규칙.pdf": 3}
    assert summary["per_file"] == 5 and summary["n"] == 7 and summary["calls"] == 7 * 3


def test_per_file_is_repeatable_with_the_same_seed(project):
    picks = []
    for name in ("r1", "r2"):
        out = drafting.run(name, n=None, per_file=1, seed=4, provider="fake", model="fake-model")
        picks.append(sorted(d["source_chunk"] for b in ("keep", "dontknow", "passage_dependent", "unclear")
                            for d in read_jsonl(out / f"{b}.jsonl")))
    assert picks[0] == picks[1] and len(picks[0]) == 3


def test_min_chars_leaves_out_short_pages(project):
    out = drafting.run("mc", n=None, per_file=9, min_chars=140, seed=0, provider="fake", model="fake-model")
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    # pages of at least 140 characters: 보안정책 p1 (142), 취업규칙 p1 (165) and p3 (178)
    assert summary["pages_used"] == 3 and summary["min_chars"] == 140
    assert summary["drafts_per_file"] == {"보안정책.pdf": 1, "취업규칙.pdf": 2}


@pytest.mark.parametrize("kwargs", [{"n": 2, "per_file": 1}, {"n": None}])
def test_exactly_one_of_n_and_per_file(project, kwargs):
    with pytest.raises(ValueError, match="exactly one"):
        drafting.run("x", seed=0, provider="fake", model="fake-model", **kwargs)
    assert not (project / "out" / "drafts" / "x").exists()


def test_the_command_line_takes_per_file_and_min_chars(project):
    drafting.main(["--name", "cl", "--per-file", "1", "--min-chars", "140", "--seed", "0", "--provider", "fake",
                   "--model", "fake-model"])
    summary = json.loads((project / "out" / "drafts" / "cl" / "summary.json").read_text(encoding="utf-8"))
    assert (summary["per_file"], summary["min_chars"], summary["n"]) == (1, 140, 2)
    with pytest.raises(SystemExit):
        drafting.main(["--name", "cl2", "--n", "1", "--per-file", "1", "--seed", "0", "--provider", "fake",
                       "--model", "fake-model"])
