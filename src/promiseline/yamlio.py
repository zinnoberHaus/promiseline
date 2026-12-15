"""Reading and editing promise files.

Promise files are written by people, so we read them with a loader that follows
YAML 1.2 for booleans: `on: 2026-12-15` must stay a key called "on", not `True`
(PyYAML's default YAML 1.1 rules turn on/off/yes/no into booleans).

Edits (approving, changing the sentence) are made to the text, line by line, so
comments and layout the person wrote survive.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
from typing import Any

import yaml


class _Loader(yaml.SafeLoader):
    """SafeLoader with YAML 1.2 booleans (only true/false)."""


_Loader.yaml_implicit_resolvers = {
    key: [r for r in resolvers if r[0] != "tag:yaml.org,2002:bool"]
    for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)


def _plain(value: Any) -> Any:
    """Dates and datetimes become ISO strings, recursively."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.isoformat()
    return value


def load(text: str) -> Any:
    return _plain(yaml.load(text, Loader=_Loader))


_SAFE_PLAIN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9 _.,/()@+'\-]*$")
_RESERVED = {"true", "false", "null", "~", "yes", "no", "on", "off", ""}


def scalar(value: Any) -> str:
    """Render one value as a YAML scalar that reads well and parses back the same."""
    if value is None:
        return '""'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if (
        _SAFE_PLAIN.match(text)
        and text.lower() not in _RESERVED
        and not text.endswith(" ")
        and ": " not in text
        and " #" not in text
        and not re.match(r"^[0-9.\-+]+$", text)  # would read back as a number or date
        and not re.match(r"^\d{4}-\d{2}-\d{2}", text)
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


def _top_level_block(lines: list[str], key: str) -> tuple[int, int] | None:
    """Return (start, end) line indexes of a top-level `key:` block, end exclusive."""
    pattern = re.compile(rf"^{re.escape(key)}\s*:")
    for i, line in enumerate(lines):
        if pattern.match(line):
            end = i + 1
            while end < len(lines):
                nxt = lines[end]
                if nxt.strip() == "":
                    # a blank line belongs to the block only if indented content follows
                    look = end + 1
                    while look < len(lines) and lines[look].strip() == "":
                        look += 1
                    if look < len(lines) and lines[look].startswith((" ", "\t", "-")) and not lines[look].startswith("---"):
                        end = look
                        continue
                    break
                if nxt.startswith((" ", "\t")) or (nxt.startswith("-") and not nxt.startswith("---")):
                    end += 1
                    continue
                break
            return i, end
    return None


def _trailing_comment(line: str) -> str:
    """The `  # comment` part at the end of a simple `key: value` line, if any."""
    m = re.search(r"(\s+#.*)$", line)
    if not m:
        return ""
    # make sure the # is not inside quotes
    before = line[: m.start()]
    if before.count('"') % 2 == 1 or before.count("'") % 2 == 1:
        return ""
    return m.group(1)


def set_top_level(text: str, key: str, block: list[str], after: tuple[str, ...] = ()) -> str:
    """Replace the top-level `key` block with `block` lines, or insert it.

    When the key is missing, the block goes after the first key in `after` that
    exists, or at the end of the file.
    """
    lines = text.splitlines()
    found = _top_level_block(lines, key)
    if found:
        start, end = found
        if len(block) == 1 and end - start == 1:
            # keep a trailing "# comment", aligned where it was
            comment = _trailing_comment(lines[start]).lstrip()
            if comment and "#" not in block[0]:
                hash_col = len(lines[start]) - len(comment)
                spaces = max(2, hash_col - len(block[0]))
                block = [block[0] + " " * spaces + comment]
        lines[start:end] = block
    else:
        insert_at = len(lines)
        for anchor in after:
            got = _top_level_block(lines, anchor)
            if got:
                insert_at = got[1]
                break
        lines[insert_at:insert_at] = block
    return "\n".join(lines) + "\n"


def set_scalar(text: str, key: str, value: Any, after: tuple[str, ...] = ()) -> str:
    return set_top_level(text, key, [f"{key}: {scalar(value)}"], after=after)
