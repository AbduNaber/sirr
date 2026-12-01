"""D-38 point 7: one table of keys, docs/KEYS.md, for the four tools.

How it works:

- The table: the rows of the Markdown table in docs/KEYS.md. The first cell holds the keys of
  a row, each in backticks (`1`–`9` is the digits 1 to 9). A tool's cell that starts with ✓
  marks the tool; anything else ("—") leaves the key free there.
- A key is compared by its *base*: without "Shift+", and a letter in lower case (`N` is the
  base `n`, `Shift+Tab` is `Tab`). The tools handle Shift in the same handler as the key
  without it, so Shift is not a key of its own here.
- The terminal monitor: the dicts of src/sirr/ui/keys.py (characters, escape sequences and
  Windows extended keys).
- VS Code and the browser viewer: the source of their keydown handlers, cut out as text. The
  key strings are the string literals compared with `===` or in a `case`, those of an array
  before `.includes(`, and (in the browser viewer's Together) the property names of its
  `moves` object. Only strings that are key names count (one character, or a name such as
  "ArrowUp"), so that `tagName === "INPUT"` is not taken for a key.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sirr.ui import keys as terminal_keys
from sirr.ui.keys import Key

ROOT = Path(__file__).resolve().parents[1]
TABLE = ROOT / "docs" / "KEYS.md"
TOOLS = ("Terminal monitor", "VS Code session tab", "VS Code Together", "Browser viewer")

# The names of the table for the names of KeyboardEvent.key.
_JS_NAMES = {
    "ArrowUp": "↑", "ArrowDown": "↓", "ArrowLeft": "←", "ArrowRight": "→", "PageUp": "PgUp",
    "PageDown": "PgDn", "Home": "Home", "End": "End", "Escape": "Esc", "Backspace": "Backspace",
    "Enter": "Enter", "Tab": "Tab", " ": "Space", **{f"F{n}": f"F{n}" for n in range(1, 13)},
}
_TERMINAL_NAMES = {Key.UP: "↑", Key.DOWN: "↓", Key.PAGE_UP: "PgUp", Key.PAGE_DOWN: "PgDn",
                   Key.HOME: "Home", Key.END: "End", Key.PREVIOUS_NODE: "Tab"}
_TERMINAL_CHARACTERS = {" ": "Space", "\r": "Enter", "\n": "Enter", "\t": "Tab"}


def base(key: str) -> str:
    key = key.removeprefix("Shift+")
    return key.lower() if len(key) == 1 else key


def table() -> list[tuple[set[str], str, dict[str, bool]]]:
    """(the base keys, the meaning, which tools are marked) of each row."""
    lines = [line for line in TABLE.read_text(encoding="utf-8").splitlines() if line.startswith("|")]
    header = [cell.strip() for cell in lines[0].strip("|").split("|")]
    assert header[:2] == ["Key", "Meaning"] and tuple(header[2:]) == TOOLS, header
    rows = []
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        assert len(cells) == len(header), line
        first = re.sub(r"`(\d)`–`(\d)`", lambda m: " ".join(f"`{n}`" for n in range(int(m[1]), int(m[2]) + 1)), cells[0])
        names = re.findall(r"`([^`]+)`", first)
        assert names, line
        rows.append(({base(name) for name in names}, cells[1],
                     {tool: cell.startswith("✓") for tool, cell in zip(TOOLS, cells[2:], strict=True)}))
    return rows


def terminal() -> set[str]:
    found = {_TERMINAL_CHARACTERS.get(character, base(character)) for character in terminal_keys._CHARACTER_KEYS}  # noqa: SLF001
    for key in [*terminal_keys._ESCAPE_SEQUENCES.values(), *terminal_keys._WINDOWS_EXTENDED_KEYS.values()]:  # noqa: SLF001
        found.add(_TERMINAL_NAMES[key])
    return found


def _between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin)]


def key_strings(source: str) -> set[str]:
    """The key names compared in a keydown handler's source (see the module's docstring)."""
    strings = re.findall(r'(?:===|\bcase)\s*"([^"]*)"', source)
    for array in re.findall(r"\[([^\[\]]*)\]\.includes\(", source):
        strings += re.findall(r'"([^"]*)"', array)
    moves = re.search(r"const moves = \{([^}]*)\}", source)
    if moves:
        strings += re.findall(r"(\w+):", moves[1])
    return {_JS_NAMES.get(s, base(s)) for s in strings if s in _JS_NAMES or len(s) == 1}


def session_tab() -> set[str]:
    page = (ROOT / "vscode" / "media" / "session.js").read_text(encoding="utf-8")
    return key_strings(_between(page, 'document.addEventListener("keydown"', 'post({ type: "ready" });'))


def together_tab() -> set[str]:
    page = (ROOT / "vscode" / "media" / "together.js").read_text(encoding="utf-8")
    return key_strings(_between(page, 'document.addEventListener("keydown"', 'vscode.postMessage({ type: "ready" });'))


def browser_viewer() -> set[str]:
    source = ROOT / "src" / "sirr" / "viewer" / "source"
    page = (source / "input.js").read_text(encoding="utf-8")
    together = (source / "together.js").read_text(encoding="utf-8")
    # The page's own handler (not the splitters' or a text box's), and its Together's.
    return (key_strings(_between(page, '\ndocument.addEventListener("keydown"', "\n});\n"))
            | key_strings(_between(together, "function togetherKey(event)", "\n}\n")))


TOOL_KEYS = {"Terminal monitor": terminal, "VS Code session tab": session_tab,
             "VS Code Together": together_tab, "Browser viewer": browser_viewer}


def test_the_extraction_finds_the_keys() -> None:
    # A guard for the extraction itself: a few keys each tool is known to have.
    assert {"n", ".", ",", "a", "Tab", "Space", "Enter", "PgUp", "1", "9", "q"} <= terminal()
    assert {"]", "[", "←", "→", "Backspace", "F8", "n", "g", "p", "Esc"} <= session_tab()
    assert {"↑", "↓", "PgUp", "PgDn", "Home", "End", "n", "g", "e", "c", "p", "?"} == together_tab()  # e c p; the keys guide ?
    assert {"?", "/", "m", "t", "n", "a", "Esc", "PgUp"} <= browser_viewer()
    assert "INPUT" not in session_tab() and "SELECT" not in browser_viewer()


def test_no_key_has_two_meanings() -> None:
    seen: dict[str, str] = {}
    for names, meaning, _ in table():
        for name in names:
            assert name not in seen, f"{name}: {seen[name]!r} and {meaning!r}"
            seen[name] = meaning


@pytest.mark.parametrize("tool", TOOLS)
def test_the_table_has_every_key_of_the_tool(tool: str) -> None:
    marked = {name for names, _, tools in table() if tools[tool] for name in names}
    have = TOOL_KEYS[tool]()
    assert have - marked == set(), f"{tool} has keys that are not marked in docs/KEYS.md"
    assert marked - have == set(), f"docs/KEYS.md marks keys that {tool} does not have"


def test_the_keys_of_the_anomalies_and_changes() -> None:
    rows = {meaning: tools for _, meaning, tools in table()}
    by_key = {name: tools for names, _, tools in table() for name in names}
    assert all(by_key["n"].values())  # n and N: the anomalies, in every tool
    assert by_key["."]["Terminal monitor"] and not by_key["."]["VS Code session tab"]
    assert by_key["r"] == {"Terminal monitor": True, "VS Code session tab": True,
                           "VS Code Together": False, "Browser viewer": False}
    assert by_key["PgUp"]["VS Code Together"] and by_key["g"]["VS Code Together"]
    assert rows  # the table is not empty
