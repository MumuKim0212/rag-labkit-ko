"""labkit_ko's system for labkit: BM25 over page-bounded chunks, tokenized with kiwi, and a one-call answer step
(`kiwi-bm25`).

What labkit receives per question (labkit.systems):
- `context`: the top `retrieval.k` chunks, each {chunk_id, source, page, content, score} from the index folder:
  exactly what the answer model reads. A chunk that shares no token with the question (BM25 score 0) is never
  returned, so a question the corpus has no words for gets an empty context instead of the first chunks of the
  first file;
- `steps["pool"]`: the top `retrieval.pool` chunks before the cut to k (same rule), so `pool_page_hit` shows what a
  reranker could still fix;
- `steps["index_key"]`: the key recorded in the loaded folder's build.json; labkit fails the question if the
  config's differs;
- `steps["calls"]`: the answer call (node `answer`), recorded even when its reply is refused (it was billed).
`ready()` loads the index and checks it against the config and its inputs (labkit_ko.index.verify), and checks the
answer prompt file when it exists: a stale index or a broken prompt stops the batch before the first question.
Ties keep corpus order (a stable sort), so two runs return the same list. Only scope `default` exists.

Retrieval method (`retrieval.method`, default `bm25`):
- `bm25`: the ranking above.
- `hybrid`: BM25 and dense retrieval fused by reciprocal rank fusion (labkit_ko.fusion.rrf_pure, `retrieval.rrf_k`,
  default 60; `retrieval.dense_weight`, default 1, multiplies the dense list's share, 1 / (rank + rrf_k), while BM25's
  stays 1: plain RRF unless set; a value above 1 lets a chunk only dense found outrank chunks both lists found;
  setting it with `bm25` is an error, since it would do nothing). The question is embedded once (config `embedding: {provider, model, dims}`, role `query`,
  labkit_ko.embeddings), recorded in `steps["calls"]` (node `retrieve.embed`, kind `embedding`), and scored against
  the index's vectors.npy by dot product (the vectors have unit length). Each list keeps its top `retrieval.pool`
  (BM25 still drops score-0 chunks; dense keeps its top `pool`, ties in corpus order); the fused list is cut to
  `pool` for `steps["pool"]` and to `k` for the context, with the fused score as `score`. `steps["lists"]` keeps both
  input lists' chunk ids in rank order, to see which list found a chunk. A question no chunk shares a token with
  still gets a dense context.

Answer step (`run`), one model call:
- config `answer: {provider: gemini, model: ..., prompt: prompts/answer_v1.md, temperature: 0}`; the prompt file
  follows labkit_ko.promptfile, with placeholders {question} and {context};
- the context is the k chunks numbered [1]..[k], each with its file and page;
- the reply is one JSON object {"answerable": bool, "answer": str, "sources": [int]} (the Gemini adapter asks for
  that schema). `answerable: false` -> status `abstained` with no citations; else `answered`, and each source number
  is mapped in code to its chunk's {chunk_id, source, page}. A number outside 1..k is dropped and listed in
  `steps["invalid_sources"]`; the model never writes a file name or page itself;
- `answer` is the model's text followed by the source list (`출처: [1] 파일 p.3`), what a user would see;
  `steps["answer_text"]` keeps the model's text alone, so a comparison can tell a changed answer from a
  changed source list (labkit_ko.pairs);
- no context (no chunk shares a token with the question): `abstained` without a model call;
- a reply that is not that object: status `error` with the call kept in `steps`, so labkit reports it as a failed
  question (rerun retries it) and its cost shows as wasted.
"""

import json
import math
import threading
import time

import numpy as np
from rank_bm25 import BM25Okapi

from labkit.cost import record_call
from labkit.paths import project_root
from labkit.systems import register_system

from . import promptfile
from .embeddings import get_embedder
from .fusion import rrf_pure
from .index import SCOPE, check_scope, embedding_settings, index_folder, load, load_vectors, verify
from .providers import get_provider, register_json_prompt
from .qagen import UnusableReply, call
from .tokenizers import get_tokenizer

ANSWER_FIELDS = ("question", "context")
ANSWER_SCHEMA = {"type": "object",
                 "properties": {"answerable": {"type": "boolean"}, "answer": {"type": "string"},
                                "sources": {"type": "array", "items": {"type": "integer"}}},
                 "required": ["answerable", "answer", "sources"]}
NO_CONTEXT = "제공된 문서에서 관련 내용을 찾지 못했습니다."
SOURCES_PREFIX = "\n\n출처: "  # what run() puts between the model's text and the source list
METHODS = ("bm25", "hybrid")
DEFAULT_RRF_K = 60


