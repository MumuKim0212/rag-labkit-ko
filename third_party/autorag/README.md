# Code and text taken from AutoRAG

AutoRAG (legacy), https://github.com/Marker-Inc-Korea/AutoRAG, commit `4b71027` (2026-11-27).
Copyright (c) 2025 NomaDamas / Marker Inc. Licensed under the Apache License 2.0 (`LICENSE` in this folder).

Paths in "From" are under `legacy/autorag/`. The prompt dump is made by `C:\work\autorag-study\tools\dump_prompts.py`
in AutoRAG's own venv (`--verify` re-checks it against the live objects: `verbatim: True` on 2026-11-28).

| What | From | Where here | Modified |
|---|---|---|---|
| Question prompts, en and ko: `factoid_single_hop`, `concept_completion`, `two_hop_incremental` (system + one few-shot user/assistant pair) | `data/qa/query/prompt.py`, `QUERY_GEN_PROMPT` | `src/spike/autorag_prompts.json` `query` | no (dumped verbatim) |
| Answer prompts, en and ko: `basic`, `concise` | `data/qa/generation_gt/prompt.py`, `GEN_GT_SYSTEM_PROMPT` | `src/spike/autorag_prompts.json` `gen_gt` | no (dumped verbatim) |
| Filter prompts, en and ko: `dontknow_filter`, `passage_dependency` | `data/qa/filter/prompt.py`, `FILTER_PROMPT` | `src/spike/autorag_prompts.json` `filter` | no (dumped verbatim) |
| Don't-know phrases, en and ko | `data/qa/filter/dontknow.py`, `dont_know_phrases` | `src/spike/autorag_prompts.json` `dont_know_phrases` | no (dumped verbatim) |
| Question and answer calls | `data/qa/query/openai_gen_query.py`, `llama_gen_query.py`, `generation_gt/openai_gen_gt.py` | `src/spike/qagen.py` | rewritten: a new message list per call (the original appends to the shared prompt list), the concept prompt used for concept questions (the OpenAI path sent the factoid one), provider-neutral, every call recorded. Two-hop is dumped, not called. The Gemini adapter (`src/spike/providers.py`) asks for one-field JSON (`query`, `answer`) as AutoRAG's OpenAI path asked for structured output |
| Filter calls | `data/qa/filter/dontknow.py`, `passage_dependency.py` | `src/spike/qafilter.py` | rewritten: nothing dropped (sorted into keep / dontknow / passage_dependent / unclear), a reply must be exactly true or false (the llama_index path counted `"true" in reply`), every call recorded |
| `tokenize_ko_kiwi` | `nodes/lexicalretrieval/bm25.py` | `src/spike/tokenizers.py` | yes: one Kiwi instance, built once under a lock; input normalized to NFC |
| `rrf_pure`, `rrf_calculate`, `fuse_per_query`, `normalize_mm`, `normalize_tmm`, `normalize_z`, `normalize_dbsf` | `nodes/hybridretrieval/hybrid_rrf.py`, `hybrid_cc.py` | `src/spike/fusion.py` | rewritten without pandas/numpy, same results where AutoRAG's are finite; zero denominators give a defined value instead of NaN; ties keep first-appearance order; duplicate ids, non-finite scores and out-of-range settings refused |
| Outputs of AutoRAG's fusion functions (test fixture, not code) | as above, run in AutoRAG's venv by `C:\work\autorag-study\tools\fusion_reference.py` | `tests/data/autorag_fusion_reference.json` | no (recorded outputs) |
| Page-per-record parsing (idea only) | `data/parse/langchain_parse.py` | `src/spike/pdfparse.py` | rewritten |
