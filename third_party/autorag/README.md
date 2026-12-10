# Code and text taken from AutoRAG

AutoRAG (legacy), https://github.com/Marker-Inc-Korea/AutoRAG, commit `4b71027` (2026-11-27).
Copyright (c) 2025 NomaDamas / Marker Inc. Licensed under the Apache License 2.0 (`LICENSE` in this folder).

Paths in "From" are under `legacy/autorag/`. The prompt dump is made by `C:\work\autorag-study\tools\dump_prompts.py`
in AutoRAG's own venv (`--verify` re-checks it against the live objects: `verbatim: True` on 2026-11-28).

| What | From | Where here | Modified |
|---|---|---|---|
| Question prompts, en and ko: `factoid_single_hop`, `concept_completion`, `two_hop_incremental` (system + one few-shot user/assistant pair) | `data/qa/query/prompt.py`, `QUERY_GEN_PROMPT` | `src/labkit_ko/autorag_prompts.json` `query` | no (dumped verbatim) |
| Answer prompts, en and ko: `basic`, `concise` | `data/qa/generation_gt/prompt.py`, `GEN_GT_SYSTEM_PROMPT` | `src/labkit_ko/autorag_prompts.json` `gen_gt` | no (dumped verbatim) |
| Filter prompts, en and ko: `dontknow_filter`, `passage_dependency` | `data/qa/filter/prompt.py`, `FILTER_PROMPT` | `src/labkit_ko/autorag_prompts.json` `filter` | no (dumped verbatim) |
| Don't-know phrases, en and ko | `data/qa/filter/dontknow.py`, `dont_know_phrases` | `src/labkit_ko/autorag_prompts.json` `dont_know_phrases` | no (dumped verbatim) |
| Question and answer calls | `data/qa/query/openai_gen_query.py`, `llama_gen_query.py`, `generation_gt/openai_gen_gt.py` | `src/labkit_ko/qagen.py` | rewritten: a new message list per call (the original appends to the shared prompt list), the concept prompt used for concept questions (the OpenAI path sent the factoid one), provider-neutral, every call recorded. Two-hop is dumped, not called. The Gemini adapter (`src/labkit_ko/providers.py`) asks for one-field JSON (`query`, `answer`) as AutoRAG's OpenAI path asked for structured output |
| Filter calls | `data/qa/filter/dontknow.py`, `passage_dependency.py` | `src/labkit_ko/qafilter.py` | rewritten: nothing dropped (sorted into keep / dontknow / passage_dependent / unclear), a reply must be exactly true or false (the llama_index path counted `"true" in reply`), every call recorded |
| `tokenize_ko_kiwi` | `nodes/lexicalretrieval/bm25.py` | `src/labkit_ko/tokenizers.py` | yes: one Kiwi instance, built once under a lock; input normalized to NFC |
| `rrf_pure`, `rrf_calculate`, `fuse_per_query`, `normalize_mm`, `normalize_tmm`, `normalize_z`, `normalize_dbsf` | `nodes/hybridretrieval/hybrid_rrf.py`, `hybrid_cc.py` | `src/labkit_ko/fusion.py` | rewritten without pandas/numpy, same results where AutoRAG's are finite; zero denominators give a defined value instead of NaN; ties keep first-appearance order; duplicate ids, non-finite scores and out-of-range settings refused |
| Outputs of AutoRAG's fusion functions (test fixture, not code) | as above, run in AutoRAG's venv by `C:\work\autorag-study\tools\fusion_reference.py` | `tests/data/autorag_fusion_reference.json` | no (recorded outputs) |
| Page-per-record parsing (idea only) | `data/parse/langchain_parse.py` | `src/labkit_ko/pdfparse.py` | rewritten |

## Parts only, fixed before use

Written 2026-12-10. The fixes below come from the spike's tests against AutoRAG's code at the commit above.

This repository takes parts of legacy AutoRAG (the table above): prompts, the kiwi tokenizer, the fusion functions,
and the idea of one record per page. It does not use AutoRAG's optimizer, config format or node pipeline; the method
is labkit's eight-step workflow (`docs/WORKFLOW.md`).

Several parts were not usable as found, and were fixed or changed before use. Each fix has a test that fails on
AutoRAG's behavior (SPIKE.md, second and third rounds):
- Question and answer calls appended every message to a shared prompt list, so the n-th call sent 2, 3, 4, …
  messages; the OpenAI path of `concept_completion` sent the factoid prompt, so the concept prompt was never used.
- The llama_index filter path decided with `"true" in reply.lower()`, so a reply of "not true" counted as true.
- The filters drop rows. The don't-know filter drops exactly the drafts a golden set needs as unanswerable
  candidates; on this project's documents the passage-dependency filter flagged 22 of 30 drafts, 17 of them good
  questions and every standard-terms draft (report/PROCESS.md §1.2 on the task branch), so with AutoRAG's
  behavior the standard terms would have left the golden set. Here nothing is dropped, and the passage filter is off
  by default.
- The fusion normalizers divide by zero (NaN) when a list's scores are all equal, all zero or a single result; in
  AutoRAG's own recorded outputs (`tests/data/autorag_fusion_reference.json`) such a lexical list then adds nothing
  to the fusion. Here those cases have defined values, and bad input is refused.

How this project's method differs from AutoRAG, and what AutoRAG 2.0 is: SPIKE.md, "Relation to AutoRAG".
