"""The spike's system for labkit: BM25 over page-bounded chunks, tokenized with kiwi (`kiwi-bm25`).

Only retrieval is implemented (`labkit run --retrieval-only`): the answer step needs a model API, which the spike
does not call. `run()` raises NotImplementedError, which labkit treats as "stop the batch", not as a failed question.

What labkit receives per question (labkit.systems):
- `context`: the top `retrieval.k` chunks, each {chunk_id, source, page, content, score} from the index folder.
  A chunk that shares no token with the question (BM25 score 0) is never returned, so a question the corpus has no
  words for gets an empty context instead of the first chunks of the first file;
- `steps["pool"]`: the top `retrieval.pool` chunks before the cut to k (same rule), so `pool_page_hit` shows what a
  reranker could still fix;
- `steps["index_key"]`: the key recorded in the loaded folder's build.json; labkit fails the question if the
  config's differs.
`ready()` loads the index and checks it against the config and its inputs (spike.index.verify): a stale index stops
the batch before the first question. Ties keep corpus order (a stable sort), so two runs return the same list.
Only scope `default` exists (spike.index.SCOPE); another scope is refused.
"""

import threading

from rank_bm25 import BM25Okapi

from labkit.systems import register_system

from .index import SCOPE, check_scope, index_folder, load, verify
from .tokenizers import get_tokenizer


class StaleIndex(RuntimeError):
    pass


class KiwiBM25:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.k = cfg["retrieval"]["k"]
        self.pool_k = max(cfg["retrieval"].get("pool", self.k), self.k)
        self.tokenize = get_tokenizer(cfg["retrieval"]["tokenizer"])
        self._scopes: dict[str, tuple[list[dict], BM25Okapi, str]] = {}
        self._lock = threading.Lock()

    def _scope(self, scope: str):
        check_scope(scope)
        with self._lock:  # labkit runs questions on several threads; load and check each scope once
            if scope not in self._scopes:
                folder = index_folder(self.cfg, scope)
                problems = verify(folder, self.cfg)
                if problems:
                    raise StaleIndex("; ".join(problems))
                chunks, tokens, record = load(folder)
                self._scopes[scope] = (chunks, BM25Okapi(tokens), record["index_key"])
            return self._scopes[scope]

    def ready(self) -> tuple[bool, str]:
        """Loads and checks the index and warms the tokenizer before the batch, so the first questions' latency is
        the search, not the start-up (else labkit's p90 latency reports the model load)."""
        try:
            self._scope(SCOPE)
        except StaleIndex as e:
            return False, str(e)
        self.tokenize(["warm up"])
        return True, ""

    def _ranked(self, question: str, scope: str) -> tuple[list[dict], str]:
        chunks, bm25, key = self._scope(scope)
        scores = bm25.get_scores(self.tokenize([question])[0])
        order = sorted(range(len(chunks)), key=lambda i: -scores[i])  # stable: ties keep corpus order
        hits = [{**chunks[i], "score": float(scores[i])} for i in order[: self.pool_k] if scores[i] > 0]
        return hits, key

    def retrieve(self, question: str, scope: str, steps: dict | None = None) -> list[dict]:
        pool, key = self._ranked(question, scope)
        if steps is not None:
            steps["pool"] = pool
            steps["index_key"] = key
        return pool[: self.k]

    def run(self, question: str, scope: str) -> dict:
        raise NotImplementedError("the spike has no answer step (it needs a model API); use --retrieval-only")


@register_system("kiwi-bm25")
def make_kiwi_bm25(cfg: dict) -> KiwiBM25:
    return KiwiBM25(cfg)
