"""PDF -> page texts, written as the JSONL labkit reads for `golden.pages` and the index reads as its corpus.

    python -m labkit_ko.pdfparse corpus/raw corpus/pages.jsonl [--respace [EM]] [--glyph-map [FILE]] [--tables]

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
document by its file name only.

Checks, always run, printed per file (`folder_report`), never changing the text:
- empty pages (a scanned page has no text layer);
- Korean lines without a space: lines of 12+ Hangul with no space. A PDF can place words by position only, with
  no space characters (seen: an imposition tool's output, 40% of lines), and MuPDF does not always infer them.
  Above 10% of a file's Korean lines the report says to try `--respace`;
- private-use characters left in the text, per font (see labkit_ko.glyphmaps). Any left are reported with the font,
  so a map can be added.

Options, all off by default, because each changes pages.jsonl and so every index and comparison made from it;
decide them in workflow step 1 from the checks above and record the choice (the run writes <out>.meta.json):
- `--respace [EM]`: insert a space between two glyphs on a line when the gap is more than EM (default 0.2) times
  the font size and neither side is already a space. Text with real spaces has gaps near 0 and does not change.
- `--glyph-map [FILE]`: replace private-use characters by font, with the built-in maps (labkit_ko.glyphmaps) plus
  FILE's (JSON) for fonts specific to one corpus.
- `--tables`: tables found by PyMuPDF's `find_tables` replace their text blocks with a Markdown table at the place
  of the table's first block, so a cell keeps its row and column and an empty cell stays empty. Check the result
  before using it: in the sample task (2026-12) ruled grid tables came out exact, but a table without horizontal
  rules collapsed all its rows into one (each column's cells joined), which is worse than the plain text, and
  boxed contents pages were taken for tables. The report gives the count and pages per file. Cell text gets the
  glyph maps by code point (cells carry no font), and no re-spacing; a quote copied from the plain text that spans
  cells no longer matches (labkit golden-check names it).
With any option the page text is assembled from PyMuPDF's characters (rawdict) instead of `get_text("text")`; the
words are the same, line breaks can differ slightly.
"""

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from . import glyphmaps

RESPACE_EM = 0.2
UNSPACED_WARN = 0.10
_HANGUL = re.compile(r"[가-힣]")


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


@dataclass
class Options:
    respace_em: float | None = None                      # None: off
    glyph_maps: dict[str, dict[int, str]] = field(default_factory=dict)  # empty: off
    tables: bool = False

    @property
    def assemble(self) -> bool:
        return self.respace_em is not None or bool(self.glyph_maps) or self.tables

    def describe(self) -> dict:
        return {"respace_em": self.respace_em, "glyph_map_fonts": sorted(self.glyph_maps), "tables": self.tables}


def _new_stats() -> dict:
    return {"spaces_added": 0, "glyphs_mapped": 0, "private_use_left": Counter(), "tables": 0, "table_pages": []}


def _line_text(line: dict, opts: Options, stats: dict) -> str:
    out: list[str] = []
    prev_x1, prev_char = None, " "
    for span in line["spans"]:
        fmap = glyphmaps.for_font(span["font"], opts.glyph_maps)
        size = span["size"] or 1.0
        for c in span["chars"]:
            ch = c["c"]
            if ord(ch) in fmap:
                ch = fmap[ord(ch)]
                stats["glyphs_mapped"] += 1
            elif glyphmaps.is_private_use(ch):
                stats["private_use_left"][glyphmaps.base_font(span["font"])] += 1
            if not ch:
                continue
            if (opts.respace_em is not None and prev_x1 is not None and not ch[0].isspace() and not prev_char.isspace()
                    and (c["bbox"][0] - prev_x1) / size > opts.respace_em):
                out.append(" ")
                stats["spaces_added"] += 1
            out.append(ch)
            prev_x1, prev_char = c["bbox"][2], ch[-1]
    return "".join(out).rstrip()


