"""Fusing two or more ranked lists: RRF, and CC (a weighted sum of normalized scores). labkit_ko.system uses RRF for
`retrieval.method: hybrid` (BM25 + dense); CC is not wired into a system.

Adapted from AutoRAG (legacy) autorag/nodes/hybridretrieval/hybrid_rrf.py (`rrf_pure`, `rrf_calculate`) and
hybrid_cc.py (`fuse_per_query`, `normalize_mm`, `normalize_tmm`, `normalize_z`, `normalize_dbsf`),
Copyright (c) 2025 NomaDamas / Marker Inc., Apache License 2.0 (see third_party/autorag/LICENSE).
Rewritten without pandas and numpy, with the same signatures. Where AutoRAG's result is finite the result is the
same (tests/test_fusion.py compares against AutoRAG's own outputs). Changed:

- **Zero denominators.** AutoRAG divides by max - min (mm), max - theoretical min (tmm) or the standard deviation
  (z, dbsf), so a list whose scores are all equal, or that has one result, normalizes to NaN; `fillna(0)` then
  turns every NaN into 0 and that retriever adds nothing to any id, silently. Here equal scores normalize to the
  value the method gives the best (mm: 1) or the mean (z: 0, dbsf: 0.5); tmm scores at the theoretical minimum give
  0. mm cannot tell "all equally good" from "all zero" (BM25 returns 0 for no shared term): use tmm for a retriever
  that can return zeros. With z a one-valued list still adds 0 to every id, as an id a list did not return counts 0.
- **Ties.** Equal fused scores keep the order the ids first appeared in (the first list in order, then ids new in
  later lists). AutoRAG's pandas sort promises no order for ties. Ranks inside one list are by score, not list
  position, and equal scores share the best rank (pandas `rank(method="min")`, kept).
- **Refused inputs** (AutoRAG gives a silent result for these): an id twice in one list (pandas kept the last
  score), a score that is not finite, ids and scores of different lengths, fewer than two lists for RRF, a score
  below tmm's theoretical minimum, rrf_k or top_k below 1, a weight outside [0, 1], an unknown method.
"""

import math
import statistics


def _finite(scores: list[float]) -> list[float]:
    scores = [float(s) for s in scores]
    if not scores:
        return scores
    if not all(math.isfinite(s) for s in scores):
        raise ValueError(f"scores must be finite numbers, got {scores}")
    return scores


def normalize_mm(scores: list[float], fixed_min_value: float = 0.0) -> list[float]:
    scores = _finite(scores)
    if not scores:
        return []
    lo, hi = min(scores), max(scores)
    if hi == lo:
        return [1.0] * len(scores)  # every score is the maximum
    return [(s - lo) / (hi - lo) for s in scores]


def normalize_tmm(scores: list[float], fixed_min_value: float) -> list[float]:
    scores = _finite(scores)
    if not scores:
        return []
    if min(scores) < fixed_min_value:
        raise ValueError(f"score {min(scores)} is below the theoretical minimum {fixed_min_value}: the minimum is "
                         "set wrong for this retriever")
    hi = max(scores)
    if hi == fixed_min_value:
        return [0.0] * len(scores)  # every score is at the theoretical minimum
    return [(s - fixed_min_value) / (hi - fixed_min_value) for s in scores]


def normalize_z(scores: list[float], fixed_min_value: float = 0.0) -> list[float]:
    scores = _finite(scores)
    if not scores:
        return []
    mean, std = statistics.fmean(scores), statistics.pstdev(scores)
    if std == 0:
        return [0.0] * len(scores)  # every score is the mean
    return [(s - mean) / std for s in scores]


def normalize_dbsf(scores: list[float], fixed_min_value: float = 0.0) -> list[float]:
    scores = _finite(scores)
    if not scores:
        return []
    mean, std = statistics.fmean(scores), statistics.pstdev(scores)
    if std == 0:
        return [0.5] * len(scores)  # the mean, which dbsf maps to the middle of mean +- 3 sd
    lo, hi = mean - 3 * std, mean + 3 * std
    return [(s - lo) / (hi - lo) for s in scores]


NORMALIZERS = {"mm": normalize_mm, "tmm": normalize_tmm, "z": normalize_z, "dbsf": normalize_dbsf}


