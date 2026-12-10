# Spike: AutoRAG parts + labkit (2026-11-28)

> **Renamed 2026-12-10:** the Python package `spike` is now `labkit_ko` (`src/labkit_ko/`), and the repository is
> `rag-labkit-ko`. Module names and paths in this file were updated to the new names; "the spike" still names
> this exploratory phase.

Goal: check that the parts of AutoRAG (legacy, commit `4b71027`) worth keeping fit labkit's contracts, without a
model API. Nothing here calls a model. What was taken from AutoRAG and how it was changed: `third_party/autorag/README.md`.

## Environment

- venv `C:\work\autorag-study\spike-venv` (Python 3.13.13): rag-labkit 0.1.9 (from the local repository), kiwipiepy
  0.25.1, pymupdf 2.2, rank-bm25 0.2.2, pytest. 23 packages; AutoRAG itself is not installed here (291 packages).
- Tests: `python -m pytest -q`: 164 passed (2026-12-01, fourth round; 144 after the third, 107 after the second,
  23 after the first).
  They use the synthetic corpus in `tests/` only (`tests/synthetic.py`, `tests/data/`), not the project's files.

## Steps and results

1. Corpus: `python tests/synthetic.py corpus/raw` (was `scripts/make_pdfs.py`), then `python -m labkit_ko.pdfparse corpus/raw corpus/pages.jsonl` (with `src` on
   the path): 8 pages from 3 synthetic Korean PDFs, 1 empty page kept, so 취업규칙.pdf pages 3 and 4 keep their numbers.
