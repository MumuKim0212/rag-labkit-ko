"""RRF and CC fusion: the port against AutoRAG's own outputs, the zero-denominator fix, and the rules for ties.

tests/data/autorag_fusion_reference.json holds what AutoRAG's functions returned for these inputs (recorded with
C:/work/autorag-study/tools/fusion_reference.py in AutoRAG's venv; NaN written as "nan").
"""

import json
import math
from pathlib import Path

import pytest

from labkit_ko import fusion

REF = json.loads((Path(__file__).parent / "data" / "autorag_fusion_reference.json").read_text(encoding="utf-8"))
DEGENERATE = ("equal_lexical", "zero_lexical", "single_lexical")


def cc(case, top_k=None):
    top_k = top_k or len({i for ids in case["ids"] for i in ids})
    return fusion.fuse_per_query(case["ids"][0], case["ids"][1], case["scores"][0], case["scores"][1],
                                 normalize_method=case["method"], weight=case["weight"], top_k=top_k,
                                 semantic_theoretical_min_value=-1.0, lexical_theoretical_min_value=0.0)


# --- the port gives AutoRAG's results wherever AutoRAG's are finite ---------------------------------------------

@pytest.mark.parametrize("case", REF["rrf"], ids=lambda c: c["name"])
def test_rrf_matches_autorag(case):
    top_k = len({i for ids in case["ids"] for i in ids})
    ids, scores = fusion.rrf_pure(case["ids"], case["scores"], case["rrf_k"], top_k)
    assert ids == case["out_order"]
    assert scores == pytest.approx([case["out"][i] for i in ids], rel=1e-12)


@pytest.mark.parametrize("case", [c for c in REF["cc"] if c["name"].startswith("normal")], ids=lambda c: c["name"])
def test_cc_matches_autorag(case):
    ids, scores = cc(case)
    assert ids == case["out_order"]
    assert scores == pytest.approx([case["out"][i] for i in ids], rel=1e-9)


@pytest.mark.parametrize("case", [n for n in REF["normalize"] if "nan" not in n["out"]],
                         ids=lambda n: f"{n['method']}-{n['scores']}")
def test_normalizers_match_autorag_where_autorag_is_finite(case):
    out = fusion.NORMALIZERS[case["method"]](case["scores"], case["fixed_min"])
    assert out == pytest.approx(case["out"], rel=1e-9)


# --- the problem, as AutoRAG shows it, and the fix ----------------------------------------------------------------

@pytest.mark.parametrize("method", ["mm", "z", "dbsf"])
def test_autorag_ignores_the_lexical_list_when_its_scores_are_all_equal(method):
    # Evidence from AutoRAG's own outputs: equal, all-zero and single-result lexical lists give the same fusion,
    # and the lexical-only id e scores exactly like d, which no list returned with a lexical score.
    outs = [next(c["out"] for c in REF["cc"] if c["name"] == f"{d}_{method}") for d in DEGENERATE]
    assert outs[0] == outs[1] == outs[2]
    assert "nan" in next(n["out"] for n in REF["normalize"] if n["method"] == method and n["scores"] == [2.0, 2.0, 2.0])


@pytest.mark.parametrize("method,scores,fixed_min", [
    ("mm", [2.0, 2.0, 2.0], 0.0), ("mm", [4.0], 0.0), ("tmm", [0.0, 0.0], 0.0),
    ("z", [2.0, 2.0, 2.0], 0.0), ("z", [4.0], 0.0), ("dbsf", [2.0, 2.0, 2.0], 0.0), ("dbsf", [4.0], 0.0)])
def test_every_normalizer_gives_finite_scores_when_the_denominator_is_zero(method, scores, fixed_min):
    assert all(math.isfinite(v) for v in fusion.NORMALIZERS[method](scores, fixed_min))


