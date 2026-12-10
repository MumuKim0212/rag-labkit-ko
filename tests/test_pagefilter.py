"""Leaving non-content pages out of the index (labkit_ko.pagefilter, corpus.exclude): the rules read page
structure, an excluded page never reaches retrieval, and an index built without the option still verifies."""

import copy
import json

import pytest

from labkit.config import load_config
from labkit_ko import index, pagefilter
from labkit_ko.system import KiwiBM25

QUESTION_LIST = "\n".join(f"{n} 비밀번호는 몇 자리로 해야 하나? {n + 10}" for n in range(1, 8))
SOURCE_LIST = "출처 목록\n" + "\n".join(f"제{n}조(정의) / https://law.example/{n} 보안정책 /" for n in range(1, 6))
CONTENTS = "목 차\n" + "\n".join(f"제{n}장 보안 ··················· {n * 3}" for n in range(1, 6))


@pytest.mark.parametrize("text,expected", [(QUESTION_LIST, ["questions"]), (SOURCE_LIST, ["sources"]),
                                           (CONTENTS, ["dot_leaders"]),
                                           ("비밀번호는 8자 이상이어야 한다. 무엇이 문제인가? 왜?", [])])
def test_each_rule_recognizes_its_kind_of_page_and_leaves_prose_alone(text, expected):
    assert pagefilter.reasons(text, ["questions", "sources", "dot_leaders"]) == expected


def test_an_unknown_rule_is_refused():
    with pytest.raises(ValueError, match="unknown rule"):
        pagefilter.reasons("x", ["toc"])


@pytest.fixture
def with_noncontent(project):
    pages = project / "corpus" / "pages.jsonl"
    extra = [{"file": "보안정책.pdf", "page": 9, "text": QUESTION_LIST},
             {"file": "보안정책.pdf", "page": 10, "text": SOURCE_LIST}]
    with pages.open("a", encoding="utf-8", newline="\n") as f:
        for p in extra:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    base = load_config(project / "configs" / "baseline.yaml")
    variant = copy.deepcopy(base)
    variant["corpus"]["exclude"] = ["questions", "sources", "dot_leaders"]
    return base, variant


def test_excluded_pages_are_not_indexed_and_are_listed_in_the_build_record(with_noncontent):
    base, variant = with_noncontent
    folder = index.build(variant)
    chunks, _, record = index.load(folder)
    assert not any(c["page"] in (9, 10) and c["source"] == "보안정책.pdf" for c in chunks)
    assert record["exclude_pages"] == ["dot_leaders", "questions", "sources"] and record["n_excluded_pages"] == 2
    assert {(e["page"], tuple(e["rules"])) for e in record["excluded_pages"]} == {(9, ("questions",)), (10, ("sources",))}
    assert index.verify(folder, variant) == []


def test_a_question_list_page_outranks_the_answer_without_the_option_and_is_gone_with_it(with_noncontent):
    base, variant = with_noncontent
    index.build(base)
    index.build(variant)
    q = "비밀번호는 몇 자리로 해야 하나?"
    assert (KiwiBM25(base).retrieve(q, "default")[0]["page"], KiwiBM25(base).retrieve(q, "default")[0]["source"]) == (9, "보안정책.pdf")
    assert all(u["page"] != 9 for u in KiwiBM25(variant).retrieve(q, "default"))


def test_the_option_gets_its_own_index_folder_and_an_index_without_it_still_verifies(with_noncontent):
    base, variant = with_noncontent
    base_folder = index.build(base)
    assert index.index_folder(variant) != base_folder
    assert index.verify(base_folder, base) == []
    assert "exclude_pages" not in json.loads((base_folder / "build.json").read_text(encoding="utf-8"))
