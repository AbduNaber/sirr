"""``sirr saved``: the saved runs and sends (D-21): list, add a line, remove a line or a file."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from sirr.cli.common import EXIT_CONFIG_ERROR, EXIT_OK, PROG_NAME, data_folder


def saved_main(argv: Sequence[str]) -> int:
    """``sirr saved``, ``sirr saved add NAME [run|send] ARGS...``, ``sirr saved remove NAME [LINE]``."""
    from sirr.run.saved import KINDS, SavedError, add_line, kind_of, list_saved, read_lines, remove

    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} saved",
        description="The saved runs and sends: command lines in saved/NAME.run and saved/NAME.send "
        "(sirr run --saved NAME starts a saved run, sirr send --saved NAME sends a saved send). "
        "Without a sub-command, the files are listed. add checks the line as the command would and "
        "adds it without starting anything; remove removes one line (by number) or the whole file.",
        epilog=f"examples:\n  {PROG_NAME} saved\n  {PROG_NAME} saved add lab meter status --port 5005\n  "
        f"{PROG_NAME} saved add bench send meter --port 6000 --host 203.0.113.7\n  {PROG_NAME} saved remove lab 2",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", metavar="{add,remove}")
    add = commands.add_parser("add", help="add a line to a saved run or send without starting it",
                              description="Add a line to saved/NAME.run (or saved/NAME.send with the word send "
                              "before the arguments; a new name is a run unless the word says send). The line "
                              "is checked as the command would check it.")
    add.add_argument("name", metavar="NAME")
    add.add_argument("words", nargs=argparse.REMAINDER, metavar="ARGS",
                     help="the arguments of sirr run or sirr send, after the command word")
    rem = commands.add_parser("remove", help="remove a line (by its number) or a whole saved file",
                              description="Remove line LINE of saved/NAME.run or .send, or the file without LINE.")
    rem.add_argument("name", metavar="NAME")
    rem.add_argument("line", nargs="?", type=int, metavar="LINE")
    args = parser.parse_args(argv)
    data = data_folder()
    if args.command is None:
        files = list_saved(data)
        if not files:
            print(f"No saved runs or sends yet in {data.saved}. Save one with: {PROG_NAME} run NAME --port N "
                  f"--save LAB, or add one with: {PROG_NAME} saved add LAB NAME --port N")
            return EXIT_OK
        for name, kind, count in files:
            print(f"{name:<20} {kind:<5} {count} line{'s' if count != 1 else ''}")
            try:
                for number, words in read_lines(data, name, kind):
                    print(f"  {number:>3}  {PROG_NAME} {kind} {' '.join(words)}")
            except SavedError as exc:
                print(f"       {exc}", file=sys.stderr)
        print(f"\nStart one: {PROG_NAME} run --saved NAME, {PROG_NAME} send --saved NAME; "
              f"--show prints its lines.")
        return EXIT_OK
    if args.command == "remove":
        try:
            print(remove(data, args.name, args.line))
        except SavedError as exc:
            print(f"{PROG_NAME}: {exc}", file=sys.stderr)
            return EXIT_CONFIG_ERROR
        return EXIT_OK
    words = list(args.words)
    if words[:1] == ["--"]:
        words = words[1:]
    kind = kind_of(data, args.name) or "run"
    if words and words[0] in KINDS:
        kind, words = words[0], words[1:]
    try:
        if kind == "run":
            from sirr.cli.run import parse_run_line

            parse_run_line(data, words, (f"{args.name}.run", 0))
        else:
            from sirr.cli.traffic import check_send_line

            check_send_line(data, words)
        number = add_line(data, args.name, kind, words)
    except (SavedError, ValueError) as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    print(f"Added line {number} to saved/{args.name}.{kind}: {PROG_NAME} {kind} {' '.join(words)}")
    print(f"Start it: {PROG_NAME} {kind} --saved {args.name}")
    return EXIT_OK
