"""Embedding adapters for dense retrieval: a provider name -> `embed(text, role, title=None) -> Embedding`.

`role` is "query" or "document"; a model that marks the two differently does it here, so the index builder and the
system never format text for a model themselves. Every vector is returned with unit length (cosine = dot product).

- `fake`: deterministic, no calls, for tests. Character bigrams hashed into `dims` buckets, so texts that share
  words get similar vectors; the token count is the number of characters (no API reports it).
- `gemini`: Google's Gemini API (google-genai, key GEMINI_API_KEY). Only `gemini-embedding-2` is supported:
  * it has no `task_type`; the documented text prefixes mark the role instead (checked 2026-12-11,
    https://aistudio.google.com/docs/embeddings): query `task: search result | query: {text}`, document
    `title: {title} | text: {text}` (`title: none` when there is none);
  * several texts in one `embed_content` call come back as ONE aggregated vector (measured 2026-12-11: 3 texts in,
    1 embedding out), so every text is its own call; a reply with another number of vectors is refused;
  * the token count is the reply's `usage_metadata.prompt_token_count` (never an estimate); a reply without it is
    refused, since its cost could not be recorded;
  * `dims` is the `output_dimensionality` (128..3072, model default 3072); a vector of another length is refused.
  The caller records each call with labkit.cost.record_call(kind="embedding").
"""

import hashlib
import math
import threading
import time
from dataclasses import dataclass
from typing import Callable

ROLES = ("query", "document")


@dataclass
class Embedding:
    vector: list[float]
    model: str
    input_tokens: int
    seconds: float


Embed = Callable[..., Embedding]
EMBEDDERS: dict[str, Callable[[str, int], Embed]] = {}


def register_embedder(name: str):
    def wrap(factory):
        if name in EMBEDDERS:
            raise ValueError(f"embedder {name!r} is registered twice")
        EMBEDDERS[name] = factory
        return factory
    return wrap


def get_embedder(provider: str, model: str, dims: int) -> Embed:
    if provider not in EMBEDDERS:
        raise ValueError(f"unknown embedding provider {provider!r}; registered: {sorted(EMBEDDERS)}")
    if not isinstance(dims, int) or isinstance(dims, bool) or dims < 1:
        raise ValueError(f"embedding.dims must be a positive whole number, got {dims!r}")
    return EMBEDDERS[provider](model, dims)


def unit(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("an embedding vector has zero or non-finite length")
    return [x / norm for x in vector]


def _check_role(role: str) -> None:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}, got {role!r}")


@register_embedder("fake")
def make_fake(model: str = "fake-embedding", dims: int = 64) -> Embed:
    def embed(text: str, role: str, title: str | None = None) -> Embedding:
        _check_role(role)
        vector = [0.0] * dims
        chars = "".join(text.split())
        for a, b in zip(chars, chars[1:] or chars):
            bucket = int.from_bytes(hashlib.sha1((a + b).encode("utf-8")).digest()[:4], "big") % dims
            vector[bucket] += 1.0
        if not any(vector):
            vector[0] = 1.0
        return Embedding(vector=unit(vector), model=model, input_tokens=len(text), seconds=0.0)
    return embed


GEMINI_EMBEDDING_2 = "gemini-embedding-2"


def gemini_text(text: str, role: str, title: str | None = None) -> str:
    """The text sent to gemini-embedding-2 for a query or a document (the documented prefixes)."""
    _check_role(role)
    if role == "query":
        return f"task: search result | query: {text}"
    return f"title: {title or 'none'} | text: {text}"


@register_embedder("gemini")
def make_gemini(model: str, dims: int) -> Embed:
    if model != GEMINI_EMBEDDING_2:
        raise ValueError(f"embedding model {model!r} is not supported: only {GEMINI_EMBEDDING_2!r} (its query and "
                         "document prefixes are written here; another model may need task_type instead)")
    if not 128 <= dims <= 3072:
        raise ValueError(f"{model} supports 128..3072 dimensions, got {dims}")
    from google.genai import types

    from .providers import _gemini_client

    client = None
    lock = threading.Lock()

    def embed(text: str, role: str, title: str | None = None) -> Embedding:
        nonlocal client
        with lock:  # one client, made once (see providers.make_gemini)
            if client is None:
                client = _gemini_client()
        start = time.perf_counter()
        r = client.models.embed_content(model=model, contents=gemini_text(text, role, title),
                                        config=types.EmbedContentConfig(output_dimensionality=dims))
        seconds = time.perf_counter() - start
        if not r.embeddings or len(r.embeddings) != 1:
            raise ValueError(f"{model} returned {len(r.embeddings or [])} vectors for one text")
        values = list(r.embeddings[0].values or [])
        if len(values) != dims:
            raise ValueError(f"{model} returned a vector of {len(values)} dimensions, asked for {dims}")
        tokens = getattr(r.usage_metadata, "prompt_token_count", None) if r.usage_metadata else None
        if not isinstance(tokens, int):
            raise ValueError(f"{model} reported no prompt_token_count, so the call's cost cannot be recorded")
        return Embedding(vector=unit(values), model=model, input_tokens=tokens, seconds=seconds)
    return embed
