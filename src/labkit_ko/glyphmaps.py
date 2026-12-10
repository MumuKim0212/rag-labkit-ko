"""Glyph maps: text for characters a PDF font maps to the private-use area (U+E000-U+F8FF).

Such a font has a ToUnicode map, but the map points to private-use code points, so every extractor returns them as
they are: Wingdings by the symbol-font convention (U+F000 + the byte, U+F020-U+F0FF), Hancom's equation font
(`HancomEQN`, Hancom Office "수식") even for digits and operators, which makes a formula unreadable. A map turns
them back into text, per font. A font is matched by name: a key matches when it is part of the font's base name
(the part after a subset prefix such as `ABCDEF+`).

Built-in maps hold only what was checked against page images (2026-12, the sample task's 23 PDFs,
report/extraction_check in that task): nothing is guessed from a code chart. A code point that no map holds stays
as it is and is counted by `labkit_ko.pdfparse`, so a missing entry is seen, not lost. Fonts that are specific to one
document (embedded names such as `TT58742o00`) go into a JSON file for that corpus instead:

    {"note": "why", "fonts": {"TT58742o00": {"F09E": "·"}, "HCRDotum": {"F000": ""}}}

Keys of a font's map are hex code points (with or without `U+`); a value is the replacement text ("" drops it).
"""

import json
from pathlib import Path

BUILTIN: dict[str, dict[int, str]] = {
    # Microsoft symbol font, symbol-font convention U+F0xx. Checked: bullets and step numbers in
    # housing_pension_2026.pdf p27 and p85, the middle dot in 서민·취약계층 and 소각·매각액, the square bullet in
    # policy_finance_debt_adjustment_2026.pdf p52.
    "Wingdings": {0xF020: " ", 0xF08C: "❶", 0xF08D: "❷", 0xF08E: "❸", 0xF09E: "·", 0xF09F: "•", 0xF0A2: "○",
                  0xF0A7: "▪"},
    # Hancom equation editor. Checked on the four formula lines of policy_finance_debt_adjustment_2026.pdf p96
    # (e.g. max[20, min[1.38 × 채무과중도 + 20, 70]]). Digits 5 and 9 did not occur, so they are not mapped.
    "HancomEQN": {0xE034: "1", 0xE035: "2", 0xE036: "3", 0xE037: "4", 0xE039: "6", 0xE03A: "7", 0xE03B: "8",
                  0xE03D: "0", 0xE042: "%", 0xE044: "(", 0xE045: ")", 0xE046: "−", 0xE047: "=", 0xE048: "+",
                  0xE049: "[", 0xE04A: "]", 0xE052: ",", 0xE053: "."},
}


def is_private_use(ch: str) -> bool:
    return 0xE000 <= ord(ch) <= 0xF8FF


def base_font(name: str) -> str:
    return name.split("+", 1)[-1]


def load_map_file(path: Path | str) -> dict[str, dict[int, str]]:
    """Font maps from a JSON file (format in the module docstring); refused with the reason when malformed."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    fonts = data.get("fonts") if isinstance(data, dict) else None
    if not isinstance(fonts, dict):
        raise ValueError(f"{path}: needs an object `fonts` mapping a font name to {{code point: text}}")
    maps: dict[str, dict[int, str]] = {}
    for font, entries in fonts.items():
        if not isinstance(entries, dict):
            raise ValueError(f"{path}: font {font!r} needs an object of code point -> text")
        maps[font] = {}
        for code, text in entries.items():
            try:
                cp = int(str(code).upper().removeprefix("U+"), 16)
            except ValueError:
                raise ValueError(f"{path}: font {font!r}: {code!r} is not a hex code point") from None
            if not isinstance(text, str):
                raise ValueError(f"{path}: font {font!r}: the text for {code} must be a string")
            maps[font][cp] = text
    return maps


def combine(*maps: dict[str, dict[int, str]]) -> dict[str, dict[int, str]]:
    """Later maps add fonts and override entries of earlier ones."""
    out: dict[str, dict[int, str]] = {}
    for m in maps:
        for font, entries in m.items():
            out.setdefault(font, {}).update(entries)
    return out


def for_font(font: str, maps: dict[str, dict[int, str]]) -> dict[int, str]:
    base = base_font(font)
    merged: dict[int, str] = {}
    for key, entries in maps.items():
        if key in base:
            merged.update(entries)
    return merged