@pytest.mark.parametrize("method,expected", [("mm", 1.0), ("z", 0.0), ("dbsf", 0.5)])
def test_equal_scores_normalize_to_the_value_of_the_best_or_the_middle(method, expected):
    # mm: every score is the maximum -> 1. z: every score is the mean -> 0. dbsf maps the mean to 0.5.
    assert fusion.NORMALIZERS[method]([2.0, 2.0, 2.0]) == [expected] * 3


def test_tmm_scores_at_the_theoretical_minimum_normalize_to_zero():
    assert fusion.normalize_tmm([0.0, 0.0], 0.0) == [0.0, 0.0]


def test_a_score_below_the_theoretical_minimum_is_refused():
    with pytest.raises(ValueError, match="theoretical"):
        fusion.normalize_tmm([-0.5, 1.0], 0.0)


@pytest.mark.parametrize("name", ["equal_lexical_mm", "single_lexical_mm", "equal_lexical_dbsf", "single_lexical_dbsf"])
def test_a_lexical_only_hit_now_counts_when_the_lexical_scores_are_all_equal(name):
    case = next(c for c in REF["cc"] if c["name"] == name)
    ids, scores = cc(case)
    fused = dict(zip(ids, scores))
    assert fused["e"] > fused["d"]  # e: returned by the lexical retriever only; d: by the semantic one only, last


def test_z_still_gives_a_one_valued_lexical_list_no_weight():
    # z has no scale for a list whose scores are all equal (every score is the mean, 0), and an id a list did not
    # return also counts 0 (AutoRAG's fillna(0), kept). So with z the lexical list adds 0 to every id, returned or
    # not. Use mm, tmm or dbsf when a retriever can return equal scores.
    case = next(c for c in REF["cc"] if c["name"] == "equal_lexical_z")
    fused = dict(zip(*cc(case)))
    semantic = dict(zip(case["ids"][0], fusion.normalize_z(case["scores"][0])))
    assert fused == pytest.approx({i: case["weight"] * semantic.get(i, 0.0) for i in fused})


# --- ranks and ties -------------------------------------------------------------------------------------------

def test_rrf_ranks_by_score_not_by_list_position_and_equal_scores_share_the_best_rank():
    ids, scores = fusion.rrf_pure([["x", "y", "z"], ["y", "x", "w"]], [[3, 2, 1], [5, 5, 1]], 60, 4)
    fused = dict(zip(ids, scores))
    assert fused["x"] == pytest.approx(2 / 61)  # rank 1 in both lists: x and y tie at 5 in the second
    assert fused["y"] == pytest.approx(1 / 62 + 1 / 61)
    assert fused["w"] == pytest.approx(1 / 63)  # rank 3 in the second list: two scores above it


def test_equal_fused_scores_keep_the_order_ids_first_appeared_in():
    # first list in order, then ids new in the second list. AutoRAG sorts with pandas' default quicksort, which
    # does not promise an order for ties; on the reference cases it gave this order too.
    ids, _ = fusion.rrf_pure([["a", "b"], ["c", "d"]], [[2.0, 1.0], [8.0, 4.0]], 1, 4)
    assert ids == ["a", "c", "b", "d"]
    ids, _ = fusion.rrf_pure([["c", "a"], ["b", "c"], ["a", "b"]], [[1, 1], [1, 1], [1, 1]], 10, 3)
    assert ids == ["c", "a", "b"]
    ids, _ = fusion.fuse_per_query(["p", "q"], ["r", "s"], [1.0, 1.0], [1.0, 1.0], "mm", 0.5, 4, -1.0, 0.0)
    assert ids == ["p", "q", "r", "s"]


