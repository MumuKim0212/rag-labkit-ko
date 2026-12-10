"""Extraction checks and options (labkit_ko.pdfparse, labkit_ko.glyphmaps): the checks never change the text; each option
fixes one problem seen in real PDFs and leaves ordinary text alone."""

import json
import re
from collections import Counter
from pathlib import Path

import pymupdf
import pytest

import synthetic
from labkit_ko import glyphmaps, pdfparse
from labkit_ko.pdfparse import Options

WORDS = ["정책금융은", "정부의", "정책목표를", "위해", "정부재정을", "투입한다"]


def write_gap_only_pdf(path: Path, words=WORDS, gap_em=0.4, lines=3) -> Path:
    """Words placed by position only, no space characters, tight tracking: what an imposition tool wrote in the
    sample task (MuPDF then infers no spaces)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="malgun", fontfile=str(synthetic.FONT))
    font, size = pymupdf.Font(fontfile=str(synthetic.FONT)), 11
    for n in range(lines):
        x, y = 60.0, 100.0 + 20 * n
        for word in words:
            for ch in word:
                page.insert_text((x, y), ch, fontname="malgun", fontsize=size)
                x += font.text_length(ch, fontsize=size) - 0.1 * size
            x += (gap_em + 0.1) * size
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


def write_table_pdf(path: Path) -> Path:
    """A ruled 3x4 table with an empty cell, the shape whose cells shifted in housing_pension_2026.pdf p85."""
    rows = [["가입연령", "종신", "10년", "20년"], ["55세", "444,800", "", "593,920"], ["60세", "600,590", "919,360", "762,460"]]
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="malgun", fontfile=str(synthetic.FONT))
    page.insert_text((60, 70), "표 아래는 월지급금 예시입니다.", fontname="malgun", fontsize=11)
    x0, y0, w, h = 60, 90, 110, 24
    for r in range(len(rows) + 1):
        page.draw_line((x0, y0 + r * h), (x0 + 4 * w, y0 + r * h))
    for c in range(5):
        page.draw_line((x0 + c * w, y0), (x0 + c * w, y0 + len(rows) * h))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            if text:
                page.insert_text((x0 + c * w + 6, y0 + r * h + 16), text, fontname="malgun", fontsize=10)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


# --- re-spacing ---------------------------------------------------------------------------------------------

def test_a_gap_only_page_extracts_without_spaces_and_the_report_says_so(tmp_path):
    folder = tmp_path / "raw"
    write_gap_only_pdf(folder / "gap.pdf")
    stats = {}
    pages = pdfparse.parse_folder(folder, None, stats)
    assert " " not in pages[0]["text"] and WORDS[0] + WORDS[1] in pages[0]["text"]
    report = "\n".join(pdfparse.folder_report(folder, pages, stats))
    assert "WARNING gap.pdf: 3 of 3 Korean lines have no space" in report and "--respace" in report


def test_respace_restores_the_word_spaces(tmp_path):
    path = write_gap_only_pdf(tmp_path / "gap.pdf")
    stats = pdfparse._new_stats()
    (page,) = pdfparse.parse_pdf(path, Options(respace_em=0.2), stats)
    assert page["text"].splitlines()[0] == " ".join(WORDS)
    assert stats["spaces_added"] == 3 * (len(WORDS) - 1)


def test_respace_leaves_text_with_real_spaces_alone(synthetic_raw):
    stats = {}
    plain = pdfparse.parse_folder(synthetic_raw)
    fixed = pdfparse.parse_folder(synthetic_raw, Options(respace_em=0.2), stats)
    assert [squash(p["text"]) for p in plain] == [squash(p["text"]) for p in fixed]
    assert sum(s["spaces_added"] for s in stats.values()) == 0


def test_a_gap_below_the_threshold_is_not_a_space(tmp_path):
    path = write_gap_only_pdf(tmp_path / "gap.pdf", gap_em=0.15)
    (page,) = pdfparse.parse_pdf(path, Options(respace_em=0.2))
    assert " " not in page["text"]


def test_without_options_the_text_is_get_text_exactly(synthetic_raw):
    for path in sorted(synthetic_raw.glob("*.pdf")):
        with pymupdf.open(path) as doc:
            expected = [pdfparse.nfc(p.get_text("text")).strip() for p in doc]
        assert [p["text"] for p in pdfparse.parse_pdf(path)] == expected


# --- glyph maps -----------------------------------------------------------------------------------------------

def line(*spans):
    """A rawdict line: spans of (font, text, x0); glyphs 5 pt wide, touching."""
    out = []
    for font, text, x in spans:
        chars = [{"c": ch, "bbox": (x + 5 * i, 0, x + 5 * i + 5, 10)} for i, ch in enumerate(text)]
        out.append({"font": font, "size": 10.0, "chars": chars})
    return {"spans": out}


def test_hancom_equation_digits_and_operators_come_back():
    eqn = "".join(chr(c) for c in (0xE049, 0xE035, 0xE03D, 0xE052))  # [20,
    stats = pdfparse._new_stats()
    text = pdfparse._line_text(line(("ABCDEF+HancomEQN", "max" + eqn, 0)), Options(glyph_maps=glyphmaps.BUILTIN), stats)
    assert text == "max[20," and stats["glyphs_mapped"] == 4 and not stats["private_use_left"]


def test_wingdings_bullets_and_middle_dot_come_back():
    stats = pdfparse._new_stats()
    text = pdfparse._line_text(line(("XYZ+Wingdings", "", 0), ("Malgun", "서민", 5), ("Wingdings", "", 15),
                                    ("Malgun", "취약계층", 20)), Options(glyph_maps=glyphmaps.BUILTIN), stats)
    assert text == "○서민·취약계층"


def test_a_private_use_character_no_map_holds_is_kept_and_counted_by_font():
    stats = pdfparse._new_stats()
    text = pdfparse._line_text(line(("HCRDotum", "(적립금)", 0), ("Wingdings", "", 40)),
                               Options(glyph_maps=glyphmaps.BUILTIN), stats)
    assert text == "(적립금)"
    assert stats["private_use_left"] == Counter({"HCRDotum": 1, "Wingdings": 1})


def test_the_same_code_point_in_another_font_is_not_mapped():
    # U+F09E is a middle dot in Wingdings; a Symbol-convention font may use it for something else.
    text = pdfparse._line_text(line(("Symbol", "", 0)), Options(glyph_maps=glyphmaps.BUILTIN), pdfparse._new_stats())
    assert text == ""


def test_a_map_file_adds_fonts_and_can_drop_a_glyph(tmp_path):
    f = tmp_path / "map.json"
    f.write_text(json.dumps({"note": "sample", "fonts": {"TT58742o00": {"F09E": "·"}, "HCRDotum": {"U+F000": ""}}}),
                 encoding="utf-8")
    maps = glyphmaps.combine(glyphmaps.BUILTIN, glyphmaps.load_map_file(f))
    text = pdfparse._line_text(line(("HCRDotum", "(적립금)", 0), ("TT58742o00", "", 40)), Options(glyph_maps=maps),
                               pdfparse._new_stats())
    assert text == "(적립금)·"


@pytest.mark.parametrize("content,message", [('{"fonts": []}', "fonts"), ('{"fonts": {"A": {"zz": "x"}}}', "hex"),
                                             ('{"fonts": {"A": {"F000": 1}}}', "string"), ('{"x": 1}', "fonts")])
def test_a_malformed_map_file_is_refused(tmp_path, content, message):
    f = tmp_path / "map.json"
    f.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        glyphmaps.load_map_file(f)


def test_without_glyph_maps_private_use_characters_are_still_reported_per_font():
    stats = pdfparse._new_stats()
    blocks = [{"type": 0, "bbox": (0, 0, 50, 10), "lines": [line(("Wingdings", "항목", 0))]}]
    pdfparse._count_private_use(blocks, stats)
    report = pdfparse.folder_report(Path("."), [{"file": "a.pdf", "page": 1, "text": "항목"}], {"a.pdf": stats})
    assert any("private-use characters left (Wingdings 1)" in l for l in report)


# --- tables ---------------------------------------------------------------------------------------------------

def test_tables_keep_each_value_in_its_column_and_empty_cells_empty(tmp_path):
    path = write_table_pdf(tmp_path / "table.pdf")
    plain = pdfparse.parse_pdf(path)[0]["text"]
    assert "|" not in plain
    stats = pdfparse._new_stats()
    text = pdfparse.parse_pdf(path, Options(tables=True), stats)[0]["text"]
    assert text.splitlines()[0] == "표 아래는 월지급금 예시입니다."
    assert "| 가입연령 | 종신 | 10년 | 20년 |" in text
    assert "| 55세 | 444,800 |  | 593,920 |" in text and "| 60세 | 600,590 | 919,360 | 762,460 |" in text
    assert stats["tables"] == 1 and stats["table_pages"] == [1]
    assert squash(text).count("593,920") == 1  # the table replaces its blocks, it is not added next to them


def test_a_page_without_a_table_is_the_same_text_with_tables_on(synthetic_raw):
    plain = pdfparse.parse_folder(synthetic_raw, Options(respace_em=0.2))
    tabled = pdfparse.parse_folder(synthetic_raw, Options(respace_em=0.2, tables=True))
    assert plain == tabled


def test_table_cells_get_the_glyph_maps_and_pipes_are_escaped():
    stats = pdfparse._new_stats()
    md = pdfparse.table_markdown([["항목", "값"], [" a|b", None]], Options(glyph_maps=glyphmaps.BUILTIN), stats)
    assert md.splitlines() == ["| 항목 | 값 |", "|---|---|", "| • a\\|b |  |"]


# --- command line and record ----------------------------------------------------------------------------------

def test_the_command_line_writes_the_settings_beside_the_pages(tmp_path, capsys):
    raw = tmp_path / "raw"
    write_gap_only_pdf(raw / "gap.pdf")
    f = tmp_path / "map.json"
    f.write_text('{"fonts": {"HCRDotum": {"F000": ""}}}', encoding="utf-8")
    out = tmp_path / "corpus" / "pages.jsonl"
    pdfparse.main([str(raw), str(out), "--respace", "--glyph-map", str(f), "--tables"])
    meta = json.loads((tmp_path / "corpus" / "pages.meta.json").read_text(encoding="utf-8"))
    assert meta["options"] == {"respace_em": 0.2, "glyph_map_fonts": ["HCRDotum", "HancomEQN", "Wingdings"],
                               "tables": True, "glyph_map_file": str(f)}
    assert meta["files"]["gap.pdf"]["spaces_added"] == 15 and meta["pymupdf"]
    assert "15 spaces added" in capsys.readouterr().out


def test_without_options_the_settings_say_so(tmp_path, synthetic_raw):
    out = tmp_path / "pages.jsonl"
    pdfparse.main([str(synthetic_raw), str(out)])
    meta = json.loads((tmp_path / "pages.meta.json").read_text(encoding="utf-8"))
    assert meta["options"] == {"respace_em": None, "glyph_map_fonts": [], "tables": False, "glyph_map_file": None}


def test_a_respace_gap_of_zero_is_refused(tmp_path, synthetic_raw):
    with pytest.raises(ValueError, match="above 0"):
        pdfparse.main([str(synthetic_raw), str(tmp_path / "p.jsonl"), "--respace", "0"])
