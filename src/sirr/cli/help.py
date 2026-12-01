"""``sirr --help``: the overview, colored like argparse's help on Python 3.14.

Colors only on a terminal; ``NO_COLOR`` switches them off, and output to a file
or a pipe is plain text, as with argparse.
"""

from __future__ import annotations

import re
import sys
from typing import TextIO

from rich.console import Console
from rich.text import Text

# The colors of Python 3.14's argparse theme (_colorize.Argparse; checked against 3.14).
USAGE = "bold blue"
PROG = "bold magenta"
HEADING = "bold blue"
ACTION = "bold green"  # a command
LABEL = "bold yellow"  # an argument: NAME, FILE
LONG_OPTION = "bold cyan"
# In the usage line, argparse writes arguments and options without bold.
SUMMARY_LABEL = "yellow"
SUMMARY_LONG_OPTION = "cyan"

HEADINGS = ("Start here:", "commands:")
# A line of a command list: two spaces, the command, then its description after 2+ spaces.
_ENTRY = re.compile(r"(  )(\S(?:.*?\S)?)(?=\s{2,}\S|$)(.*)")
_TOKEN = re.compile(r"(\s+)")


def overview_text(overview: str, prog: str) -> Text:
    """The overview with the styles of argparse's help; its plain text is ``overview``."""
    text = Text()
    lines = overview.split("\n")
    in_list = False
    for number, line in enumerate(lines):
        if number:
            text.append("\n")
        if line.startswith("usage: "):
            text.append("usage: ", USAGE)
            _append_command(text, line[len("usage: "):], prog, summary=True)
        elif line in HEADINGS:
            text.append(line, HEADING)
            in_list = True
            continue
        elif in_list and line.startswith("  ") and not line.startswith("   "):
            match = _ENTRY.fullmatch(line)
            if match:
                text.append(match.group(1))
                _append_command(text, match.group(2), prog)
                text.append(match.group(3))
            else:
                text.append(line)
        else:
            text.append(line)
        if not line.strip():
            in_list = False
    return text


def _append_command(text: Text, command: str, prog: str, summary: bool = False) -> None:
    label, long_option = (SUMMARY_LABEL, SUMMARY_LONG_OPTION) if summary else (LABEL, LONG_OPTION)
    for token in _TOKEN.split(command):
        word = token.strip("[]")
        if not token or token.isspace():
            text.append(token)
        elif token == prog:
            text.append(token, PROG)
        elif token.startswith("--"):
            text.append(token, long_option)
        elif word.isupper():
            text.append(token, label)
        else:
            text.append(token, ACTION)


def print_overview(overview: str, prog: str, file: TextIO | None = None) -> None:
    console = Console(file=file or sys.stdout, highlight=False, soft_wrap=True, emoji=False)
    console.print(overview_text(overview, prog))
