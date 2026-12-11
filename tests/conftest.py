"""Test fixtures that do not depend on the project's own corpus, golden set or configs.

The project's corpus/, golden/ and configs/ will be replaced by real ones; the tests use the synthetic corpus in
tests/ (synthetic.py, data/pages.jsonl, data/golden.jsonl) and write their own labkit.yaml and config.
"""

import json
import shutil
from pathlib import Path

import pytest

import synthetic

DATA = Path(__file__).parent / "data"

LABKIT_YAML = """golden:
  files: [golden.jsonl]
  pages: corpus/pages.jsonl
max_score: 2
answerable_default: answer_with_citation
behaviors:
  answer_with_citation: {group: answer, statuses: [answered]}
  abstain: {group: abstain, statuses: [abstained]}
pythonpath: [src]
modules: [labkit_ko.system, labkit_ko.judge]
measures: [retrieval, citation, status]
index_keys: [corpus, chunking, retrieval.tokenizer, embedding]
index_dir: out/index/{index_key}/{scope}
main_branch: main
"""

BASELINE = """name: 000_baseline
card: null
description: test config
system: kiwi-bm25
corpus:
  pages: corpus/pages.jsonl
chunking:
  max_chars: 80
retrieval:
  tokenizer: ko_kiwi
  k: 3
  pool: 10
"""


@pytest.fixture(scope="session")
def synthetic_raw(tmp_path_factory) -> Path:
    """The three synthetic PDFs, written once per test session."""
    out = tmp_path_factory.mktemp("raw")
    synthetic.write_pdfs(out)
    return out


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    """A labkit project in a temporary folder with the synthetic pages and golden set."""
    (tmp_path / "labkit.yaml").write_text(LABKIT_YAML, encoding="utf-8")
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs" / "baseline.yaml").write_text(BASELINE, encoding="utf-8")
    (tmp_path / "corpus").mkdir()
    shutil.copy(DATA / "pages.jsonl", tmp_path / "corpus" / "pages.jsonl")
    (tmp_path / "golden").mkdir()
    shutil.copy(DATA / "golden.jsonl", tmp_path / "golden" / "golden.jsonl")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LABKIT_ROOT", raising=False)
    return tmp_path


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
