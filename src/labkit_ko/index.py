"""Build and load the BM25 index, in the folder labkit names by the config's index key, and refuse a stale one.

    python -m labkit_ko.index --config configs/baseline.yaml

The folder is `index_dir` of labkit.yaml with {index_key} filled in (scope `default`: this system indexes the whole
corpus as one scope and refuses any other). A config that changes the corpus path, the chunking or the tokenizer
(the `index_keys` of labkit.yaml) gets a new folder. AutoRAG keeps one `resources/bm25_<tokenizer>.pkl` per project,
shared by every trial and updated in place, which kept stale chunks from an earlier corpus; here a folder is written
once and never updated (a second build of the same key refuses).

The index key hashes config values only, so editing the pages file in place, a new chunker, or another kiwi version
keeps the key while the index no longer matches. build.json records what the index was made from, and `verify`
compares it with now: the system's `ready()` reports any difference, so labkit stops before the first question.
(labkit's frozen-file check also refuses an edited pages file, but only once an evaluated experiment used it.)

Pages can be left out of the index by rule (`corpus.exclude`, labkit_ko.pagefilter): build.json then lists them
(`excluded_pages`) and records the rules, which are part of the index key through `corpus`.

Stored as JSON, not pickle: chunks.jsonl (the units labkit receives) and tokens.json (one token list per chunk).
build.json is written last and also holds the build's model calls for labkit's `cost.index_build_usd` (BM25 makes
none, so `calls` is empty).

Dense vectors (config section `embedding: {provider, model, dims}`, for `retrieval.method: hybrid`): one unit-length
vector per chunk in vectors.npy (float32, row i = chunk i, loaded with allow_pickle=False), embedded as a document
whose title is its file name without the extension (labkit_ko.embeddings). Each embedding call is recorded in
build.json's `calls` (kind `embedding`), so the build's cost reaches `cost.index_build_usd`. `embedding` must be one
of labkit.yaml's `index_keys`, so another model or size gets its own folder; a config without the section keeps its
old key and folder. A transient error (429, 5xx, connection, timeout; labkit_ko.providers.is_transient) is retried
by the adapter for about 15 s, and around that by the build up to EMBED_ATTEMPTS times, so a rate limit that lasts
about a minute does not stop a build of a thousand calls. Any other error (a bad request, a refused key, a reply that
fails its checks after it was billed) is not retried; a call that still fails stops the build before anything is
written.
"""

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from pathlib import Path

import numpy as np
from labkit.cost import record_call

from labkit.config import load_config
from labkit.index import index_key
from labkit.paths import project_root
from labkit.project import load_project

from . import pagefilter
from .chunking import CHUNKER_VERSION, chunk_stats
from .embeddings import get_embedder
from .providers import is_transient
from .tokenizers import get_tokenizer

SCOPE = "default"
EMBED_THREADS = 8
EMBED_ATTEMPTS = 5  # rounds of the adapter's own retry, for a rate limit that outlasts it
_sleep = time.sleep  # replaced in tests
DOCUMENT_TITLE = "file name without extension"
TOKENIZER_PACKAGES = {"ko_kiwi": ("kiwipiepy", "kiwipiepy-model"), "ko_kiwi_content": ("kiwipiepy", "kiwipiepy-model"),
                      "space": ()}


def check_scope(scope: str) -> None:
    if scope != SCOPE:
        raise ValueError(f"scope {scope!r}: this system indexes the whole corpus as the one scope {SCOPE!r}; per-scope "
                         "corpora are not built yet")


