"""BM25 tokenizers, by name (config key `retrieval.tokenizer`).

`ko_kiwi` is adapted from AutoRAG (legacy) autorag/nodes/lexicalretrieval/bm25.py `tokenize_ko_kiwi`,
Copyright (c) Marker Inc. / NomaDamas, Apache License 2.0 (see third_party/autorag/LICENSE).
Modified: one Kiwi instance is reused (built once, under a lock) instead of a new one on every call, and the
tokens are returned in order with repeats (as the original does; AutoRAG's `porter_stemmer` returns a set, which loses term frequency).

`space` is new: AutoRAG's `space` tokenizer removes punctuation without a space, so `이내(약관 제5조)` became
`이내약관 제5조`, merging two words. Here punctuation becomes a space.

Both tokenizers turn their input into NFC first: a question typed on macOS or a page from another extractor can
hold decomposed Hangul, which kiwi splits into jamo, so the same words would not match.
"""

import re
import threading
import unicodedata

_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


_lock = threading.Lock()
_instance = None


def _kiwi():
    """One Kiwi for the process, built once even when a batch's first questions arrive on several threads at once.
    With an unlocked functools.lru_cache the first four questions of a batch (concurrency 4) took 8-16 s each and
    the rest 0 s; a cache that does not lock lets each of those threads start its own build."""
    global _instance
    with _lock:
        if _instance is None:
            from kiwipiepy import Kiwi

            _instance = Kiwi()
        return _instance


def tokenize_ko_kiwi(texts: list[str]) -> list[list[str]]:
    texts = [unicodedata.normalize("NFC", t).strip().lower() for t in texts]
    return [[token.form for token in tokens] for tokens in _kiwi().tokenize(texts)]


def tokenize_space(texts: list[str]) -> list[list[str]]:
    return [_PUNCT.sub(" ", unicodedata.normalize("NFC", t).lower()).split() for t in texts]


TOKENIZERS = {"ko_kiwi": tokenize_ko_kiwi, "space": tokenize_space}


def get_tokenizer(name: str):
    if name not in TOKENIZERS:
        raise ValueError(f"unknown retrieval.tokenizer {name!r}; choose from {sorted(TOKENIZERS)}")
    return TOKENIZERS[name]
