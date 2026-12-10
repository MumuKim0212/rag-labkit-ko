"""labkit_ko: Korean-document parts for rag-labkit. Started in the spike (SPIKE.md) as the parts of AutoRAG
(legacy) worth keeping, rebuilt to fit labkit's contracts; the work on Korean PDFs added to it.

Modules: pdfparse (PDF -> pages.jsonl), chunking (deterministic chunk ids), tokenizers (kiwi / space),
index (BM25 index per labkit index_key), system (`kiwi-bm25`, registered for labkit), qagen (golden drafts).
"""