def tokenizer_packages(name: str) -> dict[str, str | None]:
    """Versions of the packages that decide the tokens (a new kiwi model can split words differently)."""
    out = {}
    for package in TOKENIZER_PACKAGES.get(name, ()):
        try:
            out[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            out[package] = None
    return out


def index_folder(cfg: dict, scope: str = SCOPE, root: Path | None = None) -> Path:
    check_scope(scope)
    root = root or project_root()
    project = load_project(root)
    pattern = project.get("index_dir")
    if not pattern:
        raise ValueError("labkit.yaml has no index_dir; labkit_ko stores its index there")
    return root / pattern.format(index_key=index_key(cfg, project), scope=scope)


def read_pages(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def expected_record(cfg: dict, root: Path | None = None) -> dict:
    """What build.json must say for this config and these inputs, now."""
    root = root or project_root()
    pages_path = root / cfg["corpus"]["pages"]
    return {"index_key": index_key(cfg, load_project(root)), "pages_file": cfg["corpus"]["pages"],
            "pages_sha256": hashlib.sha256(pages_path.read_bytes()).hexdigest(),
            "max_chars": cfg["chunking"]["max_chars"], "chunker_version": CHUNKER_VERSION,
            "tokenizer": cfg["retrieval"]["tokenizer"],
            "tokenizer_packages": tokenizer_packages(cfg["retrieval"]["tokenizer"]),
            **_exclude_record(cfg), **_embedding_record(cfg)}


def embedding_settings(cfg: dict) -> dict | None:
    emb = cfg.get("embedding")
    if not emb:
        return None
    missing = [k for k in ("provider", "model", "dims") if k not in emb]
    if missing:
        raise ValueError(f"embedding section needs {missing}")
    return {"provider": emb["provider"], "model": emb["model"], "dims": emb["dims"]}


def _embedding_record(cfg: dict) -> dict:
    """Only when the config embeds, so an index built without vectors keeps matching its record."""
    emb = embedding_settings(cfg)
    return {"embedding": {**emb, "document_title": DOCUMENT_TITLE}} if emb else {}


def document_title(chunk: dict) -> str:
    return Path(chunk["source"]).stem


def embed_chunks(cfg: dict, chunks: list[dict]) -> tuple[np.ndarray, list[dict]]:
    """One unit vector per chunk, in chunk order, and the recorded calls (labkit.cost.record_call)."""
    emb = embedding_settings(cfg)
    embed = get_embedder(emb["provider"], emb["model"], emb["dims"])

    def one(chunk: dict):
        for attempt in range(EMBED_ATTEMPTS):
            try:
                return embed(chunk["content"], "document", document_title(chunk))
            except Exception as e:
                if attempt == EMBED_ATTEMPTS - 1 or not is_transient(e):
                    raise
                _sleep(2 ** attempt)

    with ThreadPoolExecutor(EMBED_THREADS) as pool:
        replies = list(pool.map(one, chunks))
    steps: dict = {"calls": []}
    for reply in replies:
        record_call(steps, node="index.embed", model=reply.model, kind="embedding", input_tokens=reply.input_tokens,
                    seconds=reply.seconds)
    return np.asarray([r.vector for r in replies], dtype=np.float32), steps["calls"]


def _exclude_rules(cfg: dict) -> list[str]:
    return pagefilter.check_rules((cfg.get("corpus") or {}).get("exclude") or [])


def _exclude_record(cfg: dict) -> dict:
    """Only when pages are excluded, so an index built without the option keeps matching its record."""
    rules = _exclude_rules(cfg)
    return {"exclude_pages": rules} if rules else {}


def verify(folder: Path, cfg: dict, root: Path | None = None) -> list[str]:
    """Why the index in `folder` does not match this config and its inputs (empty: it matches)."""
    build_file = folder / "build.json"
    if not build_file.exists():
        return [f"no index at {folder}: run python -m labkit_ko.index --config <this config>"]
    record = json.loads(build_file.read_text(encoding="utf-8"))
    if "chunker_version" not in record:
        return [f"{folder} has no build record (built before the index recorded its inputs): delete it and build again"]
    expected = expected_record(cfg, root)
    problems = []
    diffs = [f"{field} was {record.get(field)!r}, now {now!r}" for field, now in expected.items()
             if field != "pages_sha256" and record.get(field) != now]
    if diffs:
        problems.append(f"the index was built differently ({'; '.join(diffs)}): delete {folder} and build again")
    if "embedding" in expected and not (folder / "vectors.npy").exists():
        problems.append(f"{folder} has no vectors.npy: delete it and build again")
    if record.get("pages_sha256") != expected["pages_sha256"]:
        problems.append(f"{cfg['corpus']['pages']} changed since this index was built: write the new extraction under "
                        "a new file name and point corpus.pages at it (a file an evaluated run used is frozen), or "
                        f"delete {folder} if no evaluated run used this index")
    return problems


def build(cfg: dict, scope: str = SCOPE, root: Path | None = None) -> Path:
    check_scope(scope)
    root = root or project_root()
    folder = index_folder(cfg, scope, root)
    if (folder / "build.json").exists():
        raise FileExistsError(f"{folder} is already built; an index folder is written once")
    record = expected_record(cfg, root)
    pages = read_pages(root / cfg["corpus"]["pages"])
    rules = _exclude_rules(cfg)
    excluded = []
    if rules:
        kept = []
        for page in pages:
            why = pagefilter.reasons(page["text"], rules)
            (excluded.append({"file": page["file"], "page": page["page"], "rules": why}) if why else kept.append(page))
        pages = kept
    chunks, stats = chunk_stats(pages, cfg["chunking"]["max_chars"])
    if rules:
        stats = {**stats, "excluded_pages": excluded, "n_excluded_pages": len(excluded)}
    tokens = get_tokenizer(cfg["retrieval"]["tokenizer"])([c["content"] for c in chunks])
    vectors, calls = embed_chunks(cfg, chunks) if embedding_settings(cfg) else (None, [])
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "chunks.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for chunk in chunks:
            f.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    (folder / "tokens.json").write_text(json.dumps(tokens, ensure_ascii=False), encoding="utf-8")
    if vectors is not None:
        np.save(folder / "vectors.npy", vectors, allow_pickle=False)
    (folder / "build.json").write_text(json.dumps({"calls": calls, **record, **stats}, ensure_ascii=False, indent=1),
                                       encoding="utf-8")  # last: its presence means the folder is complete
    return folder


def load(folder: Path) -> tuple[list[dict], list[list[str]], dict]:
    chunks = read_pages(folder / "chunks.jsonl")
    tokens = json.loads((folder / "tokens.json").read_text(encoding="utf-8"))
    record = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    if len(chunks) != len(tokens):
        raise ValueError(f"{folder}: {len(chunks)} chunks but {len(tokens)} token lists")
    return chunks, tokens, record


def load_vectors(folder: Path, n_chunks: int) -> np.ndarray:
    vectors = np.load(folder / "vectors.npy", allow_pickle=False)
    if vectors.ndim != 2 or vectors.shape[0] != n_chunks:
        raise ValueError(f"{folder}: vectors.npy has shape {vectors.shape}, expected {n_chunks} rows")
    return vectors


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m labkit_ko.index")
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    folder = build(cfg)
    record = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    print(f"built {folder}: {record['chunks']} chunks, {record['oversize_sentences']} sentences longer than "
          f"max_chars were cut at line breaks or spaces")
    if record["calls"]:
        print(f"embedded {len(record['calls'])} chunks with {record['embedding']['model']} "
              f"({sum(c['input_tokens'] for c in record['calls'])} input tokens)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
