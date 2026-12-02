"""Page texts -> chunks with ids that are the same on every run, never longer than `chunking.max_chars`.

AutoRAG names chunks with uuid4 (data/chunk/langchain_chunk.py) and stamps metadata with datetime.now(), so two runs
over the same corpus give different ids and a QA set made on one run points at nothing on the next. Here a chunk id
is `<file>#p<page>#c<i>`, which depends only on the page text, the chunking settings and CHUNKER_VERSION.

Chunks stay inside one page (as in AutoRAG, which chunks each parsed page separately), so each chunk has one exact
`page` for labkit's page metrics. How a page is cut:

1. Into sentences: after `.`, `!` or `?` followed by whitespace, and after a Hangul syllable + `.` followed directly by
   a Hangul syllable (`문장이다.둘째`). `1.5` is not a sentence end.
2. Sentences are packed greedily up to `max_chars`; a sentence that fits is never cut, so an evidence quote of one
   sentence stays in one chunk.
3. A "sentence" longer than `max_chars` (a table, a list, a page with no sentence ends) is cut at its line breaks
   first (table rows, list items, PDF line wraps), the lines packed up to `max_chars`; a line still longer is
   wrapped at spaces, and a word longer than `max_chars` is cut. So no chunk is longer than `max_chars`.
   `chunk_stats` counts how many sentences needed this, which the index build records.

Whitespace inside a chunk is collapsed to single spaces (labkit matches evidence with all whitespace removed).
"""

import re

CHUNKER_VERSION = 2  # change when the same pages and settings would give other chunks

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|(?<=[가-힣]\.)(?=[가-힣])")


def _flat(text: str) -> str:
    return " ".join(text.split())


def sentences(text: str) -> list[str]:
    """Sentences with their own line breaks kept (step 3 needs them)."""
    return [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]


def _pack(parts: list[str], max_chars: int) -> list[str]:
    out, current = [], ""
    for part in parts:
        if current and len(current) + 1 + len(part) > max_chars:
            out.append(current)
            current = part
        else:
            current = f"{current} {part}" if current else part
    if current:
        out.append(current)
    return out


def _wrap(line: str, max_chars: int) -> list[str]:
    words = []
    for word in line.split():
        words += [word[i:i + max_chars] for i in range(0, len(word), max_chars)]
    return _pack(words, max_chars)


def _split_oversize(sentence: str, max_chars: int) -> list[str]:
    lines = []
    for line in sentence.splitlines():
        line = _flat(line)
        if line:
            lines += [line] if len(line) <= max_chars else _wrap(line, max_chars)
    return _pack(lines, max_chars)


def chunk_page(text: str, max_chars: int) -> tuple[list[str], int]:
    """The chunk texts of one page, and how many sentences were longer than max_chars."""
    parts, oversize = [], 0
    for sentence in sentences(text):
        flat = _flat(sentence)
        if len(flat) <= max_chars:
            parts.append(flat)
        else:
            oversize += 1
            parts += _split_oversize(sentence, max_chars)
    return _pack(parts, max_chars), oversize


def chunk_pages(pages: list[dict], max_chars: int) -> list[dict]:
    return chunk_stats(pages, max_chars)[0]


def chunk_stats(pages: list[dict], max_chars: int) -> tuple[list[dict], dict]:
    if max_chars < 1:
        raise ValueError(f"chunking.max_chars must be at least 1, got {max_chars}")
    chunks, oversize = [], 0
    for page in pages:
        texts, n = chunk_page(page["text"], max_chars)
        oversize += n
        chunks += [{"chunk_id": f"{page['file']}#p{page['page']}#c{i}", "source": page["file"], "page": page["page"],
                    "content": t} for i, t in enumerate(texts)]
    return chunks, {"chunks": len(chunks), "oversize_sentences": oversize, "chunker_version": CHUNKER_VERSION}
