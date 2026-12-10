"""Prompt files shared by the answer step (labkit_ko.system) and the judge (labkit_ko.judge).

A prompt file holds every word the model reads: a leading HTML comment (the header, not sent), the system text, a
line `=== USER ===`, then the user text. Its placeholders (`{name}`) must be exactly the ones the caller fills: a
template missing one or naming another is refused before any call, so a field can neither go unfilled nor reach the
model as a literal `{name}`. Values are filled in one pass, so a value that contains `{question}` is not filled again.
"""

import re
from pathlib import Path

USER_MARKER = "=== USER ==="
PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_HEADER = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)


def load(path: Path, fields: tuple[str, ...]) -> tuple[str, str]:
    """(system, user template); refused with the reason when the marker or the placeholders are not exactly right."""
    text = _HEADER.sub("", Path(path).read_text(encoding="utf-8"), count=1)
    if text.count(USER_MARKER) != 1:
        raise ValueError(f"{path}: needs exactly one line {USER_MARKER!r} between the system and the user text")
    system, user = (part.strip() for part in text.split(USER_MARKER))
    found = set(PLACEHOLDER.findall(system + "\n" + user))
    if found != set(fields):
        missing, unknown = sorted(set(fields) - found), sorted(found - set(fields))
        raise ValueError(f"{path}: placeholders must be exactly {list(fields)}; missing {missing}, unknown {unknown}")
    return system, user


def fill(template: str, values: dict[str, str]) -> str:
    return PLACEHOLDER.sub(lambda m: values[m.group(1)], template)