def _cell(text: str | None, opts: Options, stats: dict) -> str:
    if not text:
        return ""
    merged = {cp: t for entries in opts.glyph_maps.values() for cp, t in entries.items()}
    out = []
    for ch in text:
        if ord(ch) in merged:
            out.append(merged[ord(ch)])
            stats["glyphs_mapped"] += 1
        else:
            if glyphmaps.is_private_use(ch):
                stats["private_use_left"]["(table cell)"] += 1
            out.append(ch)
    return " ".join("".join(out).split()).replace("|", "\\|")


def table_markdown(rows: list[list[str | None]], opts: Options, stats: dict) -> str:
    rows = [[_cell(c, opts, stats) for c in row] for row in rows if row]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n".join(lines)


def _inside(bbox, rect) -> bool:
    x, y = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]


def assemble_page(blocks: list[dict], opts: Options, stats: dict,
                  tables: list[tuple[tuple, list[list[str | None]]]] = ()) -> str:
    """Page text from rawdict blocks: lines joined by newlines; each table (bbox, rows) in place of its blocks."""
    parts: list[str] = []
    emitted: set[int] = set()
    for block in blocks:
        if block.get("type") != 0:
            continue
        k = next((i for i, (rect, _) in enumerate(tables) if _inside(block["bbox"], rect)), None)
        if k is not None:
            if k not in emitted:
                emitted.add(k)
                parts.append(table_markdown(tables[k][1], opts, stats))
            continue
        lines = [_line_text(line, opts, stats) for line in block.get("lines", [])]
        parts.append("\n".join(l for l in lines if l))
    parts += [table_markdown(rows, opts, stats) for i, (_, rows) in enumerate(tables) if i not in emitted]
    return "\n".join(p for p in parts if p)


def _count_private_use(blocks: list[dict], stats: dict) -> None:
    for block in blocks:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for c in span["chars"]:
                    if glyphmaps.is_private_use(c["c"]):
                        stats["private_use_left"][glyphmaps.base_font(span["font"])] += 1


def parse_pdf(path: Path, options: Options | None = None, stats: dict | None = None) -> list[dict]:
    opts = options or Options()
    stats = stats if stats is not None else _new_stats()
    name = nfc(path.name)
    pages = []
    with pymupdf.open(path) as doc:
        for page in doc:
            blocks = page.get_text("rawdict")["blocks"]
            if opts.assemble:
                found = []
                if opts.tables:
                    found = [(tuple(t.bbox), t.extract()) for t in page.find_tables().tables]
                    if found:
                        stats["tables"] += len(found)
                        stats["table_pages"].append(page.number + 1)
                text = assemble_page(blocks, opts, stats, found)
            else:
                text = page.get_text("text")
                _count_private_use(blocks, stats)
            pages.append({"file": name, "page": page.number + 1, "text": nfc(text).strip()})
    return pages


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


def parse_folder(folder: Path, options: Options | None = None, stats: dict | None = None) -> list[dict]:
    """All PDFs under folder. `stats`, if given, is filled with one entry per file name."""
    pages = []
    for path in _pdfs(folder):
        file_stats = _new_stats()
        pages += parse_pdf(path, options, file_stats)
        if stats is not None:
            stats[nfc(path.name)] = file_stats
    return pages


def unspaced_lines(text: str) -> tuple[int, int]:
    """(Korean lines without a space, Korean lines): a Korean line has 12+ Hangul."""
    korean = [l.strip() for l in text.splitlines() if len(_HANGUL.findall(l)) >= 12]
    return sum(1 for l in korean if " " not in l), len(korean)


