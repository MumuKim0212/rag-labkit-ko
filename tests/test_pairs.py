"""labkit_ko.pairs: judge-only changes counted apart from answer changes, over every pairing of repeated runs."""

import json

import pytest

from labkit.harness import SplitLocked
from labkit_ko import pairs

SRC = "\n\n출처: [1] a.pdf p.3"


def write(project, name, rows, split="dev", max_score=2, extra_runs=()):
    """rows: {qid: (score, answer, status, answer_text or None)}; extra_runs are ungraded rows (smoke, superseded)."""
    folder = project / "results" / name
    folder.mkdir(parents=True)
    runs, grades = list(extra_runs), []
    for qid, (score, answer, status, text) in rows.items():
        run_id = f"{name}-{qid}"
        steps = {"calls": []} if text is None else {"calls": [], "answer_text": text}
        runs.append({"run_id": run_id, "qid": qid, "answer": answer, "status": status, "steps": steps})
        grades.append({"run_id": run_id, "qid": qid, "correctness": score})
    for file, data in (("runs.jsonl", runs), ("grades.jsonl", grades)):
        (folder / file).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in data), encoding="utf-8")
    (folder / "summary.json").write_text(json.dumps({"split": split, "max_score": max_score, "complete": True}),
                                         encoding="utf-8")


def test_answer_text_prefers_the_recorded_text_and_else_cuts_only_the_appended_source_line():
    assert pairs.answer_text({"answer": "x" + SRC, "status": "answered", "steps": {"answer_text": "x "}}) == "x"
    assert pairs.answer_text({"answer": "x" + SRC, "status": "answered", "steps": {}}) == "x"
    assert pairs.answer_text({"answer": "x\n\n출처: y" + SRC, "status": "answered"}) == "x\n\n출처: y"
    assert pairs.answer_text({"answer": "답 없음\n\n출처: 없음", "status": "abstained"}) == "답 없음\n\n출처: 없음"


def test_a_score_change_with_the_same_words_is_judge_only_even_when_the_cited_numbers_differ(project):
    write(project, "dev_a", {
        "Q1": (1, "같은 답" + SRC, "answered", None),             # old result: no answer_text, source line cut off
        "Q2": (0, "틀린 답", "answered", "틀린 답"),
        "Q3": (2, "좋은 답", "answered", "좋은 답"),
        "Q4": (0, "모름", "abstained", "모름"),
        "Q5": (1, "그대로", "answered", "그대로"),
    }, extra_runs=[{"run_id": "smoke", "qid": "Q1", "answer": "다른 답", "status": "answered", "steps": {}}])
    write(project, "dev_b", {
        "Q1": (2, "같은 답\n\n출처: [3] a.pdf p.9", "answered", "같은 답"),  # only the source line changed
        "Q2": (2, "맞는 답", "answered", "맞는 답"),
        "Q3": (1, "다른 답", "answered", "다른 답"),
        "Q4": (2, "모름", "answered", "모름"),                   # same words, other status: the answer changed
        "Q5": (1, "그대로", "answered", "그대로"),
    })
    (r,) = pairs.compare_runs(["dev_a"], ["dev_b"])
    assert r["judge_only"] == {"b_better": ["Q1"], "a_better": []}
    assert r["answer_changed"] == {"b_better": ["Q2", "Q4"], "a_better": ["Q3"]}
    assert r["net"] == 1 and r["n"] == 5 and r["b_better"] == ["Q1", "Q2", "Q4"]
    text = pairs.report([r])
    assert "judge-only (same answer): B better 1 [Q1], A better 0" in text
    assert "answer changed: B better 2 [Q2, Q4], A better 1 [Q3]" in text
    assert text.endswith("smallest answer-changed net: +1 (dev_a -> dev_b, of 1 pairing)")


def test_every_pairing_is_counted_and_the_smallest_net_is_reported(project):
    write(project, "dev_a", {"Q1": (0, "a", "answered", "a"), "Q2": (0, "a", "answered", "a")})
    write(project, "dev_a_r2", {"Q1": (2, "b", "answered", "b"), "Q2": (0, "a", "answered", "a")})
    write(project, "dev_b", {"Q1": (2, "b", "answered", "b"), "Q2": (2, "c", "answered", "c")})
    write(project, "dev_b_r2", {"Q1": (2, "c", "answered", "c"), "Q2": (2, "c", "answered", "c")})
    results = pairs.compare_runs(["dev_a", "dev_a_r2"], ["dev_b", "dev_b_r2"])
    assert [(r["a"], r["b"], r["net"]) for r in results] == [
        ("dev_a", "dev_b", 2), ("dev_a", "dev_b_r2", 2), ("dev_a_r2", "dev_b", 1), ("dev_a_r2", "dev_b_r2", 1)]
    assert results[2]["answer_changed"]["b_better"] == ["Q2"]  # Q1: same answer, same score, not counted
    assert pairs.report(results).endswith("smallest answer-changed net: +1 (dev_a_r2 -> dev_b, of 4 pairings)")


def test_a_test_result_needs_final_and_grades_on_two_scales_are_refused(project):
    write(project, "dev_a", {"Q1": (0, "a", "answered", "a")})
    write(project, "test_b", {"Q1": (2, "b", "answered", "b")}, split="test")
    with pytest.raises(SplitLocked):
        pairs.compare_runs(["dev_a"], ["test_b"])
    assert pairs.compare_runs(["dev_a"], ["test_b"], final=True)[0]["net"] == 1
    write(project, "dev_c", {"Q1": (1, "c", "answered", "c")}, max_score=1)
    with pytest.raises(ValueError, match="different scales"):
        pairs.compare_runs(["dev_a"], ["dev_c"])


def test_a_graded_run_missing_from_runs_jsonl_is_refused(project):
    write(project, "dev_a", {"Q1": (0, "a", "answered", "a")})
    write(project, "dev_b", {"Q1": (2, "b", "answered", "b")})
    (project / "results" / "dev_b" / "runs.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="missing from runs.jsonl"):
        pairs.compare_runs(["dev_a"], ["dev_b"])
