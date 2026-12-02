"""PDF -> page texts, written as the JSONL labkit reads for `golden.pages` and the index reads as its corpus.

One line per page: {"file": <NFC basename>, "page": <1-based page number>, "text": "<NFC text>"}.

Kept from AutoRAG (data/parse/langchain_parse.py): one record per page, so a chunk never crosses a page and its
`page` is exact. Changed:
- the page number is the PDF's own page index (`page.number + 1`), not a counter over the documents a loader
  returned, and empty pages are written too, so a blank page never shifts the pages after it;
- no parser without page numbers is offered (AutoRAG's default `pdfminer` yields page -1, which labkit accepts as a
  whole number and then scores as a miss on every question, without a warning);
- `file` is the NFC basename, the form labkit compares (`labkit.eval.metrics.nfc`); a full path never matches;
- the text is NFC too: a PDF can hold decomposed Hangul, which kiwi then tokenizes into jamo while labkit's
  evidence check (NFKC) still passes, so only retrieval would get worse.

PDFs in subfolders are read as well; two PDFs with the same file name are refused, because labkit names a
document by its file name only. `folder_report` lists what a reader of the extraction must check: per file, the
empty pages (a scanned page has no text layer and comes out empty) and the files that were skipped (not PDF).
The extraction order is PyMuPDF's: two-column pages and tables need a look at the text (workflow step 1).
"""

import json
import sys
import unicodedata
from pathlib import Path

import pymupdf


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def parse_pdf(path: Path) -> list[dict]:
    name = nfc(path.name)
    with pymupdf.open(path) as doc:
        return [{"file": name, "page": page.number + 1, "text": nfc(page.get_text("text")).strip()} for page in doc]


def _pdfs(folder: Path) -> list[Path]:
    paths = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"]
    by_name: dict[str, list[Path]] = {}
    for p in paths:
        by_name.setdefault(nfc(p.name), []).append(p)
    repeated = {name: ps for name, ps in by_name.items() if len(ps) > 1}
    if repeated:
        listed = "; ".join(f"{name}: {', '.join(str(p.relative_to(folder)) for p in ps)}" for name, ps in repeated.items())
        raise ValueError(f"PDFs with the same file name (labkit names a document by its file name): {listed}")
    return sorted(paths, key=lambda p: nfc(p.name))


def parse_folder(folder: Path) -> list[dict]:
    pages = []
    for path in _pdfs(folder):
        pages += parse_pdf(path)
    return pages


def folder_report(folder: Path, pages: list[dict]) -> list[str]:
    lines = []
    files = sorted({p["file"] for p in pages})
    for name in files:
        mine = [p for p in pages if p["file"] == name]
        empty = [p["page"] for p in mine if not p["text"]]
        chars = sum(len(p["text"]) for p in mine)
        note = f", empty pages {empty} (scanned? no text layer)" if empty else ""
        lines.append(f"{name}: {len(mine)} pages, {chars} chars{note}")
    skipped = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file() and p.suffix.lower() != ".pdf")
    lines += [f"{name}: skipped (not a PDF)" for name in skipped]
    return lines


def write_pages(pages: list[dict], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for page in pages:
            f.write(json.dumps(page, ensure_ascii=False) + "\n")


def main(argv: list[str]) -> int:
    folder, out = Path(argv[0]), Path(argv[1])
    pages = parse_folder(folder)
    write_pages(pages, out)
    print(f"{len(pages)} pages from {len({p['file'] for p in pages})} files -> {out}")
    for line in folder_report(folder, pages):
        print("  " + line)
    return 0


if __name__ == "__main__":  # python -m spike.pdfparse corpus/raw corpus/pages.jsonl
    sys.exit(main(sys.argv[1:]))
