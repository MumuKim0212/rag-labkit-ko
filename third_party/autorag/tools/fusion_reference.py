"""Record what AutoRAG's own fusion functions return, as a test fixture for this project's port (src/labkit_ko/fusion.py).
Run with a venv where AutoRAG (commit in ../README.md) is installed, not this project's:

    <autorag-venv>/python -I third_party/autorag/tools/fusion_reference.py tests/data/autorag_fusion_reference.json

Each case keeps the inputs and the output as {id: fused score} plus the order. NaN is written as the string "nan".
"""

import json
import math
import sys

from autorag.nodes.hybridretrieval.hybrid_cc import fuse_per_query, normalize_method_dict
from autorag.nodes.hybridretrieval.hybrid_rrf import rrf_pure

RRF_CASES = [
    {"name": "overlap", "ids": [["a", "b", "c"], ["b", "d", "a"]], "scores": [[0.9, 0.8, 0.7], [12.0, 9.0, 3.0]],
     "rrf_k": 60},
    {"name": "tied_lexical_scores", "ids": [["x", "y", "z"], ["y", "x", "w"]], "scores": [[3, 2, 1], [5, 5, 1]],
     "rrf_k": 60},
    {"name": "no_overlap_small_k", "ids": [["a", "b"], ["c", "d"]], "scores": [[2.0, 1.0], [8.0, 4.0]], "rrf_k": 1},
    {"name": "three_lists", "ids": [["a", "b"], ["b", "c"], ["c", "a"]], "scores": [[0.5, 0.4], [7.0, 1.0], [0.9, 0.1]],
     "rrf_k": 10},
]

SEM_IDS, SEM_SCORES = ["a", "b", "c", "d"], [0.82, 0.75, 0.4, 0.1]
CC_CASES = []
for method in ("mm", "tmm", "z", "dbsf"):
    for weight in (0.3, 0.5, 0.7):
        CC_CASES.append({"name": f"normal_{method}_{weight}", "method": method, "weight": weight,
                         "ids": [SEM_IDS, ["c", "e", "a", "f"]], "scores": [SEM_SCORES, [14.2, 9.1, 3.3, 0.5]]})
    CC_CASES.append({"name": f"equal_lexical_{method}", "method": method, "weight": 0.5,
                     "ids": [SEM_IDS, ["c", "e", "a"]], "scores": [SEM_SCORES, [2.0, 2.0, 2.0]]})
    CC_CASES.append({"name": f"zero_lexical_{method}", "method": method, "weight": 0.5,
                     "ids": [SEM_IDS, ["c", "e", "a"]], "scores": [SEM_SCORES, [0.0, 0.0, 0.0]]})
    CC_CASES.append({"name": f"single_lexical_{method}", "method": method, "weight": 0.5,
                     "ids": [SEM_IDS, ["e"]], "scores": [SEM_SCORES, [4.0]]})


def clean(x):
    return "nan" if isinstance(x, float) and math.isnan(x) else float(x)


def main(out: str) -> int:
    result = {"source": "AutoRAG legacy 4b71027: autorag/nodes/hybridretrieval/hybrid_rrf.py rrf_pure, "
                        "hybrid_cc.py fuse_per_query and normalize_method_dict, run with AutoRAG's own venv",
              "rrf": [], "cc": [], "normalize": []}
    for case in RRF_CASES:
        top_k = len({i for ids in case["ids"] for i in ids})
        ids, scores = rrf_pure(tuple(case["ids"]), tuple(case["scores"]), case["rrf_k"], top_k)
        result["rrf"].append({**case, "out_order": list(ids), "out": dict(zip(ids, map(clean, scores)))})
    for case in CC_CASES:
        top_k = len({i for ids in case["ids"] for i in ids})
        ids, scores = fuse_per_query(case["ids"][0], case["ids"][1], case["scores"][0], case["scores"][1],
                                     normalize_method=case["method"], weight=case["weight"], top_k=top_k,
                                     semantic_theoretical_min_value=-1.0, lexical_theoretical_min_value=0.0)
        result["cc"].append({**case, "out_order": list(ids), "out": dict(zip(ids, map(clean, scores)))})
    for method, func in normalize_method_dict.items():
        for scores, fixed_min in (([2.0, 2.0, 2.0], 0.0), ([0.0, 0.0], 0.0), ([4.0], 0.0), ([3.0, 1.0, 2.0], 0.0)):
            result["normalize"].append({"method": method, "scores": scores, "fixed_min": fixed_min,
                                        "out": [clean(v) for v in func(scores, fixed_min)]})
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("ok", len(result["rrf"]), "rrf,", len(result["cc"]), "cc,", len(result["normalize"]), "normalize")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
