"""`retrieval.method: hybrid` (BM25 + dense, RRF) with the fake embedder, in a temporary project (conftest.py)."""

import json

import numpy as np
import pytest

from labkit.config import load_config
from labkit.contract import check_result, plain
from labkit_ko import index
from labkit_ko.embeddings import gemini_text, get_embedder, make_fake
from labkit_ko.system import KiwiBM25


def configs(project):
    cfg = load_config(project / "configs" / "baseline.yaml")
    hybrid = {**cfg, "retrieval": {**cfg["retrieval"], "method": "hybrid"},
              "embedding": {"provider": "fake", "model": "fake-embedding", "dims": 64}}
    return cfg, hybrid


def test_hybrid_gets_its_own_folder_and_bm25_keeps_its_key(project):
    cfg, hybrid = configs(project)
    assert index.index_folder(hybrid, "default") != index.index_folder(cfg, "default")
    other_dims = {**hybrid, "embedding": {**hybrid["embedding"], "dims": 32}}
    assert index.index_folder(other_dims, "default") != index.index_folder(hybrid, "default")
    same = {**hybrid, "retrieval": {**hybrid["retrieval"], "k": 2, "rrf_k": 10}}  # not index settings
    assert index.index_folder(same, "default") == index.index_folder(hybrid, "default")


def test_build_writes_one_unit_vector_per_chunk_and_records_the_calls(project):
    _, hybrid = configs(project)
    folder = index.build(hybrid)
    chunks, _, record = index.load(folder)
    vectors = index.load_vectors(folder, len(chunks))
    assert vectors.shape == (len(chunks), 64)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)
    assert len(record["calls"]) == len(chunks)
    assert {c["kind"] for c in record["calls"]} == {"embedding"} and record["calls"][0]["node"] == "index.embed"
    assert record["embedding"] == {"provider": "fake", "model": "fake-embedding", "dims": 64,
                                   "document_title": "file name without extension"}
    # row i is chunk i embedded as a document titled by its file name
    embed = make_fake("fake-embedding", 64)
    expected = embed(chunks[3]["content"], "document", index.document_title(chunks[3])).vector
    assert np.allclose(vectors[3], expected, atol=1e-6)


def test_hybrid_context_passes_the_contract_and_records_the_query_embedding(project):
    _, hybrid = configs(project)
    index.build(hybrid)
    system = KiwiBM25(hybrid)
    assert system.ready() == (True, "")
    steps = {"calls": []}
    units = system.retrieve("비밀번호는 최소 몇 자여야 하나요?", "default", steps)
    result = plain({"status": "retrieval_only", "context": units, "steps": steps,
                    "searches": [{"query": "q", "chunk_ids": [u["chunk_id"] for u in units]}]})
    assert check_result(result) is None
    assert len(units) == hybrid["retrieval"]["k"] and len(steps["pool"]) == hybrid["retrieval"]["pool"]
    assert [c["kind"] for c in steps["calls"]] == ["embedding"] and steps["calls"][0]["node"] == "retrieve.embed"
    assert set(steps["lists"]) == {"bm25", "dense"} and len(steps["lists"]["dense"]) == hybrid["retrieval"]["pool"]
    scores = [u["score"] for u in steps["pool"]]
    assert scores == sorted(scores, reverse=True)
    assert units[0]["source"] == "보안정책.pdf"  # found by both lists


def test_hybrid_ranks_the_same_twice_and_answers_a_question_bm25_cannot(project):
    cfg, hybrid = configs(project)
    index.build(cfg)
    index.build(hybrid)
    q = "출장 영수증은 언제까지 제출해야 하나요?"
    assert KiwiBM25(hybrid).retrieve(q, "default") == KiwiBM25(hybrid).retrieve(q, "default")
    nothing_shared = "zzqx"
    assert KiwiBM25(cfg).retrieve(nothing_shared, "default") == []
    assert len(KiwiBM25(hybrid).retrieve(nothing_shared, "default")) == hybrid["retrieval"]["k"]


def test_a_hybrid_index_without_vectors_is_not_ready(project):
    _, hybrid = configs(project)
    folder = index.build(hybrid)
    (folder / "vectors.npy").unlink()
    ok, why = KiwiBM25(hybrid).ready()
    assert not ok and "vectors.npy" in why


def test_hybrid_needs_an_embedding_section_and_a_known_method(project):
    cfg, _ = configs(project)
    with pytest.raises(ValueError, match="embedding"):
        KiwiBM25({**cfg, "retrieval": {**cfg["retrieval"], "method": "hybrid"}})
    with pytest.raises(ValueError, match="method"):
        KiwiBM25({**cfg, "retrieval": {**cfg["retrieval"], "method": "dense"}})