class StaleIndex(RuntimeError):
    pass


def format_context(units: list[dict]) -> str:
    return "\n\n".join(f"[{i}] {u['source']} p.{u['page']}\n{u['content']}" for i, u in enumerate(units, 1))


def parse_answer(text: str) -> tuple[bool, str, list[int]]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        raise ValueError(f"answer reply is not JSON: {text[:200]!r}") from None
    if not isinstance(value, dict):
        raise ValueError(f"answer reply is not a JSON object: {text[:200]!r}")
    answerable, answer, sources = value.get("answerable"), value.get("answer"), value.get("sources")
    if not isinstance(answerable, bool):
        raise ValueError(f"answer reply has no boolean `answerable`: {text[:200]!r}")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError(f"answer reply has no `answer` text: {text[:200]!r}")
    if not isinstance(sources, list) or not all(isinstance(n, int) and not isinstance(n, bool) for n in sources):
        raise ValueError(f"answer reply `sources` is not a list of whole numbers: {text[:200]!r}")
    return answerable, answer.strip(), sources


def cite(units: list[dict], sources: list[int]) -> tuple[list[dict], list[int], list[int]]:
    """(citations, the source numbers used, the numbers outside 1..k); a chunk cited twice is listed once."""
    citations, used, invalid, seen = [], [], [], set()
    for n in sources:
        if not 1 <= n <= len(units):
            invalid.append(n)
            continue
        u = units[n - 1]
        if u["chunk_id"] not in seen:
            seen.add(u["chunk_id"])
            used.append(n)
            citations.append({"chunk_id": u["chunk_id"], "source": u["source"], "page": u["page"]})
    return citations, used, invalid