def folder_report(folder: Path, pages: list[dict], stats: dict | None = None) -> list[str]:
    lines = []
    for name in sorted({p["file"] for p in pages}):
        mine = [p for p in pages if p["file"] == name]
        empty = [p["page"] for p in mine if not p["text"]]
        chars = sum(len(p["text"]) for p in mine)
        note = f", empty pages {empty} (scanned? no text layer)" if empty else ""
        lines.append(f"{name}: {len(mine)} pages, {chars} chars{note}")
        bare, korean = map(sum, zip(*(unspaced_lines(p["text"]) for p in mine))) if mine else (0, 0)
        if korean and bare / korean >= UNSPACED_WARN:
            lines.append(f"  WARNING {name}: {bare} of {korean} Korean lines have no space ({bare / korean:.0%}); "
                         "words may be placed without space characters: try --respace")
        s = (stats or {}).get(name)
        if s:
            if s["private_use_left"]:
                fonts = ", ".join(f"{f} {n}" for f, n in s["private_use_left"].most_common())
                lines.append(f"  WARNING {name}: private-use characters left ({fonts}): add a glyph map for the "
                             "font (labkit_ko.glyphmaps, --glyph-map FILE)")
            done = [f"{s['spaces_added']} spaces added" if s["spaces_added"] else "",
                    f"{s['glyphs_mapped']} glyphs mapped" if s["glyphs_mapped"] else "",
                    f"{s['tables']} tables on pages {s['table_pages']}" if s["tables"] else ""]
            if any(done):
                lines.append("  " + "; ".join(d for d in done if d))
    skipped = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file() and p.suffix.lower() != ".pdf")
    lines += [f"{name}: skipped (not a PDF)" for name in skipped]
    return lines


def write_pages(pages: list[dict], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        for page in pages:
            f.write(json.dumps(page, ensure_ascii=False) + "\n")


def meta_path(out: Path) -> Path:
    return out.with_name(out.stem + ".meta.json")


def write_meta(out: Path, opts: Options, stats: dict, glyph_map_file: str | None) -> Path:
    path = meta_path(out)
    files = {name: {"spaces_added": s["spaces_added"], "glyphs_mapped": s["glyphs_mapped"],
                    "private_use_left": dict(s["private_use_left"]), "tables": s["tables"],
                    "table_pages": s["table_pages"]} for name, s in stats.items()}
    meta = {"options": {**opts.describe(), "glyph_map_file": glyph_map_file}, "pymupdf": pymupdf.VersionBind,
            "pages_file": out.name, "files": files}
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def options_from_args(args: argparse.Namespace) -> Options:
    maps: dict[str, dict[int, str]] = {}
    if args.glyph_map is not None:
        maps = glyphmaps.combine(glyphmaps.BUILTIN, glyphmaps.load_map_file(args.glyph_map) if args.glyph_map else {})
    if args.respace is not None and args.respace <= 0:
        raise ValueError("--respace needs a gap above 0 (in font sizes)")
    return Options(respace_em=args.respace, glyph_maps=maps, tables=args.tables)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m labkit_ko.pdfparse")
    parser.add_argument("folder")
    parser.add_argument("out")
    parser.add_argument("--respace", nargs="?", type=float, const=RESPACE_EM, default=None, metavar="EM",
                        help=f"add spaces at glyph gaps above EM font sizes (default {RESPACE_EM})")
    parser.add_argument("--glyph-map", nargs="?", const="", default=None, metavar="FILE",
                        help="map private-use characters by font: built-in maps, plus FILE (JSON) if given")
    parser.add_argument("--tables", action="store_true", help="write tables found by find_tables as Markdown")
    args = parser.parse_args(argv)
    folder, out = Path(args.folder), Path(args.out)
    opts = options_from_args(args)
    stats: dict = {}
    pages = parse_folder(folder, opts, stats)
    write_pages(pages, out)
    meta = write_meta(out, opts, stats, args.glyph_map or None)
    print(f"{len(pages)} pages from {len({p['file'] for p in pages})} files -> {out} (settings: {meta.name})")
    for line in folder_report(folder, pages, stats):
        print("  " + line)
    return 0


if __name__ == "__main__":  # python -m labkit_ko.pdfparse corpus/raw corpus/pages.jsonl
    sys.exit(main(sys.argv[1:]))