def test_dense_weight_reorders_hybrid_only_and_is_refused_where_it_would_do_nothing(project):
    cfg, hybrid = configs(project)
    index.build(cfg)
    index.build(hybrid)
    q = "출장 영수증은 언제까지 제출해야 하나요?"
    plain = KiwiBM25(hybrid).retrieve(q, "default")
    assert KiwiBM25({**hybrid, "retrieval": {**hybrid["retrieval"], "dense_weight": 1}}).retrieve(q, "default") == plain
    plain_steps, heavy_steps = {"calls": []}, {"calls": []}
    KiwiBM25(hybrid).retrieve(q, "default", plain_steps)
    KiwiBM25({**hybrid, "retrieval": {**hybrid["retrieval"], "dense_weight": 3}}).retrieve(q, "default", heavy_steps)
    assert heavy_steps["lists"] == plain_steps["lists"]  # the weight changes the fusion, not the two lists
    plain_ids = [u["chunk_id"] for u in plain_steps["pool"]]
    heavy_ids = [u["chunk_id"] for u in heavy_steps["pool"]]
    assert heavy_ids != plain_ids
    top_dense = plain_steps["lists"]["dense"][0]
    assert heavy_ids.index(top_dense) <= plain_ids.index(top_dense)  # dense's first choice never moves down
    same = {**hybrid, "retrieval": {**hybrid["retrieval"], "dense_weight": 2}}
    assert index.index_folder(same, "default") == index.index_folder(hybrid, "default")  # not an index setting
    with pytest.raises(ValueError, match="dense_weight"):
        KiwiBM25({**cfg, "retrieval": {**cfg["retrieval"], "dense_weight": 2}})
    for bad in (0, -1, "2", True):
        with pytest.raises(ValueError, match="dense_weight"):
            KiwiBM25({**hybrid, "retrieval": {**hybrid["retrieval"], "dense_weight": bad}})


def test_gemini_embedding_2_prefixes_and_refusals():
    assert gemini_text("노란 과일은?", "query") == "task: search result | query: 노란 과일은?"
    assert gemini_text("본문", "document", "약관") == "title: 약관 | text: 본문"
    assert gemini_text("본문", "document") == "title: none | text: 본문"
    with pytest.raises(ValueError, match="role"):
        gemini_text("본문", "passage")
    with pytest.raises(ValueError, match="not supported"):
        get_embedder("gemini", "gemini-embedding-001", 768)
    with pytest.raises(ValueError, match="128..3072"):
        get_embedder("gemini", "gemini-embedding-2", 4096)
    with pytest.raises(ValueError, match="dims"):
        get_embedder("fake", "fake-embedding", 0)


def test_a_gemini_query_embedding_retries_a_503(monkeypatch):
    from types import SimpleNamespace

    from google.genai import errors

    from labkit_ko import providers

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    waits = []
    monkeypatch.setattr(providers, "_sleep", waits.append)
    reply = SimpleNamespace(embeddings=[SimpleNamespace(values=[3.0, 4.0] + [0.0] * 126)],
                            usage_metadata=SimpleNamespace(prompt_token_count=7))
    calls = []

    def embed_content(model, contents, config):
        calls.append(contents)
        if len(calls) == 1:
            raise errors.ServerError(503, {"error": {"code": 503, "message": "test", "status": "UNAVAILABLE"}})
        return reply

    monkeypatch.setattr(providers, "_gemini_client", lambda: SimpleNamespace(models=SimpleNamespace(embed_content=embed_content)))
    e = get_embedder("gemini", "gemini-embedding-2", 128)("질문", "query")
    assert len(calls) == 2 and waits == [1] and e.input_tokens == 7 and e.vector[:2] == pytest.approx([0.6, 0.8])


@pytest.fixture
def gemini_build(monkeypatch):
    """index.embed_chunks over the real Gemini embedder, its client replaced; waits recorded, not slept."""
    from types import SimpleNamespace

    from labkit_ko import providers

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    waits = {"adapter": [], "build": []}
    monkeypatch.setattr(providers, "_sleep", waits["adapter"].append)
    monkeypatch.setattr(index, "_sleep", waits["build"].append)
    good = SimpleNamespace(embeddings=[SimpleNamespace(values=[3.0, 4.0] + [0.0] * 126)],
                           usage_metadata=SimpleNamespace(prompt_token_count=7))

    def make(failures, reply=good):
        calls = []

        def embed_content(model, contents, config):
            calls.append(contents)
            if failures:
                raise failures.pop(0)
            return reply
        monkeypatch.setattr(providers, "_gemini_client",
                            lambda: SimpleNamespace(models=SimpleNamespace(embed_content=embed_content)))
        cfg = {"embedding": {"provider": "gemini", "model": "gemini-embedding-2", "dims": 128}}
        chunk = {"content": "본문", "source": "a.pdf", "page": 1}
        return (lambda: index.embed_chunks(cfg, [chunk])), calls, waits
    return make


def gemini_error(kind, code, status):
    from google.genai import errors

    return getattr(errors, kind)(code, {"error": {"code": code, "message": "test", "status": status}})


def test_a_rate_limit_that_outlasts_the_adapter_retry_does_not_stop_the_build(gemini_build):
    build, calls, waits = gemini_build([gemini_error("ClientError", 429, "RESOURCE_EXHAUSTED") for _ in range(7)])
    vectors, recorded = build()
    assert len(calls) == 8 and vectors.shape == (1, 128) and len(recorded) == 1
    assert waits == {"adapter": [1, 2, 4, 8, 1, 2], "build": [1]}


@pytest.mark.parametrize("why", ["bad request", "reply fails its check"])
def test_an_error_that_is_not_transient_stops_the_build_after_one_call(gemini_build, why):
    from types import SimpleNamespace

    if why == "bad request":
        build, calls, waits = gemini_build([gemini_error("ClientError", 400, "INVALID_ARGUMENT")])
        expected = Exception
    else:  # billed, yet unusable: asking again would pay again for the same reply
        short = SimpleNamespace(embeddings=[SimpleNamespace(values=[1.0] * 64)],
                                usage_metadata=SimpleNamespace(prompt_token_count=7))
        build, calls, waits = gemini_build([], reply=short)
        expected = ValueError
    with pytest.raises(expected):
        build()
    assert len(calls) == 1 and waits == {"adapter": [], "build": []}