def _check_list(ids: list[str], scores: list[float], name: str) -> list[float]:
    if len(ids) != len(scores):
        raise ValueError(f"{name}: {len(ids)} ids but {len(scores)} scores (length differs)")
    if len(set(ids)) != len(ids):
        twice = sorted({i for i in ids if list(ids).count(i) > 1})
        raise ValueError(f"{name}: ids {twice} appear twice in one list")
    return _finite(scores)


def _ranks(scores: list[float]) -> list[int]:
    """Rank by score, best first; equal scores share the smallest rank (pandas rank(method="min"))."""
    return [1 + sum(1 for other in scores if other > s) for s in scores]


def _union(ids: list[list[str]]) -> list[str]:
    seen: dict[str, None] = {}
    for one in ids:
        for i in one:
            seen.setdefault(i, None)
    return list(seen)


def _top(fused: dict[str, float], top_k: int) -> tuple[list[str], list[float]]:
    order = sorted(fused, key=lambda i: -fused[i])  # stable: ties keep first-appearance order
    return order[:top_k], [fused[i] for i in order[:top_k]]


def rrf_pure(ids: list[list[str]], scores: list[list[float]], rrf_k: int, top_k: int,
             weights: list[float] | None = None) -> tuple[list[str], list[float]]:
    """Reciprocal rank fusion: each list adds weight / (rank + rrf_k) to each id it returned. `weights` (one positive
    number per list) defaults to 1 for every list, which is plain RRF and gives the same floats as before weights
    existed (1.0 / x == 1 / x)."""
    if len(ids) != len(scores):
        raise ValueError(f"{len(ids)} id lists but {len(scores)} score lists (length differs)")
    if len(ids) < 2:
        raise ValueError("RRF needs at least two lists to fuse")
    if rrf_k < 1 or top_k < 1:
        raise ValueError(f"rrf_k and top_k must be at least 1, got rrf_k={rrf_k}, top_k={top_k}")
    if weights is None:
        weights = [1.0] * len(ids)
    if len(weights) != len(ids):
        raise ValueError(f"{len(ids)} lists but {len(weights)} weights (length differs)")
    if not all(isinstance(w, (int, float)) and not isinstance(w, bool) and math.isfinite(w) and w > 0
               for w in weights):
        raise ValueError(f"weights must be finite numbers above 0, got {weights}")
    checked = [_check_list(i, s, f"list {n}") for n, (i, s) in enumerate(zip(ids, scores))]
    fused = {i: 0.0 for i in _union(ids)}
    for one_ids, one_scores, weight in zip(ids, checked, weights):
        for i, rank in zip(one_ids, _ranks(one_scores)):
            fused[i] += weight / (rank + rrf_k)
    return _top(fused, top_k)


def fuse_per_query(semantic_ids: list[str], lexical_ids: list[str], semantic_scores: list[float],
                   lexical_scores: list[float], normalize_method: str, weight: float, top_k: int,
                   semantic_theoretical_min_value: float, lexical_theoretical_min_value: float
                   ) -> tuple[list[str], list[float]]:
    """Convex combination: weight * semantic + (1 - weight) * lexical, each normalized; an id a list did not return
    counts 0 there (AutoRAG's fillna(0))."""
    if normalize_method not in NORMALIZERS:
        raise ValueError(f"unknown normalize_method {normalize_method!r}; choose from {sorted(NORMALIZERS)}")
    if not 0.0 <= weight <= 1.0:
        raise ValueError(f"weight must be in [0, 1], got {weight}")
    if top_k < 1:
        raise ValueError(f"top_k must be at least 1, got {top_k}")
    semantic_scores = _check_list(semantic_ids, semantic_scores, "semantic")
    lexical_scores = _check_list(lexical_ids, lexical_scores, "lexical")
    normalize = NORMALIZERS[normalize_method]
    sem = dict(zip(semantic_ids, normalize(semantic_scores, semantic_theoretical_min_value)))
    lex = dict(zip(lexical_ids, normalize(lexical_scores, lexical_theoretical_min_value)))
    fused = {i: weight * sem.get(i, 0.0) + (1.0 - weight) * lex.get(i, 0.0)
             for i in _union([semantic_ids, lexical_ids])}
    return _top(fused, top_k)