class KiwiBM25:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.k = cfg["retrieval"]["k"]
        self.pool_k = max(cfg["retrieval"].get("pool", self.k), self.k)
        self.tokenize = get_tokenizer(cfg["retrieval"]["tokenizer"])
        self.method = cfg["retrieval"].get("method", "bm25")
        if self.method not in METHODS:
            raise ValueError(f"retrieval.method must be one of {METHODS}, got {self.method!r}")
        self.embed = None
        if self.method == "hybrid":
            emb = embedding_settings(cfg)
            if not emb:
                raise ValueError("retrieval.method hybrid needs an `embedding: {provider, model, dims}` section")
            self.embed = get_embedder(emb["provider"], emb["model"], emb["dims"])
            self.rrf_k = cfg["retrieval"].get("rrf_k", DEFAULT_RRF_K)
        dense_weight = cfg["retrieval"].get("dense_weight")
        if dense_weight is not None and self.method != "hybrid":
            raise ValueError(f"retrieval.dense_weight only applies to method hybrid, not {self.method!r}")
        if dense_weight is not None and (isinstance(dense_weight, bool) or not isinstance(dense_weight, (int, float))
                                         or not math.isfinite(dense_weight) or dense_weight <= 0):
            raise ValueError(f"retrieval.dense_weight must be a finite number above 0, got {dense_weight!r}")
        self.dense_weight = float(dense_weight) if dense_weight is not None else 1.0
        self._scopes: dict[str, tuple] = {}
        self._lock = threading.Lock()
        self._prompt: tuple[str, str] | None = None
        self._complete = None

    def _scope(self, scope: str):
        check_scope(scope)
        with self._lock:  # labkit runs questions on several threads; load and check each scope once
            if scope not in self._scopes:
                folder = index_folder(self.cfg, scope)
                problems = verify(folder, self.cfg)
                if problems:
                    raise StaleIndex("; ".join(problems))
                chunks, tokens, record = load(folder)
                vectors = load_vectors(folder, len(chunks)) if self.method == "hybrid" else None
                self._scopes[scope] = (chunks, BM25Okapi(tokens), record["index_key"], vectors)
            return self._scopes[scope]

    def _answer_setup(self):
        with self._lock:
            if self._prompt is None:
                answer = self.cfg.get("answer") or {}
                if not answer.get("model") or not answer.get("prompt"):
                    raise ValueError("answer.model and answer.prompt must be set in the config for an answer run")
                system, user = promptfile.load(project_root() / answer["prompt"], ANSWER_FIELDS)
                register_json_prompt(system, ANSWER_SCHEMA)
                self._complete = get_provider(answer.get("provider", "gemini"), answer["model"])
                self._prompt = (system, user)
            return self._prompt, self._complete

    def ready(self) -> tuple[bool, str]:
        """Loads and checks the index and warms the tokenizer before the batch, so the first questions' latency is
        the search, not the start-up (else labkit's p90 latency reports the model load). Checks the answer prompt
        when its file exists (a retrieval-only run does not need it)."""
        try:
            self._scope(SCOPE)
        except StaleIndex as e:
            return False, str(e)
        prompt = (self.cfg.get("answer") or {}).get("prompt")
        if prompt and (project_root() / prompt).is_file():
            try:
                promptfile.load(project_root() / prompt, ANSWER_FIELDS)
            except ValueError as e:
                return False, str(e)
        self.tokenize(["warm up"])
        return True, ""

    def _bm25(self, question: str, chunks: list[dict], bm25: BM25Okapi) -> list[tuple[int, float]]:
        scores = bm25.get_scores(self.tokenize([question])[0])
        order = sorted(range(len(chunks)), key=lambda i: -scores[i])  # stable: ties keep corpus order
        return [(i, float(scores[i])) for i in order[: self.pool_k] if scores[i] > 0]

    def _dense(self, question: str, vectors: np.ndarray, steps: dict) -> list[tuple[int, float]]:
        reply = self.embed(question, "query")
        record_call(steps, node="retrieve.embed", model=reply.model, kind="embedding",
                    input_tokens=reply.input_tokens, seconds=reply.seconds)
        scores = vectors @ np.asarray(reply.vector, dtype=np.float32)
        order = np.argsort(-scores, kind="stable")[: self.pool_k]  # stable: ties keep corpus order
        return [(int(i), float(scores[i])) for i in order]

    def _ranked(self, question: str, scope: str, steps: dict) -> tuple[list[dict], str]:
        chunks, bm25, key, vectors = self._scope(scope)
        lexical = self._bm25(question, chunks, bm25)
        if self.method == "bm25":
            return [{**chunks[i], "score": s} for i, s in lexical], key
        dense = self._dense(question, vectors, steps)
        ids = [[chunks[i]["chunk_id"] for i, _ in lexical], [chunks[i]["chunk_id"] for i, _ in dense]]
        steps["lists"] = {"bm25": ids[0], "dense": ids[1]}
        fused_ids, fused_scores = rrf_pure(ids, [[s for _, s in lexical], [s for _, s in dense]], self.rrf_k,
                                           self.pool_k, weights=[1.0, self.dense_weight])
        by_id = {c["chunk_id"]: c for c in chunks}
        return [{**by_id[i], "score": float(s)} for i, s in zip(fused_ids, fused_scores)], key

    def retrieve(self, question: str, scope: str, steps: dict | None = None) -> list[dict]:
        own = steps if steps is not None else {"calls": []}
        pool, key = self._ranked(question, scope, own)
        if steps is not None:
            steps["pool"] = pool
            steps["index_key"] = key
        return pool[: self.k]

    def run(self, question: str, scope: str) -> dict:
        steps: dict = {"calls": []}
        start = time.perf_counter()
        context = self.retrieve(question, scope, steps)
        searches = [{"query": question, "chunk_ids": [u["chunk_id"] for u in context],
                     "seconds": time.perf_counter() - start}]
        base = {"context": context, "searches": searches, "n_searches": 1, "steps": steps}
        if not context:
            return {**base, "status": "abstained", "answer": NO_CONTEXT, "citations": []}
        (system, user), complete = self._answer_setup()
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": promptfile.fill(user, {"question": question.strip(),
                                                                         "context": format_context(context)})}]
        try:
            text = call(complete, messages, "answer", steps, float((self.cfg.get("answer") or {}).get("temperature", 0)))
            answerable, answer, sources = parse_answer(text)
        except (UnusableReply, ValueError) as e:
            return {**base, "status": "error", "error": f"{type(e).__name__}: {e}"}
        steps["answer_text"] = answer
        if not answerable:
            return {**base, "status": "abstained", "answer": answer, "citations": []}
        citations, used, invalid = cite(context, sources)
        if invalid:
            steps["invalid_sources"] = invalid
        listing = "; ".join(f"[{n}] {context[n - 1]['source']} p.{context[n - 1]['page']}" for n in used)
        return {**base, "status": "answered", "answer": answer + (f"{SOURCES_PREFIX}{listing}" if listing else ""),
                "citations": citations}


@register_system("kiwi-bm25")
def make_kiwi_bm25(cfg: dict) -> KiwiBM25:
    return KiwiBM25(cfg)
