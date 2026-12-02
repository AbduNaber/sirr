"""The ``sirr`` command: one sub-command per module of this package.

``main`` dispatches; the exit codes and helpers the commands share are in
``sirr.cli.common``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence

from sirr import __version__
from sirr.cli.common import (
    EXIT_CONFIG_ERROR,
    EXIT_OK,
    EXIT_SHUTDOWN_INCOMPLETE,
    EXIT_STARTUP_ERROR,
    EXIT_USAGE,
    PROG_NAME,
    _silence_stdout,
    data_folder,
    use_package_tools,
    use_utf8_output,
)
from sirr.cli.folders import open_main
from sirr.cli.library import config_main, migrate_main, protocol_main, rules_main
from sirr.cli.run import run_main
from sirr.cli.running import status_main, stop_main
from sirr.cli.saved import saved_main
from sirr.cli.sessions import export_main, report_main, review_main, session_main
from sirr.cli.traffic import replay_main, send_main

__all__ = ["EXIT_CONFIG_ERROR", "EXIT_OK", "EXIT_SHUTDOWN_INCOMPLETE", "EXIT_STARTUP_ERROR",
           "EXIT_USAGE", "PROG_NAME", "data_folder", "main"]

# Paths in the data folder as this system writes them (protocols\\NAME\\NAME.ini on Windows).
_SEP = os.sep
OVERVIEW = f"""usage: {PROG_NAME} COMMAND [ARGUMENTS]

SIRR: Send, Inspect, Record, Replay. Receive IPv4 unicast UDP datagrams,
decode them with Kaitai Struct parsers, monitor them in the terminal and
record every one of them.

Start here:
  sirr protocol add FILE               add a .hexpat or .ksy: a protocol named after the
                                       file, with its parser and a rules file
  sirr rules edit NAME                 write NAME's rules: what to warn about
  sirr run NAME --port PORT            monitor NAME on PORT
  sirr send NAME --port PORT           test messages of NAME to PORT, without the device
  sirr report NAME                     look at what NAME recorded, in the browser

commands:
  run NAME... --port N[,M]   monitor one or more protocols on a port (or two ports)
  run --saved LAB         start every line of the saved run LAB (--save LAB on run saves one)
  status                  what listens now: port, protocols, rules, origin, since when
  stop --port N           end a run that another terminal started, as Ctrl+C would
                          (--saved LAB: the runs of a saved run; --all: every run)
  saved                   list the saved runs and sends; saved add LAB ARGS..., saved remove LAB [LINE]
  protocol add FILE       add a protocol from a Kaitai schema (.ksy) or ImHex pattern (.hexpat)
  protocol update FILE    replace a protocol's schema with a changed .ksy or .hexpat
  protocol copy NAME NEW  copy a protocol (source, settings, rules files) under a new name
  protocol delete NAME    move a protocol, with its rules files, to the trash
  protocol edit NAME      the settings NAME changes (protocols{_SEP}NAME{_SEP}NAME.ini)
  protocol list           the protocols, their parsers, rules files and recorded ports
  rules edit NAME         open NAME's rules file in your editor, checked at every save
  rules check NAME        check NAME's rules file against its schema (--table: as tables)
  rules copy NAME NEW     a new rules file NEW of NAME, a copy (--from: of another one)
  send NAME --port N      send generated messages of NAME to port N, following its rules
                          (--save LAB saves the send, send --saved LAB sends it again)
  replay NAME             send one of NAME's sessions again, to its port, with its timing
  report [NAME]           open the recordings in the browser (all of them without NAME)
  review NAME             the anomalies of one of NAME's sessions, in the terminal
  export NAME             write one of NAME's sessions as JSONL or CSV into exports{_SEP}
  session delete SESSION  move a session to the trash (.trash{_SEP} of the data folder)
  session save --port N   New session, as s in the monitor, for a run that listens
                          anywhere: keep the sessions of port N and start new ones
  session reset --port N  as r: the same, after a question the ended sessions go to the trash
  open FOLDER             open exports, recordings or protocols in the file manager
  migrate [--dry-run]     move a data folder of 0.18 or before to this layout

NAME is a protocol: its format and its rules (protocols{_SEP}NAME{_SEP}NAME.rules.ini).
The command gives the port; no file holds one. --rules OTHER selects another
rules file of the protocol (protocols{_SEP}NAME{_SEP}OTHER.rules.ini).
Where a session is expected, NAME lists the protocol's sessions on every port;
NAME@PORT lists one port's, and a session folder works too.
A saved run or send (saved{_SEP}LAB.run, saved{_SEP}LAB.send) holds command lines, one
per line; each line also works as a plain command.

Everything SIRR writes is in the data folder: protocols, settings.ini (the
display and recording settings), recordings (one folder per protocol and port,
meter@5005) and exports. It is %USERPROFILE%\\SIRR-Data on Windows, ~/SIRR-Data
elsewhere, or the folder named by the SIRR_DATA environment variable.

{PROG_NAME} COMMAND --help describes a command; {PROG_NAME} --version prints the
version; {PROG_NAME} --self-test checks the installation."""


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    use_package_tools()  # the Windows package's compiler and Java, also for python -m sirr
    use_utf8_output()  # Windows: a pipe or a file gets UTF-8, as the extension and the logs read it
    if not arguments or arguments[0] in ("-h", "--help", "help"):
        from sirr.cli.help import print_overview

        print_overview(OVERVIEW, PROG_NAME)
        return EXIT_OK
    if arguments[0] in ("-V", "--version"):
        print(f"{PROG_NAME} {__version__}")
        return EXIT_OK
    if arguments[0] == "--self-test":
        from sirr.cli.selftest import run_self_test

        print(f"{PROG_NAME} {__version__} self-test")
        return EXIT_OK if run_self_test(sys.stdout) else EXIT_STARTUP_ERROR
    commands = {"run": run_main, "protocol": protocol_main, "config": config_main, "rules": rules_main,
                "send": send_main, "replay": replay_main, "report": report_main, "review": review_main,
                "export": export_main, "session": session_main, "open": open_main, "migrate": migrate_main,
                "saved": saved_main, "status": status_main, "stop": stop_main}
    command = commands.get(arguments[0])
    if command is None:
        print(f"{PROG_NAME}: unknown command {arguments[0]!r}\n\n{OVERVIEW}", file=sys.stderr)
        return EXIT_USAGE
    from sirr.protocols.migrate import MigrationNeeded

    try:
        return command(arguments[1:])
    except MigrationNeeded as exc:
        print(f"{PROG_NAME}: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR
    except BrokenPipeError:  # output piped into a program that stopped reading (head)
        _silence_stdout()
        return EXIT_OK