def test_weighted_rrf_scales_each_list_and_default_weights_are_plain_rrf():
    ids, scores = [["a", "b"], ["c", "a"]], [[2.0, 1.0], [2.0, 1.0]]
    assert fusion.rrf_pure(ids, scores, 60, 3, weights=[1, 1]) == fusion.rrf_pure(ids, scores, 60, 3)
    out, fused = fusion.rrf_pure(ids, scores, 60, 3, weights=[1.0, 2.0])
    got = dict(zip(out, fused))
    assert got["a"] == pytest.approx(1 / 61 + 2 / 62)
    assert got["c"] == pytest.approx(2 / 61)  # only the second list found c: its rank-1 share doubles
    assert got["b"] == pytest.approx(1 / 62)
    plain_order, _ = fusion.rrf_pure([["x", "y"], ["z"]], [[2.0, 1.0], [1.0]], 60, 3)
    assert plain_order.index("x") < plain_order.index("z")  # tie at 1/61 keeps first appearance
    weighted_order, _ = fusion.rrf_pure([["x", "y"], ["z"]], [[2.0, 1.0], [1.0]], 60, 3, weights=[1.0, 2.0])
    assert weighted_order[0] == "z"


def test_top_k_cuts_after_fusing():
    ids, scores = fusion.rrf_pure([["a", "b", "c"], ["c", "b", "a"]], [[3, 2, 1], [3, 2, 1]], 60, 2)
    assert len(ids) == 2 == len(scores)


# --- inputs that would make a silent result are refused -----------------------------------------------------------

@pytest.mark.parametrize("kwargs,match", [
    ({"ids": [["a", "a"], ["b"]], "scores": [[1, 2], [1]]}, "twice"),
    ({"ids": [["a"], ["b"]], "scores": [[math.nan], [1]]}, "finite"),
    ({"ids": [["a", "b"], ["c"]], "scores": [[1], [1]]}, "length"),
    ({"ids": [["a"]], "scores": [[1]]}, "two"),
    ({"rrf_k": 0}, "rrf_k"),
    ({"top_k": 0}, "top_k"),
    ({"weights": [1.0]}, "weights"),
    ({"weights": [1.0, 0.0]}, "weights"),
    ({"weights": [1.0, -2.0]}, "weights"),
    ({"weights": [1.0, math.nan]}, "weights"),
    ({"weights": [1.0, True]}, "weights"),
])
def test_rrf_refuses(kwargs, match):
    args = {"ids": [["a"], ["b"]], "scores": [[1.0], [1.0]], "rrf_k": 60, "top_k": 2, **kwargs}
    with pytest.raises(ValueError, match=match):
        fusion.rrf_pure(**args)


@pytest.mark.parametrize("kwargs,match", [
    ({"lexical_ids": ["b", "b"], "lexical_scores": [1.0, 2.0]}, "twice"),
    ({"lexical_scores": [math.inf]}, "finite"),
    ({"weight": 1.5}, "weight"),
    ({"normalize_method": "minmax"}, "normalize"),
    ({"top_k": 0}, "top_k"),
])
def test_cc_refuses(kwargs, match):
    args = {"semantic_ids": ["a"], "lexical_ids": ["b"], "semantic_scores": [0.5], "lexical_scores": [1.0],
            "normalize_method": "mm", "weight": 0.5, "top_k": 2, "semantic_theoretical_min_value": -1.0,
            "lexical_theoretical_min_value": 0.0, **kwargs}
    with pytest.raises(ValueError, match=match):
        fusion.fuse_per_query(**args)


def test_mm_cannot_tell_all_zero_lexical_scores_from_all_good_but_tmm_can():
    # BM25 returns 0 for a chunk sharing no term with the question. Under mm three such hits count as the best
    # lexical results; under tmm (theoretical minimum 0) they count nothing. Pick tmm for such a retriever.
    mm = dict(zip(*cc(next(c for c in REF["cc"] if c["name"] == "zero_lexical_mm"))))
    tmm = dict(zip(*cc(next(c for c in REF["cc"] if c["name"] == "zero_lexical_tmm"))))
    assert mm["e"] == 0.5  # (1 - 0.5) * 1.0
    assert tmm["e"] == 0.0