2. Question generation (`src/labkit_ko/qagen.py`): AutoRAG's prompts, verbatim, with new calls. Tested with a fake
   model only: every call sends exactly 2 messages and only its own chunk (AutoRAG's sent 2, 3, 4, ...); every call
   is recorded with `record_call`; drafts have no `split`, so labkit refuses them until a person finishes them.
   No draft was generated (that needs an API key).
3. Golden set: 15 answerable + 5 unanswerable (4 near misses), all `dev`, written by the agent (`golden/review_log.md`).
4. `labkit golden-check`: 20 items, 0 problems. A target moved to the wrong page is named (test).
5. Index and runs: `python -m labkit_ko.index --config configs/baseline.yaml` (18 chunks in `out/index/1aa2fe812f/default`),
   smoke run + `labkit show`, then `labkit run --retrieval-only` four times (`ro_a`..`ro_d`) and `labkit evaluate`:
   - page_hit@1 0.867, page_hit@3 1.0, mrr 0.933, evid@3 1.0 on the 15 answerable items; the same in all four runs,
     and the context and pool of every question identical.
   - Misses at rank 1: Q05 (일주일, 미리) and Q11 (비번), both user wordings that the documents do not use.
   - `ro_a`/`ro_b` p90 latency 12-16 s: the first 4 questions (concurrency 4) each built a Kiwi model through an
     unlocked `lru_cache` (reproduced: 4 instances). Fixed with a lock and a warm-up in `ready()`; `ro_c`/`ro_d` p90 0.002 s.

## Found on the way

- kiwi splits one word differently by context: `비밀번호는 비밀번호를 바꾼다` -> `비밀`, `번호`, ... but
  `업무 시스템의 비밀번호는` -> `비밀번호`. Endings come out as conjoining jamo (`ᆫ다`, U+11AB). Both affect BM25
  matching; a tokenizer setting (POS filter, user dictionary) is a card, not a default.
- The set is too easy to show an improvement (page_hit@3 = 1.0 on 18 chunks); it tests the plumbing only.
- `python -I` ignores PYTHONIOENCODING, so Korean printed to this console looks garbled; the files are UTF-8.

## Second round (2026-11-28): the rest of the take list, still without a model API

What was taken and how it was changed is in `third_party/autorag/README.md`.

- **Prompts:** `tools/dump_prompts.py` (in `C:\work\autorag-study`, run with AutoRAG's venv) now dumps en and ko of
  the factoid, concept and two-hop question prompts, the basic and concise answer prompts, both filter prompts and
  the don't-know phrases into `src/labkit_ko/autorag_prompts.json` (18 texts, 6,315 characters); `--verify` against the
  live objects: `verbatim: True`. The Korean factoid and basic texts are identical to the first round's dump, which
  the new file replaces.
- **qagen:** question kind (`factoid_single_hop`, `concept_completion`), answer style (`basic`, `concise`) and
  language (`en`, `ko`) are parameters. Each kind sends its own prompt: AutoRAG's OpenAI `concept_completion_query_gen`
  passes the factoid prompt (openai_gen_query.py:56-57), so its concept prompt was never sent on that path.
  Two-hop is dumped but not called (two chunks and a few-shot exchange).
- **qafilter (new):** both filters run on every draft; nothing is dropped. Drafts are sorted into `keep`,
  `dontknow`, `passage_dependent` and `unclear`, with the verdicts and raw replies kept. A reply must be exactly
  true or false; AutoRAG's llama_index path counted `"true" in reply`, so `not true` was True. Fake-model tests:
  two messages per call, the unanswerable kept apart, every call recorded.
- **fusion (new):** RRF and CC with the four normalizers, without pandas. Test order as asked: the port was first
  written with AutoRAG's behavior; then 16 tests reproducing the zero denominators and 11 input checks failed
  (27 failed, 29 passed) while every comparison with AutoRAG's recorded outputs passed; then the guards went in
  (57 passed). AutoRAG's own outputs (`tests/data/autorag_fusion_reference.json`) show the problem: under mm, z and
  dbsf, a lexical list whose scores are all equal, all zero, or a single result gives the same fusion, so the
  lexical retriever adds nothing. Now: equal scores -> mm 1, z 0, dbsf 0.5; tmm at its theoretical minimum -> 0.
  Ties keep first-appearance order; ranks are by score with equal scores sharing the best rank (kept from AutoRAG).
  Not wired into `kiwi-bm25`: the semantic list needs an embedding model.
- **Limits kept on purpose:** mm cannot tell all-zero BM25 scores from all-good ones (tmm can; a test pins both); with
  z a one-valued list still adds 0, as an id a list did not return counts 0 (AutoRAG's `fillna(0)`, kept).

## Third round (2026-11-29): the review's findings, one by one

An independent review (subagent) listed what stands between the spike and a real project. Each item was looked at;
fixed items got a test that fails on the old code first.

| Finding | Decision | What changed |
|---|---|---|
| B1 stale index | fixed | build.json records index key, pages file and its SHA-256, max_chars, chunker version, tokenizer and kiwi package versions; `labkit_ko.index.verify` compares them with now, so `ready()` fails and `labkit run` stops before the first question. Checked: with `verify` disabled the same run finished 20 questions on the stale index. `steps["index_key"]` now comes from build.json (S8) |
| B2, N6 chunking | fixed | no chunk is longer than `max_chars`: an oversize "sentence" (table, list, no sentence end) is cut at line breaks, then spaces, then inside a word; a sentence that fits is never cut; `다.둘째` ends a sentence, `1.5` does not. `CHUNKER_VERSION` 2; build.json counts the cut sentences (0 on the synthetic corpus, so its chunks did not change) |
| B3 NFD text | fixed | page text is NFC in pdfparse, and both tokenizers normalize their input (a question typed in NFD) |
| B4 versions | fixed | requirements.txt pins kiwipiepy, kiwipiepy-model, pymupdf, rank-bm25; labkit now records all five packages per run |
| B5, S7 drafting | fixed except the real provider | `python -m labkit_ko.drafting`: drafts from whole pages (not baseline chunks), both filters, buckets, calls.jsonl, summary with labkit.cost.totals; an unpriced model is refused before any call; output never overwritten; labkit.env.setup() first. Provider `fake` only: the real one waits for the choice of API (labkit_ko/providers.py says what it must return) |
| S1 test fixtures | fixed | tests build their own project from tests/data and tests/synthetic.py (checked: 108 passed in a folder holding only src/ and tests/) |
| S2 frozen spike results | not now | deleting results/ro_*, out/, the synthetic corpus and golden set belongs with the first commit when the real corpus arrives; deleting now only removes this file's evidence. With B1 fixed, deleting them no longer exposes a stale index |
| S3 zero-score hits | fixed | chunks with BM25 score 0 are not returned (context and pool), and each unit has its `score`. Unanswerable U01-U05 still score 3.5-10.9 at the top (particles and endings are tokens), so a score threshold does not separate them: a POS-filter card |
| S4 scopes | fixed | any scope but `default` is refused when building and searching |
| S5 PDF extraction | partly | PDFs in subfolders are read, a repeated file name is refused, and the parser prints per file its pages, characters, empty pages and skipped non-PDF files. Reading order of two-column pages and tables can only be judged on the real PDFs (workflow step 1) |
| S6 step-1 artifacts | not now | Project facts, judge, models, budget and the human-written golden set are the owner's step-1 decisions |
| N1 lock test | fixed | the test starts a new process with kiwi imported inside 4 threads: 1 instance now, 4 with the old lru_cache (checked) |
| N2 JSON verdicts | fixed | `parse_verdict` also reads a JSON object with one boolean field |
| N3 fusion unused | no change | it is documented as not wired into the baseline |
| N4 thinking tokens | fixed | `Reply.thinking_tokens` is recorded; a reply whose output_tokens leave out its thinking is refused |
| N5 wrong statements | fixed | below, and the system docstring |

Correction to the first round: the summaries record `"git": {"commit": null, "dirty": true}`, not `dirty: null`
(the first check read the wrong keys).

Run after the fixes: index rebuilt (old build.json refused with one sentence), smoke run, then `ro_e`: page_hit@1
0.867, page_hit@3 1.0, mrr 0.933, evid@3 1.0, as `ro_c`; `pool_units` 9.47 instead of 10 (zero-score chunks gone);
packages recorded: rag-labkit, kiwipiepy, kiwipiepy-model, pymupdf, rank-bm25.

## Fourth round (2026-12-01): Gemini for golden-set drafting

- **Model:** `gemini-3.5-flash-lite`, the cheapest stable text model whose price the official page states
  (https://aistudio.google.com/docs/pricing, read 2026-12-01: $0.30 input, $2.50 output incl. thinking, per 1M
  tokens, no change announced; `gemini-3.8-flash` doubles on 2027-01-01; `gemini-2.5-flash` is routed to 3.5
  Flash-Lite from 2026-12-01). In configs/pricing.yaml with the date and source. On the free tier the page says
  "Content used to improve our products"; the key in use is a paid-tier key (owner, 2026-12-02), where the page
  says content is not used.
- **Usage, measured:** `candidates_token_count` leaves out thinking (prompt 41, candidates 3, thoughts 418, total
  462), so the adapter reports output = candidates + thoughts, as labkit bills it. Ignoring this would have counted
  under 1% of that call's output cost.
- **Adapter (`labkit_ko/providers.py` `gemini`, google-genai 3.6.1 pinned):** system prompt to `system_instruction`,
  thinking pinned to `minimal` and recorded in the summary, one-field JSON as AutoRAG's structured output (question
  `query`, answer `answer`, filters `verdict`). Refused but recorded (billed): another `model_version` than asked, no
  text, a reply without the field. A draft run that stops keeps calls.jsonl and a `failed` summary.
- **Key:** GEMINI_API_KEY is read through labkit.env (the project's .env, else the environment). It was found in
  the environment; this project has no .env of its own (C:\work\rag-labkit\.env holds one and is git-ignored).
- **Runs (out/drafts/, 2026-12-01):** `gemini_smoke` (1 draft, 4 calls, $0.00044), `gemini_001` (7 drafts, one per
  non-empty page, 28 calls, $0.0037), `gemini_002` after the JSON change (28 calls, $0.0029). Total spend with the
  three usage probes: under $0.01.
  - Plain text (`gemini_001`): 2 of 7 "questions" were bulleted lists of 3-4 questions, and answers began with
    "제공된 Text에 따르면" and used markdown bold. With one-field JSON (`gemini_002`): 7 single questions, short plain
    answers (e.g. "90일", "12만 원").
  - **The passage-dependency filter said `true` for all 14 drafts of both runs**, including standalone questions
    such as "회사의 정규 근무시간은 어떻게 됩니까?". AutoRAG drops those rows, so with AutoRAG every draft would have
    been lost; here they are only sorted. On a company-policy corpus every question is about "this company's"
    documents, which the filter reads as passage dependence. Decision pending: keep it as a note, or turn it off.
  - No draft was judged don't-know: every page answers its own question, as expected when drafting from that page.
- **corpus/raw:** the three synthetic PDFs were rewritten with a subset font (22 MB -> 236 KB); the extracted text is
  byte-identical to corpus/pages.jsonl. (Deleted on 2026-12-02 with the rest of the spike data.)

## Wrap-up (2026-12-02): the spike ends; the repository keeps the template only

- **Deleted (S2):** the synthetic PDFs and pages.jsonl, the spike's golden set, results/ro_a..ro_e, out/ (index, run
  log, drafts). The tests keep their own copies (tests/synthetic.py, tests/data/). The spike's 63 billed Gemini
  calls ($0.0082) are in the fourth round above.
- **Template only (owner):** this repository holds code, configs and docs. A task's documents and everything made
  from them stay local and git-ignored (.gitignore): `corpus/raw/`, `corpus/pages.jsonl`, golden sets, results,
  step approvals (report/state.yaml), experiment cards, and the task's own records in `task/` (filled-in PROCESS,
  RESUME, review log). report/PROCESS.md, docs/RESUME.md and golden/review_log.md stay blank labkit templates.
- **Lessons from a first look at real documents** (long legal clauses and guides; details in the task's local
  records): `chunking.max_chars` 80 cuts most clauses, so it is a placeholder, not a default; kiwi tokens keep
  particles and endings (어떻게, 되, 나요), so a question's form can match FAQ or contents pages instead of the
  document about its content. Both are decisions before a baseline, noted in configs/baseline.yaml.
- **A structural point:** labkit expects a project repository that commits golden sets, results and step approvals.
  Here those are git-ignored, so a task run inside this folder keeps its labkit records local. For a task whose
  records must be shared, start a separate project (`labkit init`) that installs this template's code.

## Relation to AutoRAG (2026-12-10)

This repository takes parts of legacy AutoRAG and fixes several of them before use (what and why:
third_party/autorag/README.md); it does not follow AutoRAG's method. Sources: AutoRAG's own README and docs at
commit `4b71027` (`README.md`, `legacy/README.md`, `legacy/docs/source/optimization/`,
`legacy/docs/source/tutorial.md`, `docs/contributing/`).

### Same goal, different procedure

Legacy AutoRAG and this project share a goal: find the RAG setup that works best on one's own documents and
questions. The procedure differs:

| | Legacy AutoRAG (AutoML) | This project (labkit workflow) |
|---|---|---|
| How a setup is chosen | Every combination of modules and parameters in each node is run, and the best per node is kept by the configured metrics ("makes all possible combinations … selects the best result among them") | One change per experiment card, written with its hypothesis and gates before results, compared with the adopted chain's last experiment (steps 5-6) |
| Test data | A train/test split is recommended in the docs ("Don't forget to split train and test dataset … it will occur overfitting issue"); the tool does not enforce it | The test split is fixed in step 1 and locked: labkit refuses it without `--final`, and it is run once, in step 8 |
| Noise | Not measured | Rerun and regrade noise measured first (step 3); a difference smaller than the noise is not a result |
| Scoring | Per-node metrics (retrieval F1, recall, nDCG, MRR; generation metrics) | A fixed LLM judge that differs from every answer model, checked against a person's grades; an LLM-free proxy chosen by its correlation with the judge (step 4) |
| Question set | Generated QA rows, with filters that drop rows | Model drafts only as a starting point; every item rewritten, its evidence checked on the page, reviewed by a person |
| Cost | A strategy can drop modules slower than a `speed_threshold` (`legacy/docs/source/optimization/strategies.md`); token cost is not a selection criterion in the docs read | A cost cap per question (USD and p90 latency) and a ledger of every LLM call |

Searching every combination on the data used to pick the winner tends to fit that data; this is why the workflow
tests one hypothesis at a time and keeps the test split out of every decision.

### AutoRAG 2.0 is a different product

At the commit above, the repository root holds AutoRAG 2.0, a TypeScript personal-librarian agent for office files
and messengers (desktop app "Dazzi") for non-developers. Its stated values include "no pipeline tuning, no RAG degree
required": it ships one fixed setup (hybrid search with a reranker, a local Qwen3-Embedding-0.6B embedder) and offers
no evaluation method. Legacy AutoRAG is kept in maintenance mode ("The legacy AutoRAG is NOT abandoned"). AutoRAG's
docs give product reasons for the change (in-place search of the user's own stores as the durable differentiator);
they do not say that pipeline optimization failed.

Ideas from 2.0 that could be tested here as experiment cards, not adopted as defaults: its fixed hybrid + reranker
setup, the local embedder, query decomposition, a fast answer followed by a verification pass, and its document
parser (kordoc, a Node package). None has been tried in this project.

## Not done (needs a decision)

- ~~The passage-dependency filter (keep as a note, or turn off by default for this corpus).~~ Decided 2026-12-02
  (owner): off by default, `--passage-filter` turns it on. On the 23 provided documents it flagged 22 of 30 drafts,
  17 of them questions a reviewer keeps, and every standard-terms draft (labkit_ko.qafilter docstring).
- The answer step and the judge (models to be chosen in WORKFLOW.md "Project facts"; the judge must differ from
  every answer model).
- Chunk size and kiwi token filtering before the baseline (see the wrap-up).
- Two-hop questions, wiring fusion into a system (needs embeddings), rerankers and HyDE (later, as decided).
- Nothing is committed (a decision for the owner); commit before any run whose numbers are kept.
