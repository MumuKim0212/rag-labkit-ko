# rag-labkit-ko

English | [한국어](docs/README.ko.md)

A reference RAG system for Korean PDF documents, built to the contract of
[rag-labkit](https://github.com/MumuKim0212/rag-labkit), and a project template to run it through labkit's
eight-step experiment workflow: a baseline, measured noise, one change per experiment card, and a test split opened
once at the end.

**Case study:** on 23 Korean financial PDFs the share of fully correct test answers rose from 0.620 to 0.797. How,
what failed and what the numbers do not show: [docs/case-study.md](docs/case-study.md) (Korean).

labkit keeps experiments honest but does not build a system. This repository builds the system labkit measures.
Every call is costed in labkit's format, and retrieval keeps its candidate pool so the proxy metrics can be computed.
Chunk IDs are the same on every run, and a stale index is refused. It is one pipeline (extraction, chunks, BM25 or
hybrid retrieval, a one-call answer, a judge) whose parts are switched by config to run experiments. It is not a
framework for assembling arbitrary pipelines, and it needs labkit to run.

## What is in it

| Part | Module | What it does |
|---|---|---|
| PDF extraction | `labkit_ko.pdfparse`, `glyphmaps` | Page texts as labkit's JSONL; optional spaces where glyph gaps show a word break, glyph maps for private-use characters, tables as Markdown |
| Index | `labkit_ko.index`, `chunking`, `pagefilter` | Page-bounded chunks with stable IDs; non-content pages (contents, question lists, sources) left out by rule; an index folder per index key, refused when stale |
| Retrieval | `labkit_ko.system`, `tokenizers`, `fusion`, `embeddings` | BM25 with kiwi tokens (or content words only); hybrid BM25 + `gemini-embedding-2` fused by (weighted) RRF |
| Answer | `labkit_ko.system`, `prompts/` | One model call returning `{answerable, answer, sources}`; source numbers mapped to file and page in code; abstention when the context does not answer |
| Judge | `labkit_ko.judge` | Grades 0-2 against the golden item's reference answer and evidence; a different model from every answer model |
| Golden-set drafts | `labkit_ko.drafting`, `qagen`, `qafilter` | Question and answer drafts from chunks with AutoRAG's prompts and filters, sorted for a person's review, never dropped |
| Comparison | `labkit_ko.pairs` | Repeated runs of two configs paired every way; score changes split into judge-only and answer-changed |
| Models | `labkit_ko.providers` | Gemini adapters with retries on transient errors; a fake provider for tests |

The code and prompts taken from AutoRAG (legacy), and the changes made to them, are in `third_party/autorag/README.md`.

## Setup

Python 3.13.

```sh
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # Windows; .venv/bin/pip elsewhere
cp .env.example .env                              # then set GEMINI_API_KEY
.venv/Scripts/python -m pytest -q                 # no API calls: synthetic corpus, fake models
```

## Running a task

The workflow is in `docs/WORKFLOW.md` (one file per step in `docs/steps/`); `CLAUDE.md` is the entry point for a
coding agent. In short:

```sh
python -m labkit_ko.pdfparse corpus/raw corpus/pages.jsonl          # with src on PYTHONPATH
python -m labkit_ko.index --config configs/baseline.yaml            # build the index the config names
labkit run --config configs/baseline.yaml --split dev --limit 1     # smoke test, then read it with labkit show
labkit run --config configs/baseline.yaml --split dev
labkit grade --experiment dev_000_baseline
labkit evaluate --experiment dev_000_baseline --with-runs
labkit compare dev_000_baseline dev_001_change
python -m labkit_ko.pairs --a dev_000_baseline dev_000_baseline_r2 --b dev_001_change dev_001_change_r2
```

`labkit status` shows the current step and `labkit check` its exit criteria. Rules that cannot be undone (the test
split opened once, golden questions never indexed, frozen inputs) are listed in `CLAUDE.md`.

| Path | Contents |
|---|---|
| `src/labkit_ko/` | The system, judge, index and tools above |
| `configs/` | `baseline.yaml` (placeholder values, chosen per task), `pricing.yaml` |
| `prompts/` | Answer and judge prompts, one file per version |
| `docs/` | Workflow, branch rules, one file per step; the Korean README; the case study of the trial run |
| `report/`, `experiments/`, `golden/`, `results/` | Blank templates and READMEs; a task fills them locally |
| `tests/` | Synthetic Korean PDFs and fake models; no network |

## Trial run (December 2026)

The template was tried end to end on 23 Korean financial-policy PDFs. The documents, golden set, results and
records are not published; the numbers below are what that run measured, and
[the case study](docs/case-study.md) summarizes the process.

- Golden set: 197 items, written by an agent from model drafts and reviewed by a person; 118 dev, 79 test (68
  answerable, 11 that the documents do not answer). Answer model `gemini-3.5-flash-lite`, judge `gemini-3.6-flash`.
- Ten experiment cards on dev. Adopted: non-content pages left out of the index, kiwi content-word tokens, three
  answer-prompt revisions (abstain on blank template values and near misses; answer when a stated rule covers the
  case asked), and hybrid BM25 + `gemini-embedding-2` retrieval by RRF. Not adopted: a larger k, a weighted RRF.
  Some adopted changes, hybrid retrieval among them, fell short of their pre-set criteria and were adopted with the
  reason recorded.
- Test split, run once per system after the final setting was fixed:

| | Baseline (BM25, first prompt) | Final setting |
|---|---|---|
| Fully correct answers | 0.620 | 0.797 |
| Mean score (0-1) | 0.658 | 0.835 |
| Unanswerable questions answered (of 11) | 1 | 0 |
| Answerable questions abstained (of 68) | 17 | 8 |
| Answer cost per question | 1.00x | 1.12x |
| p90 latency | 1.11 s | 1.48 s |

Paired over the 79 test questions: 17 better, 2 worse, 60 the same; mean difference +0.177, 95% CI
[+0.089, +0.272]. Fully correct rose by 0.18 on test against 0.22-0.24 on dev; a smaller gain on test is expected
when the setting is chosen on dev. The whole trial made 7,579 model calls for about USD 3.95.

## License

[MIT License](LICENSE). Code and prompts taken from AutoRAG stay under the Apache License 2.0
([third_party/autorag/LICENSE](third_party/autorag/LICENSE)).
