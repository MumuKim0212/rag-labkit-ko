"""The `kiwi-bm25` system against labkit's contracts, in a temporary project (conftest.py `project`)."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from labkit.config import load_config
from labkit.contract import check_result, plain
from labkit.golden_check import run_check
from labkit_ko import index
from labkit_ko.system import KiwiBM25

SRC = Path(__file__).resolve().parents[1] / "src"  # the temporary project has no src/; labkit imports labkit_ko from here


def baseline(project):
    return load_config(project / "configs" / "baseline.yaml")


def test_not_ready_until_the_index_is_built(project):
    cfg = baseline(project)
    ok, why = KiwiBM25(cfg).ready()
    assert not ok and "labkit_ko.index" in why
    index.build(cfg)
    assert KiwiBM25(cfg).ready() == (True, "")


def test_retrieved_units_pass_labkit_contract_and_report_the_index_key(project):
    cfg = baseline(project)
    index.build(cfg)
    system = KiwiBM25(cfg)
    steps = {"calls": []}
    units = system.retrieve("비밀번호는 최소 몇 자여야 하나요?", "default", steps)
    result = plain({"status": "retrieval_only", "context": units, "steps": steps,
                    "searches": [{"query": "q", "chunk_ids": [u["chunk_id"] for u in units]}]})
    assert check_result(result) is None
    n_chunks = len(index.load(index.index_folder(cfg, "default"))[0])
    assert n_chunks > cfg["retrieval"]["pool"]  # else the pool is the whole corpus and pool metrics say nothing
    assert len(units) == cfg["retrieval"]["k"] and len(steps["pool"]) == cfg["retrieval"]["pool"]
    build = json.loads((index.index_folder(cfg, "default") / "build.json").read_text(encoding="utf-8"))
    assert steps["index_key"] == build["index_key"]  # what the loaded folder says, not what the config computes
    assert units[0]["source"] == "보안정책.pdf" and units[0]["page"] == 1


def test_two_systems_on_one_index_rank_identically(project):
    cfg = baseline(project)
    index.build(cfg)
    q = "출장 영수증은 언제까지 제출해야 하나요?"
    assert KiwiBM25(cfg).retrieve(q, "default") == KiwiBM25(cfg).retrieve(q, "default")


def test_an_index_folder_is_written_once(project):
    cfg = baseline(project)
    index.build(cfg)
    with pytest.raises(FileExistsError):
        index.build(cfg)


def test_a_changed_chunking_or_tokenizer_gets_its_own_folder_but_k_does_not(project):
    cfg = baseline(project)
    folders = {index.index_folder(cfg, "default")}
    for section, key, value in (("chunking", "max_chars", 120), ("retrieval", "tokenizer", "space")):
        other = {**cfg, section: {**cfg[section], key: value}}
        folders.add(index.index_folder(other, "default"))
    assert len(folders) == 3
    same = {**cfg, "retrieval": {**cfg["retrieval"], "k": 5}}
    assert index.index_folder(same, "default") == index.index_folder(cfg, "default")


def test_golden_check_names_a_quote_put_on_the_wrong_page(project):
    path = project / "golden" / "golden.jsonl"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('"targets": [{"file": "취업규칙.pdf", "page": 3}]',
                                 '"targets": [{"file": "취업규칙.pdf", "page": 2}]', 1), encoding="utf-8")
    report, ok = run_check(root=project)
    assert not ok and "Q03" in report


# --- a stale index is refused (review B1) -------------------------------------------------------------------------

def rewrite_pages(project, old: str, new: str) -> None:
    path = project / "corpus" / "pages.jsonl"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_an_index_built_from_other_page_texts_is_not_ready(project):
    # The config (and so the index key) names the pages file by path; editing the file keeps the key.
    cfg = baseline(project)
    index.build(cfg)
    rewrite_pages(project, "12자 이상", "8자 이상")
    assert index.index_folder(cfg, "default") == index.index_folder(baseline(project), "default")
    ok, why = KiwiBM25(baseline(project)).ready()
    assert not ok and "pages.jsonl" in why and "changed" in why


def test_labkit_run_stops_before_any_question_on_a_stale_index(project):
    cfg = baseline(project)
    index.build(cfg)
    rewrite_pages(project, "12자 이상", "8자 이상")
    labkit = Path(sys.executable).with_name("labkit.exe" if sys.platform == "win32" else "labkit")
    run = subprocess.run([str(labkit), "run", "--config", "configs/baseline.yaml", "--split", "dev", "--retrieval-only",
                          "--name", "stale"], cwd=project, capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(SRC)})
    assert run.returncode != 0
    assert "not ready" in run.stderr and "changed" in run.stderr
    db = project / "out" / "runs.db"
    if db.exists():  # no question of the run was logged
        with sqlite3.connect(db) as con:
            assert con.execute("select count(*) from runs where experiment = 'stale'").fetchone()[0] == 0


@pytest.mark.parametrize("field,value", [("chunker_version", 1), ("index_key", "0000000000"), ("tokenizer", "space")])
def test_an_index_whose_build_record_does_not_match_is_not_ready(project, field, value):
    cfg = baseline(project)
    folder = index.build(cfg)
    record = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    (folder / "build.json").write_text(json.dumps({**record, field: value}), encoding="utf-8")
    ok, why = KiwiBM25(cfg).ready()
    assert not ok and field in why


def test_an_index_built_with_another_kiwi_version_is_not_ready(project, monkeypatch):
    cfg = baseline(project)
    index.build(cfg)
    real = index.tokenizer_packages
    monkeypatch.setattr(index, "tokenizer_packages", lambda name: {k: "0.0.0" for k in real(name)})
    ok, why = KiwiBM25(cfg).ready()
    assert not ok and "kiwipiepy" in why


def test_the_build_record_holds_what_the_index_depends_on(project):
    folder = index.build(baseline(project))
    record = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    assert record["calls"] == [] and record["tokenizer"] == "ko_kiwi" and record["max_chars"] == 80
    assert set(record["tokenizer_packages"]) == {"kiwipiepy", "kiwipiepy-model"}
    assert len(record["pages_sha256"]) == 64 and record["chunks"] > 0


# --- what the search returns (review S3, S4) ----------------------------------------------------------------------

def test_chunks_that_share_no_term_with_the_question_are_not_returned(project):
    # BM25 scores them 0; they used to fill the top k in corpus order (the first chunk of the first file).
    cfg = baseline(project)
    index.build(cfg)
    steps: dict = {}
    assert KiwiBM25(cfg).retrieve("refund policy for shipping", "default", steps) == []
    assert steps["pool"] == []


def test_units_carry_their_bm25_score_best_first(project):
    cfg = baseline(project)
    index.build(cfg)
    units = KiwiBM25(cfg).retrieve("비밀번호는 최소 몇 자여야 하나요?", "default")
    scores = [u["score"] for u in units]
    assert all(s > 0 for s in scores) and scores == sorted(scores, reverse=True)


def test_a_scope_other_than_default_is_refused(project):
    # kiwi-bm25 indexes the whole corpus as one scope; a folder named after another scope would hold the same.
    cfg = baseline(project)
    with pytest.raises(ValueError, match="scope"):
        index.build(cfg, scope="contracts")
    index.build(cfg)
    with pytest.raises(ValueError, match="scope"):
        KiwiBM25(cfg).retrieve("비밀번호", "contracts")


def test_an_index_without_a_build_record_gets_one_short_reason(project):
    cfg = baseline(project)
    folder = index.build(cfg)
    (folder / "build.json").write_text(json.dumps({"calls": [], "chunks": 18}), encoding="utf-8")  # first spike's
    ok, why = KiwiBM25(cfg).ready()
    assert not ok and "no build record" in why and why.count("delete") == 1 and "changed" not in why
