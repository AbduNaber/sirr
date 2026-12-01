# SIRR reference

The reference for developers: installing from source, how each part works, configuration, performance and limitations; the [README](../README.md) is the introduction.
## Requirements

Users of the Windows package need nothing (see [Windows user package](#windows-user-package)). From source:

- Python 3.11 or newer
- [Kaitai Struct compiler](https://kaitai.io/) 0.11 for `sirr protocol add` (requires Java; macOS: `brew install kaitai-struct-compiler`); monitoring itself does not need it

## Installation

```sh
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

### Windows user package

Users who do not develop the program get a package that needs nothing installed first (no Python, no Java, no administrator rights):

```sh
python scripts/build_user_bundle.py         # writes dist/sirr-<version>-windows-x64.zip
```

On the target, extract the zip and run `install.cmd`; afterwards `sirr` works in every new terminal. See [docs/DISTRIBUTION_CHECKLIST.md](DISTRIBUTION_CHECKLIST.md) for what to check before handing a package out.

### Offline installation

For machines without network access (for example an offline WSL or Windows PC), build a bundle on a machine with network access and copy it over, for example on a USB drive:

```sh
python scripts/build_offline_bundle.py      # writes dist/sirr-offline-<version>.zip
```

The bundle contains the committed project files, all Python dependencies as wheels, the Kaitai compiler and Java runtimes for Linux and Windows (x86-64), and installers for Linux/WSL and Windows. The target needs only Python 3.11 or newer. See [packaging/offline/README-OFFLINE.md](../packaging/offline/README-OFFLINE.md), which is included in the bundle, for the installation steps.

## The data folder

Protocols, rules, settings, recordings and exports are kept in one folder: `%USERPROFILE%\SIRR-Data` on Windows and `~/SIRR-Data` elsewhere, or the folder the environment variable `SIRR_DATA` names. It is created on first use with two demo protocols: `demo` (its rules template switched off) and `demo_with_rule` (the same format with its rules filled in), and with `settings.ini`, the display and recording settings. A protocol is its format and its rules; the command gives the port (`sirr run demo --port 5000`), and no file holds one (D-20 in [docs/DECISIONS.md](DECISIONS.md)). SIRR writes nowhere else (apart from the system's temporary folder while it compiles a schema or checks itself): no command takes an output path, and `sirr open exports|recordings|protocols` shows a folder in the file manager.

| Path | Contents |
| --- | --- |
| `protocols/<name>/` | `<name>.ksy` (and the `.hexpat` it came from, with its conversion report), `parser/` (generated), `backups/` (replaced schemas), `draft/` (an incomplete conversion), `<name>.rules.ini` and other rules files (`bench.rules.ini`, chosen with `--rules bench`), `<name>.ini` (the settings this protocol changes; `sirr protocol edit`) |
| `settings.ini` | The display and recording settings of every protocol, made with the defaults (see [Settings](#settings)) |
| `recordings/<protocol>@<port>/` | The recorded sessions of a protocol on a port (`meter@5005`); `port-<N>-unmatched/` for the datagrams no protocol reads |
| `exports/` | What `sirr export` writes (`<protocol>@<port>-<start time>.csv` or `.jsonl`) |
| `saved/<name>.run`, `saved/<name>.send` | Saved runs and sends: command lines, one per line (see [Saved runs and sends](#saved-runs-and-sends)) |
| `sent/` | What `sirr send --keep` writes |

## Commands

| Command | What it does |
| --- | --- |
| `sirr run NAME [NAME ...] --port N[,M] [--rules R] [--save LAB]` | Monitor protocol NAME on port N; several names share the port, two ports monitor each protocol on each (see [Several protocols together](#several-protocols-together)). Without `--port` nothing starts: the command, the ports NAME was recorded on and the saved runs that use it are printed. `--save LAB` also adds the arguments as a line to `saved/LAB.run` |
| `sirr run --port N` | A port without a protocol: every datagram is recorded as bytes in `port-N-unmatched` and shown as bytes, to see what arrives before the format is known; no protocol is tried or suggested (D-23) |
| `sirr run --saved LAB [--show]` | Start every line of `saved/LAB.run` in one terminal; `--show` prints the lines as commands and stops (see [Saved runs and sends](#saved-runs-and-sends)) |
| `sirr saved [add LAB [run\|send] ARGS...\|remove LAB [LINE]]` | List the saved runs and sends; add a line (checked as the command would check it) without starting it; remove a line or a file |
| `sirr status [--json]` | What listens now: port, protocol, rules file, origin (saved run and line, or ad hoc), since when, process; removes the entries of processes that no longer exist (see [Status and stop](#status-and-stop)). `--json` prints the runs, and the sends and replays that run now, as one JSON object for programs |
| `sirr stop --port N\|--saved LAB\|--all [--no-wait]` | End runs that another terminal started, exactly as Ctrl+C would; waits up to 5 s for them to end |
| `sirr session save --port N` | The terminal's `s` for a run that listens anywhere on this computer (another terminal, VS Code, the background): end the sessions of every protocol on port N and of its unmatched session at the same moment, keep them, start the next ones; prints each ended session with its messages and the next one |
| `sirr session reset --port N [--yes]` | The terminal's `r`: the same, after a question (`--yes` does not ask; without a terminal `--yes` is needed); the ended sessions go to the data folder's `.trash` |
| `sirr protocol add FILE [--name N] [--port P] [--bit-order msb\|lsb]` | Add a protocol from a `.ksy` or `.hexpat` file (see [Adding a protocol](#adding-a-protocol)); `--port` only fills in the run command printed at the end |
| `sirr protocol update FILE\|NAME [--name N] [--bit-order msb\|lsb]` | Replace a protocol's schema and parser with a changed `.ksy` or `.hexpat` (with `NAME` alone: the file it was last built from); tells which fields were added or removed and checks its rules files; a problem is printed as `file:line:column: error: …` |
| `sirr protocol copy NAME NEW` | Copy a protocol under a new name: its source (`.hexpat` or `.ksy`), its settings and every rules file, `NAME.*` renamed `NEW.*`; the parser is generated again. The original is not touched; a name that exists is refused |
| `sirr protocol delete NAME [--yes]` | Move a protocol's folder, rules files included, to the data folder's `.trash` (after asking); recordings stay |
| `sirr protocol edit NAME` | Open the settings NAME changes (`protocols/NAME/NAME.ini`) in your editor; every save is checked in the terminal |
| `sirr protocol list` | The protocols, whether their parsers are ready, their rules files and the ports they were recorded on |
| `sirr rules check NAME [--rules R] [--table [FIELD]] [--json]` | Check a rules file of the protocol against its schema; `--table` also shows each field's rules as a decision table, `--json` prints the result as JSON |
| `sirr rules edit NAME [--rules R]` | Open the rules file in your editor; every save is checked in the terminal. `--rules R` must name a rules file that exists |
| `sirr rules copy NAME NEW [--from R]` | Write `protocols/NAME/NEW.rules.ini` as a copy of `NAME.rules.ini` (or of `R.rules.ini` with `--from R`); a name that exists is refused. `--rules NEW` then selects it |
| `sirr send NAME --port N [--host H] [--rules R] [--keep] [--save LAB]` | Send generated messages of protocol NAME to port N, following its rules; `--invalid N`, `--truncate N` for warnings and decode errors (see [Synthetic test traffic](#synthetic-test-traffic)); `--keep` writes every message to `sent/`; `--save LAB` adds the arguments to `saved/LAB.send`, which `sirr send --saved LAB` sends again, all lines at the same time |
| `sirr replay NAME [--from W] [--until W]` | Send one of NAME's sessions again to the port it was recorded on, byte for byte and with its recorded timing; a running `sirr run` there records it anew with today's parser and rules |
| `sirr report [FOLDER\|NAME]` | Open the recording viewer (see [Recording viewer](#recording-viewer)) |
| `sirr review SESSION\|NAME` | The anomalies of a session in the terminal (see [Anomaly mode](#anomaly-mode)) |
| `sirr export SESSION\|NAME --jsonl\|--csv` | Write a session as JSONL or CSV into `exports/` (see [Export](#export)) |
| `sirr session delete SESSION [--yes]` | Move a session folder to the data folder's `.trash` (after asking), to `.trash/<time>-<run>-<session>/recordings/<run>/<session>/`. SESSION is the folder, or `demo@5000/20261111-090000` in the recordings (a protocol name lists its sessions to choose from, only in a terminal). A session that is recorded now is refused: stop its run first |
| `sirr migrate [--dry-run]` | Move a data folder of 0.18 or before to this layout: each config becomes a saved run (`saved/NAME.run`), rules files move next to their protocol, changed settings go to `protocols/<p>/<p>.ini`, `configs/` and `rules/` go to `.trash/`; recordings stay. Every other command stops and names it while `configs/` exists |
| `sirr config copy\|edit ...` | Gone with 0.19: prints the command to use instead (one release) |
| `sirr open exports\|recordings\|protocols` | Open that folder of the data folder in the file manager (Explorer, Finder, or the desktop's on Linux); without a desktop, print its path |
| `sirr --version`, `--help` | Version; the list of commands. `sirr COMMAND --help` describes a command |
| `sirr --self-test` | Check the installation: Python, packages, the data folder, decoding, rules, the Kaitai compiler and a UDP port; each check prints OK or FAIL |

Where a session is expected, a protocol name lists its sessions on every port to choose from, and `meter@5005` those of one port (Enter takes the newest; without a terminal, the newest is used and named). `report meter@5005` opens that session list in the viewer. `python -m sirr` works the same as `sirr`.

### Adding a protocol

```sh
sirr protocol add alpha.ksy            # a Kaitai schema
sirr protocol add alpha.hexpat         # an ImHex pattern, converted to .ksy first
sirr run alpha --port 5005
```

The Kaitai compiler checks the schema and generates its parser; nothing is installed when it rejects the schema. A rules template `protocols/alpha/alpha.rules.ini` is created when it does not exist yet. A protocol that exists already is not replaced by `add`: `sirr protocol update alpha.hexpat` replaces its schema and parser (the old schema is kept in `backups/`), leaves its rules files and recordings as they are, lists the fields added and removed, and checks every rules file of the protocol against the new schema. `sirr protocol delete alpha` lists what it will move and asks; then the protocol folder goes to `<data folder>/.trash/<time>-alpha/protocols/alpha/` (so it can be put back by hand). Recordings are never deleted: each session keeps its own copy of the parser. `--name` chooses another name than the file name; `--port` fills the port into the `sirr run` command printed at the end, nothing more.

An ImHex pattern is converted with the rules described in [ImHex pattern conversion](#imhex-pattern-conversion). When it cannot be converted completely, no parser is made: the command lists the unsupported lines and leaves a draft and its report in `protocols/<name>/draft/`. Complete the draft at its `TODO(hexpat2ksy)` markers, remove them and add the draft: `sirr protocol add <data folder>/protocols/alpha/draft/alpha.ksy`.

A protocol is what is true about a message wherever the device is: its format and its rules. It knows no port. The command gives the port: a second device of the same type is `sirr run alpha --port 5006` (or `--port 5005,5006` for both in one terminal), and recordings are kept per protocol and port (`recordings/alpha@5005/`, `recordings/alpha@5006/`). Another set of rules for a test scenario is another rules file of the protocol, `protocols/alpha/bench.rules.ini`, made with `sirr rules copy alpha bench` (a copy of `alpha.rules.ini`; `--from OTHER` copies another one), edited with `sirr rules edit alpha --rules bench` and used with `--rules bench` on `run` and `send`. Two `sirr run` commands on the same port cannot run at the same time; protocols on one port share it inside one `sirr run` (see below).

No file holds a path or a port. Adding a new version of the protocol, even one whose `meta/id` renames the generated parser, keeps it working: the parser is found in its folder at every start. Data folders of 0.18 and before (with `configs/` and `rules/`) are moved to this model by `sirr migrate` (`--dry-run` shows the changes first): each config becomes one line in `saved/<config>.run` (`<protocol> --port <port>`, plus `--rules <config>` when the config had its own rules file, which moves to `protocols/<p>/<config>.rules.ini`), the settings a config changed go to `protocols/<p>/<p>.ini` (the config named like the protocol decides; others that differ are reported), and the old folders go to `.trash/<time>-migrate/`. Old recordings (`recordings/<config>/`) stay and still open by the config's name. Until the folder is migrated every other command stops and names `sirr migrate`; afterwards `sirr run <old config name>` points to the saved run, and `config copy` and `config edit` print the command to use instead.

### Rules

The rules template lists every field of the schema with what it holds (its type and range, or its enum values), each as a commented-out rule. Remove the `;` before a rule's lines to switch it on. `sirr rules edit alpha` opens the file in the program the system opens `.ini` files with (Notepad on Windows unless you chose another one) and checks it every time it is saved, printing the result in the terminal, until you press Enter. With `VISUAL` or `EDITOR` set, that editor is used instead and the file is checked when it closes (on Linux without a desktop, nano or vi). `sirr rules check alpha` checks it without opening it. The check reports, with line numbers, fields that do not exist (with the closest names), enum values the enum does not have, limits on fields that are not numbers or that the field's type cannot hold, and `min` above `max`; for conditional rules (`when`) also condition fields, operators and values the schema does not have, `[*]` that points at another array, two rules that contradict each other for some combination of condition values (an error), and as notes or warnings: duplicate rules, combinations no rule covers and conditions that can never be true. Only errors make the check fail. `--table` prints each field's rules as a decision table, one column per condition field and one row per alternative of a condition (`or`); `--json` gives the same data as JSON. Both commands, and `protocol list`, print where the rules files are, so they can also be edited with any editor.

### Exit codes

The monitor listens until Ctrl+C, `q` in the terminal monitor, SIGTERM (for example `kill <pid>` or a service manager stopping it) or SIGHUP (the terminal was closed). All of them shut down the same way: reception stops, every datagram that is still queued is decoded, and the terminal is restored. After SIGHUP, output that went to the vanished terminal is discarded; output redirected to a file or pipe is kept. Repeated signals during shutdown are ignored so that they cannot interrupt it, and a SIGHUP ignored by the caller (for example with `nohup`) stays ignored.

| Code | Meaning |
| --- | --- |
| `0` | Stopped normally |
| `1` | Settings or command error (an unknown protocol, a settings or rules file that was not accepted) |
| `2` | Invalid command-line usage |
| `3` | Startup error (parser module cannot be loaded, invalid rules file, address cannot be bound, recording directory not writable, another program records the same protocol on the same port) |
| `4` | Shutdown timed out before queued datagrams were decoded |

### Runtime behavior

- One thread receives datagrams and puts them on a bounded queue; a worker thread decodes them. The receiver never waits for decoding: when the queue is full, new datagrams are dropped and counted as `dropped`.
- Malformed datagrams are counted as technical errors (`errors`) and never stop the application. The latest error is shown with its type and message.
- `NO DATA` is shown when no datagram arrives within `no_data_timeout_seconds`; listening continues and the latest message is kept.

### Terminal monitor

On an interactive terminal the monitor runs full screen. The header shows the receive status (`RECEIVING` or `NO DATA`), counters, packet rate, the time and source of the latest datagram and the latest technical error.

**Other message types on the port.** When a device sends several message types to one port and only one of them is monitored (`sirr run meter --port 5005`), SIRR selects the datagrams as on a shared port: meter's session holds only the datagrams meter reads to the last byte, numbered among themselves, and the other datagrams are recorded in the port's unmatched session `port-<N>-unmatched`, each with its reason (`meter: 3 bytes left`). The terminal shows it as a second run (`2`) with its latest datagram as bytes, those that changed since the datagram before in color. `NO DATA` means "no message of meter". A protocol with an ID check (`std::assert(field == value, ...)` in its pattern) also tells a broken message of meter from another type: a datagram that passes the ID checks and fails later is meter's decoding error, shown as before. Without an ID check SIRR cannot tell the two apart, so a broken meter message is in `port-<N>-unmatched` too. D-17 and D-42 in [docs/DECISIONS.md](DECISIONS.md).

A message is shown with:

- enums as `name (value)`;
- structures read from a size-limited byte range (such as bitfield bytes) with their raw bytes, in hex and binary;
- arrays with their element count; arrays longer than `array_collapse_threshold` start collapsed.

When a message cannot be decoded completely, the fields read before decoding stopped are shown, including the structures and array elements it stopped in, and the header marks the message `PARTIAL: decoding stopped at <field>` (for example `inner.list[2].leaves[0].b`). The error line names the same field. The next decoded message replaces it; changes are highlighted between decoded messages only.

Changed fields are highlighted. Every decoded message is compared with the previous one; a highlight is removed after four consecutive refresh intervals without a change. A collapsed array is highlighted when something inside it changed.

| Key | Action |
| --- | --- |
| `↑` `↓` / `k` `j` | Move the cursor |
| `Tab` / `Shift+Tab` | Jump to the next / previous array or structure (array elements included), skipping plain fields |
| `.` / `,` | Jump to the next / previous highlighted (changed) field |
| `PgUp` `PgDn`, `Home` `End` | Scroll by page, jump to start or end |
| `Space` / `Enter` | Collapse or expand the array under the cursor |
| `e` / `c` | Expand or collapse all arrays |
| `s` | Save: end the session, keep it and start the next one |
| `a` | Show the anomalies of the session saved last; `a` again goes back |
| `r` | Reset: after `y`, end the session, move it to the trash and start the next one |
| `1`–`9` | Show another run of a `sirr run a b c --port N` |
| `q` or `Ctrl+C` | Quit (`q` asks whether to keep the session) |

**Keeping a session.** After `q`, the terminal asks `Keep this session (1240 messages, 2 min)? n moves it to the trash [Y/n]`. Enter keeps it; `n` moves it, as `r` does, to the trash: the data folder's `.trash`, the same as `sirr session delete`, at `.trash/<time>-<protocol>@<port>-<session>/recordings/<protocol>@<port>/<session>/`. Retention removes the run's sessions there first when its disk limit is reached (move the `<session>` folder back into `recordings/<protocol>@<port>/` to keep it). Ctrl+C, a signal and a run without a terminal never ask: the session is kept. A session in which nothing was received is removed when it ends, without a question, and the last lines say so.

### Several protocols together

```sh
sirr run meter status weather --port 5005
sirr run meter --port 5005,5006
```

The first monitors three protocols on one port in one terminal; the second one protocol on two ports (a device of the same type on each). Every protocol named goes on every port named. In the viewer, a message's detail lists the other runs that were recording at that moment (**Same moment in**), each with its nearest message; a click opens it. **Together** (`t`) shows the session with the sessions of the other runs that overlap it: one timeline with a lane per session (click a name to hide or show its messages), one list in time order, and a chosen message beside the messages the others received within 2 seconds, each with its fields. It opens at the message selected in the session (`↑` `↓` move; "Open in its session", `t` or `Esc` leaves). Each run keeps its own parser, rules and sessions (`meter@5005`). A line at the top shows every run with its state, rate, warnings (`⚠`) and decoding errors (`✗`); `1`–`9` choose the one shown. `s` (save) and `r` (reset) end the sessions of all of them at the same moment, so their sessions cover the same time; `q` asks once for all of them. They start together or not at all: a port another program holds stops the command with the reason. Without a terminal, each status line starts with the run's name.

### Status and stop

Each `sirr run` process keeps one small file per run in `<data folder>/.running/` (`meter@5005.json`: process id, protocol, port, rules file, the saved file and line it came from or "ad hoc", start time, command) and removes it when the run ends, however it ends. `sirr status` lists them and removes the files of processes that do not exist any more, so a crashed process is not listed. `sirr stop --port 5005` writes a stop request next to the file; the process reads it within half a second and ends that port's runs exactly as Ctrl+C would (the session is kept and closed properly, the port is free again); `--saved lab` ends the runs the saved run started, `--all` every run. Nothing is sent to the process, so this works the same on Windows, macOS and Linux. A process with two ports keeps the other port when one is stopped, and ends with its last run; the terminal keeps showing a stopped run with its last state. `sirr stop` waits up to 5 s for the runs to end (`--no-wait` returns at once) and says what it asked to stop; a port that nothing listens on is a message, not an error. To add a protocol to a port that listens, stop it and start again with the new list: a new session (D-22 in [docs/DECISIONS.md](DECISIONS.md)). `sirr session save --port 5005` and `sirr session reset --port 5005` work the same way: a request file (`meter@5005.<id>.session`) that the process takes within half a second, once; it switches the sessions of the port as `s` or `r` does, without a pause in reception, and writes its answer (`meter@5005.<id>.answer`), which the command waits for (up to 12 s). The control API has them as `/api/session-save` and `/api/session-reset`.

### Saved runs and sends

A lab with several ports is typed again every day; `--save NAME` keeps the command. `sirr run meter status --port 5005 --save lab` starts as usual and adds the line `meter status --port 5005` to `<data folder>/saved/lab.run`; `sirr run --saved lab` starts every line of the file in one terminal (`1`–`9` choose the run shown), and `sirr run --saved lab --show` prints the lines as commands and does nothing else. `sirr send meter --port 6000 --host 203.0.113.7 --save bench` and `sirr send --saved bench` do the same for sends: all lines send at the same time, each with its own target, rate and count, and the send ends when every line has ended, or on Ctrl+C, which ends all lines (it prints one start line and one total line for each line). A line that fails while it sends (for example a host it cannot send to) is reported and the other lines go on; the exit code is then not 0. `sirr saved` lists the files with their lines; `sirr saved add lab meter --port 5009` adds a line without starting anything (`sirr saved add bench send meter --port 6000` for a new send; an existing name keeps its kind), checked exactly as the command would check it; `sirr saved remove lab 2` removes a line, `sirr saved remove lab` the file. One name space: a name is a run or a send, not both. A saved file holds command lines, never keys: every line also works as a plain command, and a new need is first a flag. Lines are split with `shlex.split` and written with `shlex.join`; no word may hold a space or a path. A line that does not split, or whose protocol or rules file does not exist, stops the start and names the file and line. A session started from a saved line records it in `session.json` (`saved: {"file": "lab.run", "line": 1}`). `--saved` starts all lines in one process, so Ctrl+C or `sirr stop --saved lab` ends them together. Design: D-21 and D-28 in [docs/DECISIONS.md](DECISIONS.md).

**One port, several message types.** Protocols on the same port share it: `sirr run meter status --port 5005` opens the port one time and gives each datagram to the protocol that reads it without an error and to its last byte; a protocol with an ID check (`std::assert(field == value, ...)` in its pattern, shown by `sirr protocol add` as *Recognized by*) wins over one without; a datagram that passes a protocol's ID checks and fails later is that protocol's decoding error; if several are left, SIRR does not guess: the datagram goes to none of them and is kept with the unmatched ones as `Ambiguous`. Datagrams that no protocol reads are recorded in the extra session `port-<N>-unmatched` with the reason of each protocol. Before it starts, SIRR checks small, medium and large sample messages of each protocol and refuses two protocols that it cannot tell apart; two protocols without an ID check whose sizes can be equal give a note. The selection is cheap when SIRR can rule a protocol out without reading the whole datagram: a protocol whose messages have one fixed size is not decoded for a datagram of another size, and an ID check near the start of a message stops the decoding of other types at once. Protocols of the same or of a variable size without an ID check are each read to the end for each datagram. Design decisions: [docs/DECISIONS.md](DECISIONS.md).

`Tab` and `.` wrap around at the end. A change inside a collapsed array highlights the array, and `.` stops on it without expanding it; without any highlighted field, `.` only shows a notice. `n` and `N` are the next and the previous anomaly wherever there are anomalies (the anomaly mode below, VS Code, the viewer); the live view leaves them free. One table lists the keys of the terminal, VS Code and the viewer: [docs/KEYS.md](KEYS.md). The cursor and expanded arrays are kept by field path while new messages arrive; when the field under the cursor disappears, for example because an array got shorter, the cursor moves to its nearest parent.

When stdin or stdout is not a terminal (for example when output is redirected), plain status lines are printed instead.

### Anomaly mode

`s` (save) ends the current session, keeps it and starts the next one at once, without pausing reception or recording: every datagram received before `s` is recorded in the ended session, every later one in the new session, none lost or recorded twice. `r` (reset) does the same after `y` to its question, and moves the ended session to the trash of the data folder (`.trash`, D-39). A run in the background, or a live tab of VS Code, does the same with `sirr session save --port N` and `sirr session reset --port N`. The counters on screen then count the new session. (Datagrams dropped near the moment of the switch may be counted in either session; recorded messages are always exact.)

`a` then shows the anomalies of the saved session: rule warnings, decoding errors and dropped datagrams (or records), in time order. For a message, its fields appear in the field tree, with its warnings, with the fields read before a decoding error stopped, and with the fields changed since the previous decoded message highlighted; the header names the data file and byte range it was read from. The header also keeps showing the running session, which goes on recording meanwhile.

| Key | Action |
| --- | --- |
| `n` / `N` | Next / previous anomaly |
| `↑` `↓`, `Tab`, `.` / `,`, `PgUp` `PgDn`, `Home` `End`, `Space`, `e` / `c` | Move in the field tree, as in the live view |
| `a` or `q` | Back to the live view |
| `o` | Open the session in the recording viewer |
| `s`, `r` | Ignored, so that a second press does not end the new session |

`sirr review SESSION` opens the same mode for any recorded session (a session folder, or a protocol name to choose one of its sessions); there `q` quits. It reads only the session folder, so it also works for sessions copied from another machine, and for sessions that were not shut down properly.

### Sessions and recording

Recording is always on. Every run of the program is a **session** with its own directory. The format is described in [docs/RECORDING_FORMAT.md](RECORDING_FORMAT.md); its principle: **every datagram is stored as received**, and everything else is either written once at receive time (rule warnings, decoding errors) or derived from the datagrams and rebuilt when missing.

```
<data folder>/recordings/<protocol>@<port>/<start time>/      (meter@5005; before 0.19: <config name>/)
    0001.raw                  the datagrams: payload, receive time, source, status
    0001.idx                  index of 0001.raw: where each message is
    0001.anomalies.jsonl      rule warnings and decoding errors of the messages in 0001.raw
    0001.changes.jsonl        the decoded fields of each message, as changes (derived)
    0002.raw, ...             the next group of files
    parser/                   a copy of the parser used, so the session can be decoded later
    events.jsonl              events without a message: dropped datagrams and records
    session.json              start, end, protocol, port, command, parser, rules, counters
```

`<protocol>@<port>` names the run, so the same protocol on two ports, and two protocols on one port, keep their recordings apart in the data folder's `recordings/`. `port-<N>-unmatched/` holds the datagrams of port N that no protocol took (D-17) and, for `sirr run --port N` without a protocol, every datagram of the port (D-23); its `session.json` has `protocol` null and `unmatched_port`. `<start time>` is the local start time `YYYYMMDD-HHMMSS`, with `-2`, `-3`... for sessions started in the same second. The startup output and the last line on exit name the session directory; `sirr open recordings` shows the folder.

Every datagram accepted for processing is recorded, whether it decoded or not. Datagrams dropped because the processing queue was full have no record; `events.jsonl` notes them with their time and count (`"event": "datagrams_dropped"`), as it does records dropped because the recording queue was full (`"records_dropped"`).

`session.json` is written at the start, every 10 seconds and at the end: `start`, `end` (null while running; a session whose `end` stays null was not shut down properly, for example after a power loss), `protocol`, `port`, `rules_file` (file name), `command` (the command line that started the run), `saved` (the saved file and line the run came from, `{"file": "lab.run", "line": 1}`, or null for an ad hoc run; sessions of 0.18 and before have `config_name` and `config_path` instead), `parser_module` (file name), `parser_class`, `parser_copy` (the copied module and its hash), `rules` (the rules in effect: `field`, `expected`, `min`, `max`, `never_decreases`; a conditional rule also has `id`, `label`, `when` and `condition`, the parsed condition as a tree; drawn on the viewer's charts), `counters` (`received`, `decoded`, `errors`, `unmatched`, `dropped`, `warned`, `recorded`, `recording_dropped`, `recording_failed`, `anomalies_failed`: recorded messages whose warnings or error could not be written to the anomaly file, so that only their status is known), `data_files_removed` and `format_version` (2).

**Size.** A message takes its payload plus 24 bytes in `.raw`, 32 bytes in `.idx`, and in `.changes.jsonl` only the fields that changed since the previous message. Fields that rarely change cost almost nothing.

**After a crash or power loss.** A session that was not shut down properly keeps `"end": null`; its last index entries, the end of its last data file and its last change file may be missing or cut off. The next start of the same protocol on the same port repairs it: it cuts a partial last frame or index entry, indexes the frames after the last index entry, completes the change files, recomputes the counters and adds `"recovered"` to `session.json` (the end stays null). The startup output names repaired sessions. Readers do not depend on this: they read past the end of an index and complete a change file themselves.

**Several programs at once.** Programs on different ports run at the same time. Only one program records a protocol on a port: a second one stops with a startup error naming the first. An operating-system lock on `<protocol>@<port>/.lock` enforces this and is released when a program ends, however it ends.

**Confidentiality.** Session directories contain the received payloads, the decoded field names and values and a copy of the parser, i.e. information about the protocol. Treat them like the protocol definition itself.

A dedicated writer thread with its own bounded queue (`queue_capacity`) does the writing, so disk speed never blocks reception or the terminal. When that queue is full, records are dropped and counted.

**Durability.** Datagrams are written in batches, and each batch is synchronized to the storage device (`fsync`; on macOS `F_FULLFSYNC`, which also flushes the drive's write cache), with its warnings and errors, before its messages are counted as `Written` and indexed. A new file's directory entry is synchronized as well. A message counted as written therefore survives a crash or power loss. Messages still waiting in memory are written on every regular shutdown (Ctrl+C, `q`, SIGTERM, SIGHUP), but are lost if the process is killed (SIGKILL) or the machine loses power. If writing or synchronizing fails (for example a full disk), the affected messages are counted as `Failed`, the error is shown in the terminal, and recording continues in a new file.

**Files and retention.** A group of files (`NNNN.raw`, `.idx`, `.anomalies.jsonl`, `.changes.jsonl`) rotates before it exceeds `max_file_size_mb` together, and is never overwritten. All sessions of one protocol on one port together are kept within `max_total_size_mb` (default 10 GB): when a group is started, whole sessions are removed and counted as `Removed`: first the run's sessions in the data folder's `.trash` (oldest first), then those in a `<protocol>@<port>/.trash/` of an older version, then the oldest recorded sessions. The running session is never removed; only when it alone exceeds the limit, its own oldest groups are (their number is `data_files_removed` in `session.json`). A program never touches the sessions of other runs (in the trash neither), so N runs may use N times the limit. Other files and directories are never removed. `max_total_size_mb = 0` disables the limit.

Sessions recorded by versions before 0.7 (JSONL data files) cannot be read by this version; the viewer says so. They still count for the size limit, and the oldest are removed like any other session when room is needed.

### Export

`sirr export SESSION --jsonl|--csv` writes a session, or part of it, for other tools. Messages are decoded from their datagrams with the session's parser copy, so the session's own protocol version is used. The file goes into the data folder's `exports/` folder, named after the session (`demo@5000-20261111-090000.jsonl`; a second export of the same session gets `-2`, `-3`...): a file is never replaced, and no command takes an output path. `sirr open exports` shows the folder.

```sh
sirr export demo --jsonl                                             # choose one of the sessions of the demo protocol
sirr export demo --csv --fields header.sequence,status.mode
sirr export <data folder>/recordings/demo@5000/20261111-090000 --jsonl --from 09:10 --to 09:15 --only-anomalies
sirr open exports
```

`--from` / `--to` take a message number (`#120`) or a time (`HH:MM[:SS]` on the session's first day, or ISO 8601). A JSONL line is one message:

```json
{"timestamp": "2026-11-04T03:17:42.560368+00:00", "source_ip": "127.0.0.1", "source_port": 49932,
 "payload_size": 48, "payload_hex": "0x44 0x4d 0x02 ...", "decode_status": "decoded", "root_type": "DemoProtocol",
 "fields": {"header": {"version": 2, "message_type": {"name": "telemetry", "value": 1}, "...": "..."},
            "status": {"mode": {"name": "running", "value": 2}, "active": true, "_raw": "55"}, "...": "..."},
 "warnings": [{"field": "samples[1].value", "message": "-401: below minimum -400"}]}
{"timestamp": "...", "payload_size": 12, "payload_hex": "0x44 0x4d 0x02 0x01 0x00 0x00 0x00 0x32 0x00 0x00 0x01 0x8b",
 "decode_status": "error", "root_type": "DemoProtocol",
 "partial_fields": {"header": {"magic": "444d", "version": 2, "...": "...", "sequence": 50}},
 "error": {"kind": "EndOfStreamError", "message": "requested 8 bytes, but only 4 bytes available", "offset": 12,
           "schema_path": null, "field_path": "header.timestamp_ms"}}
```

(Wrapped here; each message is one line.)

- `payload_hex` is always the original datagram, each byte written as `0x..`.
- `warnings` are those recorded with the message (the rules in effect then).
- A failed message has `partial_fields` with the fields read before decoding stopped at `error.field_path`, when any were read.
- Enums are `{"name", "value"}`; byte fields and `_raw` (raw bytes of a size-limited structure, such as a bitfield byte) are hex strings. `_raw` cannot collide with a field, as Kaitai field names cannot start with `_`.
- NaN and infinite floats are written as the strings `"NaN"`, `"Infinity"` and `"-Infinity"`.

For example, `jq 'select(.decode_status == "error") | .error.kind' <data folder>/exports/demo@5000-20261111-090000.jsonl` lists the decoding failures. CSV has one row per message with the message number, time, status and the chosen fields (`[*]` paths give a JSON list per cell).

### Recording viewer

`sirr report [NAME|FOLDER]` opens the recording viewer in Chrome or Edge for a protocol (`meter`, all its ports), `meter@5005` (the list of its sessions), a session folder or a recording folder; without an argument all recordings of the data folder are listed. `--no-browser` only prints the address. The program serves the viewer and answers its questions on 127.0.0.1 only, so other computers cannot reach it; the address carries a random token for this run, so other users of the same computer cannot read the recordings either. It serves until Ctrl+C. The viewer loads nothing from the internet. In the anomaly mode, `o` opens it for the ended session (served by the running program).

- **Monitor and Send.** The **Monitor** button (`M`) opens a screen on the control API: what listens (Stop, Save… as a saved run, a click opens the live session), the saved runs (▶ / ■ per file and per line, ✕, add a line; with one saved run only its ports are shown), recent runs (▶), "listen on a port…" (with or without a protocol), a Send form (Start sending, Save to…, saved sends, Stop sending) and the protocols. Every action shows the command line the program ran; an error is the command's own message. D-25 in [docs/DECISIONS.md](DECISIONS.md).
- **The server also starts and stops runs.** The viewer's server is the control plane of every UI (D-30): `POST /api/start`, `/api/stop`, `/api/send`, `/api/saved-add` and `/api/saved-remove` do what the commands of the same name do and answer with the command line they stand for; `GET /api/protocols`, `/api/saved` and `/api/running` list what there is. A start spawns one detached `sirr run` (or `sirr send`) process whose output goes to `.running/<name>.log`. Everything stays on 127.0.0.1 and needs the run's token, in the address or in the JSON body. `GET /api/sends` lists the sends that run now, those the server started and those started in a terminal (`started_here`), each with `sent`, `rate`, `count`, `left`, `last` and, for a saved send, each line (`saved.lines`: its target, `sent`, `count`, `rate`, `left` and `state`, sending, ended or failed); the totals are the sums. `sirr report --serve` prints one JSON line with the address, the port and the token, opens no browser and stops when its standard input closes: for a program that starts the server.
- **Live sessions.** A session that `sirr run` is recording now is marked ● in the listings and shown as *running*: the viewer asks the program for its summary every second and, when messages arrived, reads the index again and shows them; **Follow** (on while running) selects the newest message, choosing another one pauses (the button then counts the new messages; a click follows again). The open chart, What changes and Together follow the growing session. When the session ends it becomes an ordinary one. The top bar shows what listens on this computer (`SIRR ● lab: 5005, 5006 · ad hoc: 5009`, from `.running/` every 2 s; "nothing listens" when nothing does). D-30 in [docs/DECISIONS.md](DECISIONS.md).
- **Folders.** The recording directory lists the runs (`meter@5005`); a run's folder lists its sessions with start, duration, messages, warnings, errors, dropped datagrams, size, state and parser. A session is marked as ended properly, not shut down properly, or still recording (its `session.json` changed in the last 30 seconds).
- **A session.** The top bar holds only SIRR, the path (recordings / run / session) and the buttons; the status bar at the bottom gives the session's state, the number of messages, the date and the time zone of all times shown, and the parser. A timeline of the whole session with warnings, errors and dropped datagrams marked and round times labeled (click to go there); a list of all messages with their time of day (`↑` `↓`, `PgUp` `PgDn`, `Home` `End`, `n` / `N` for the next / previous anomaly); **All** / **Anomalies** (`a`); a button per kind (Warnings, Errors, Dropped, each with its count, and **Unmatched** in sessions of 0.16.0 that hold messages of another type, switched off at first): a kind switched off hides its messages from the list, the timeline and `n` / `N` (an opened message still shows its warnings or error); **Go to** (`g`) a message number (`#1200`) or a time (`12:31:05`), switching a hidden kind back on when the message is of that kind. The status bar shows the selected message, how many are in the list and the kinds hidden. The selected message, decoded by the program: time, source, size, the data file and frame it was read from, its warnings or decoding error, its fields with those changed since the previous decoded message highlighted and their previous value next to them (only the branches with a change, a warning or the decoding error start open; "Expand all" opens the rest; "find a field" marks the fields whose path contains a text and opens their branches; each field can be charted or its value or path copied), and its bytes as a hex dump with the position where decoding stopped marked (closed until opened; `p`). The dump's copy buttons copy the bytes selected in it, or all of them, as a hex stream, a hex and ASCII dump, a hex dump, a C array or an escaped string. `?` lists the keyboard shortcuts (`g` go to, `f` choose a field, `/` find a field, `e` / `c` expand or collapse all, `d` changes as anomalies). The keys work everywhere except while typing in a text box. ◐ switches between the dark and the light theme.
- **Fields and their changes.** **Field** (`f`) opens a list of every field and structure of the session (structures in bold with their number of fields, their members indented below them); typing narrows it to the paths that contain every word typed, the arrow keys move and Enter chooses. For a path with an array, a second list chooses all elements (`[*]`) or one (`[0]`, `[1]`, …). Choosing a field or structure (or `chart` next to a field of the selected message) charts it over the whole session and summarizes its changes: in how many messages it changed compared with the previous decoded message, the first and last change, the most frequent changes (`idle (0) → running (2)`), and for a structure how often each field inside it changed (click one to choose it). An array counts as changed when an element or its length changes. Next to it, every change: time, message and old and new values; click one to select that message. With **As anomalies** (`d`) on, the messages in which the chosen field changed are anomalies too: marked on the timeline and in the list, kept by **Anomalies** and visited by `n` / `N`; the Changes button beside the kinds switches it off again.
- **What changes.** **What changes** (`w`) lists every field of the session by the number of messages in which it changed (against the previous decoded message), with the share of messages, the first and last change and a small chart of when; **Least first** reverses the order, fields that never change are listed only on request, and **Group [*]** counts an array's elements together. A drag on the timeline limits it to that range (a click still chooses a message). It is a tab of the field panel: a click on a field opens the **Field** tab with its chart, and the **What changes** tab (or `w`) returns to the list as it was. The detail's tree shows each field's count (×N, a structure as its most changing field), and **Hide unchanging** (on by default) hides the fields that never change, except warned or chosen ones. The program counts from the change files.
- **Field charts.** A path such as `samples[*].value` takes every element of an array; `samples[0].value` takes one. The kind of chart follows from the recorded values: many distinct numbers make a band of the minimum and maximum of each time slice with the mean as a line; enums, booleans, strings and numbers with at most 12 distinct values make one lane per value showing when it occurred. Limits of the rules file are drawn as lines, and values the program warned about are red. A field with conditional rules gets no limit lines: whether a value broke such a rule depends on the other fields of its message, so the summary lists its rules with their conditions (`rule: max 5 when pump.mode == OFF`) and only the warnings the monitor recorded are red. A strip below marks when the field changed; a structure gets one lane per field inside it marking when that field changed (the 12 fields that changed most; the rest share a lane). Hover shows a slice's values; click selects the message at that time. The program computes a chart from the change files, not from every message, so it takes under a second even for a 30-minute session. Messages that failed to decode count as messages but contribute no values.
- **Layout.** At 1400 pixels wide and more, the message list, the detail and the change panel stand side by side; narrower, the change panel goes below the detail, and below 1000 pixels the message list goes above both. Drag the dividers between the panes to resize them (double-click one to restore its size; arrow keys move a focused divider); **Chart only** hides the change summary and list, giving the chart the whole panel. The browser keeps the sizes for the next time.

A session is decoded with its own parser copy, so it opens as it was recorded even after the protocol changed. Messages may lack conditional fields; that is not an error.

### VS Code

The extension in [vscode/](../vscode/README.md) puts the same control plane into the VS Code activity bar: the **Monitor** (what listens and the saved runs), **Send**, **Recordings** and **Protocols** views, a status bar item with what listens, and an Output channel that shows the command line of every button pressed. Its UI is VS Code's own (D-33, D-34): a running port or a recorded session opens in a session tab (the messages with what changed, Rule hits, the selected message), field charts are in the **SIRR: Field** panel view, Together opens its own tab, and a rules file gets Problems, hover, completion, a Quick Fix and the warnings of each rule. A protocol dragged onto Monitor asks only the port; Send opens its form at once. It starts `sirr report --serve` with the Python of the `sirr.python` setting and ends it with VS Code; its version must agree with SIRR's in the first two numbers. Plain JavaScript, no Node needed (D-31 in [docs/DECISIONS.md](DECISIONS.md)). `python tools/build_vsix.py` packs it into `dist/sirr-<version>.vsix` with Python alone, and [docs/VSCODE-INSTALL.md](VSCODE-INSTALL.md) is the offline install guide (`code --install-extension sirr-<version>.vsix`, then the `sirr.python` setting).

### Expected-value rules

A protocol's rules file (`protocols/<name>/<name>.rules.ini`, made as a template by `protocol add`; see [Rules](#rules)) defines expected values; [rules.example.ini](../rules.example.ini) shows the syntax for the demo protocol. Each section is one rule named after a field path (`header.version`, `samples[*].value`) with `expected = a, b, ...`, `min` / `max` and/or `never_decreases = true` (the value must not be smaller than in the previous decoded message; equal is fine). An unexpected value produces a warning; it never turns a successful decode into an error. Warnings are shown next to the field in the terminal, counted in the header (`Warnings` = messages with at least one warning) and recorded with the message. Rules for fields absent from a message are skipped (conditional fields may legitimately be missing); rules whose field has not been found in any decoded message so far — usually a mistyped path — are listed in the monitor as information until they match.

A rule can apply only to some messages: `when` holds a condition, and a label after `#` in the section name lets one field have several rules (its rule ID is then `status.flag#ok`):

```ini
[status.flag #ok]
when = status.state == OK
expected = true

[status.flag #not-ok]
when = status.state != OK
expected = false

[pump.level #off]
when = pump.mode in (OFF, SERVICE) and
       pump.source != BATTERY
max = 5
```

A condition compares a field with fixed values: `==`, `!=`, `<`, `<=`, `>`, `>=` (numbers; an enum uses its number), `in (A, B)` and `not in (A, B)`, joined with `and`, `or`, `not` and brackets. Values are enum names or numbers, numbers (decimal, `0x` hex, decimal fractions) and `true`/`false`; a field is never compared with another field, and there is no arithmetic. `[*]` in a condition is the same array element as in the section name (`[items[*].value #on]` with `when = items[*].enabled == true`); a value may continue on indented lines. Every rule whose condition holds is checked, in any order; when no rule of a field applies, the field is not checked in that message. A rule whose condition names a field the message does not have (an optional field) is skipped. There is no `otherwise`: write the other case as a condition of its own (`not in`, `!=`). With `never_decreases`, the value is compared with the last message in which the condition held. A warning names the condition: `pump.level: 7: above maximum 5 (when pump.mode in (OFF, SERVICE) and pump.source != BATTERY)`. Conditions are compiled once when the rules are read; testing one takes well under a microsecond or two (D-14, D-15 in [docs/DECISIONS.md](DECISIONS.md)).

### Synthetic test traffic

`sirr send NAME --port N` makes up messages from the protocol's `.ksy` schema and sends them to port N (`--host` for another computer; `--keep` also writes every message to `sent/NAME@N/<time>/`); a `.hexpat` protocol uses the schema it was converted to. Every value follows NAME's rules (`--rules R` for another rules file of the protocol) (`expected`, `min`/`max`, `never_decreases`, and conditional rules); fields used as array or byte sizes stay small (`--max-count`, default 3), `switch-on` selectors take their case values, and `valid` conditions hold. Each message is decoded and checked against the rules before it is sent, so the lines `send` prints are the warnings the monitor will show.

With conditional rules (`when`), each message is solved as a whole before it is written, because a condition may name a field that comes later in the message. A first pass sets the message's skeleton (array sizes, switch cases, optional fields); then every field gets its value at once, from the rules, the schema's `valid` values and `--set`; a second pass writes exactly that. The cases are taken in turn: every alternative (`or`) of every condition is made true in a message regularly, as `--invalid` takes the rules in turn. A case no message can make true (for example a value `valid` or `--set` excludes) is reported once at start (`note: [level #off] when mode == off is never sent: ...`) and left out. `send` never sends a message that should follow the rules but would get a warning: it makes the message again, and when no message can follow the rules at all it stops at start and says which rules do not fit together. A `valid` key that compares with another field is checked by the schema after the values are chosen, so such a field should not be used in a `when` condition.

```sh
sirr send alpha --port 5005                       # follows protocols/alpha/alpha.rules.ini
sirr send alpha --port 5005 --invalid 10 --truncate 25   # every 10th breaks one rule, every 25th is cut short
sirr send gamma.ksy --port 5007                   # a file that was not added: no rules
```

`--invalid N` breaks one rule in every Nth message, rule after rule: a value outside `expected`, just past `min` or `max`, or below the previous value for `never_decreases`. `--truncate N` cuts every Nth message at a random byte (a decode error). `--set FIELD=VALUE` (repeatable; numbers, enum names, `true`/`false`, text) fixes a field and wins over the rules and over `--invalid`. Values are steady, as a device sends them: each field starts from its value in the message before and keeps it unless a rule that applies now refuses it; `never_decreases` fields count up by one, numbers with `min`/`max` move by small steps now and then, other numbers, enums, booleans, texts and array sizes change rarely, and each case of the conditional rules lasts 20 messages, so the terminal highlights only what really changed. `--wild` gives a new random value to every field in every message instead (to test a parser). `--seed N` repeats the same messages; `--rate` and `--count` set the pace and the number. `--keep` also writes every message to `SIRR-Data/sent/NAME@PORT/<time>/` as `sample-NNNNNN.bin` with its values in `sample-NNNNNN.json`, e.g. to open in ImHex.

The generator refuses what it cannot write and names the field: `repeat: until`, `process`, positioned instances, type parameters, `? :` expressions, a switching byte order. A `.hexpat` file given directly is generated by the pattern sampler (`--bit-order` as when it was added).

For development, `python scripts/udp_test_sender.py --port 5000` sends demo messages with changing field values (`--invalid-every N`, `--count N`).

## Settings

`<data folder>/settings.ini` holds the display and recording settings of every protocol; SIRR makes it with the defaults. A protocol changes a setting in `protocols/<name>/<name>.ini` (`sirr protocol edit NAME` makes the file with every setting commented out and checks it at every save). Both are standard INI files; unknown sections or keys are rejected so that typos are not silently ignored, and the keys of the configs of 0.18 and before (`port`, `protocol`, `parser_module`, `directory`, `[rules] file`) are refused with a message that says where that thing lives now. No setting is a port or a path (D-19, D-20 in [docs/DECISIONS.md](DECISIONS.md)).

| Section | Key | Type | Default | Notes |
| --- | --- | --- | --- | --- |
| `network` | `bind_ip` | IPv4 address | `0.0.0.0` | Multicast addresses are rejected; protocols on one port must listen on the same address |
| `processing` | `queue_capacity` | integer | `1024` | Datagrams waiting for decoding; must be > 0 |
| `monitor` | `refresh_rate_hz` | number | `25` | Must be > 0 |
| `monitor` | `no_data_timeout_seconds` | number | `5` | Must be > 0 |
| `monitor` | `array_collapse_threshold` | integer | `16` | Longer arrays start collapsed; must be > 0 |
| `recording` | `max_file_size_mb` | integer | `100` | Rotate before a group of recording files exceeds this size; must be > 0. Sessions go to `recordings/<protocol>@<port>/`; recording is always on |
| `recording` | `max_total_size_mb` | integer | `10240` | Limit for all sessions of one protocol on one port; oldest sessions are removed; `0` = unlimited, otherwise ≥ `max_file_size_mb` |
| `recording` | `queue_capacity` | integer | `4096` | Records waiting to be written; must be > 0 |

The port's unmatched session (`port-<N>-unmatched`) takes the settings of the first protocol named for that port (D-26). The rules file of a run is `protocols/<name>/<name>.rules.ini` when it exists, or the one `--rules` names (with no rules file, nothing is checked).

## Binary schemas in the repository (development)

Payloads are decoded only by Python parsers generated from Kaitai Struct `.ksy` schemas. Generated files must never be edited manually.

Users add protocols with `sirr protocol add`, which keeps everything in the data folder. This section is only about the repository's own `schemas/` folder: the demo schemas the tests use, and the standalone converter (`python -m hexpat2ksy`) that developers can still run on its own (a developer tool only: D-41 in [docs/DECISIONS.md](DECISIONS.md)).

| Path | Purpose | In git |
| --- | --- | --- |
| `schemas/demo/demo_protocol.ksy` | Synthetic demo schema used by tests; a copy with its parser is packaged in `src/sirr/demo/` and installed into new data folders (a test keeps them equal) | yes |
| `schemas/demo/nested_bitfields.hexpat`, `.ksy` | Synthetic ImHex pattern of nested bitfields and its converted schema, used by tests | yes |
| `schemas/demo/generated/` | Parsers generated from the demo schemas | yes |
| `schemas/protocol.ksy` | Active protocol schema | no (`.gitignore`) |
| `schemas/<name>.ksy` | Further active schemas (`python -m hexpat2ksy activate --name`) | no (`.gitignore`) |
| `schemas/generated/` | Parsers generated from the active schemas (`<name>/` for named ones) | no (`.gitignore`) |
| `schemas/drafts/` | Drafts and reports from `python -m hexpat2ksy convert` | no (`.gitignore`) |
| `schemas/backups/` | Previous active schemas kept by `python -m hexpat2ksy activate` (`protocol-<time>.ksy`, `<name>-<time>.ksy`) | no (`.gitignore`) |
| `schemas/*.hexpat` | ImHex patterns | no (`.gitignore`) |

Regenerate a parser after changing a schema:

```sh
python scripts/generate_parser.py schemas/demo/demo_protocol.ksy
python scripts/generate_parser.py schemas/protocol.ksy
```

The output file is named after the schema's `meta/id`. A test fails if a committed demo parser is out of date with its schema (skipped when the compiler is not installed).

Decoded messages are normalized into generic structures (`NormalizedStruct`, `EnumValue`, lists and scalars) without any protocol-specific code. Technical decoding errors are returned as `TechnicalError` values and never raised.

## ImHex pattern conversion

`sirr protocol add` converts ImHex patterns (`.hexpat`) into Kaitai schemas with the `hexpat2ksy` package. It converts the declarative subset of the pattern language and reports everything else; see [docs/IMHEX_FEASIBILITY.md](IMHEX_FEASIBILITY.md) for the mapping. The monitor never uses the converter while monitoring. The conversion report (`protocols/<name>/<name>.report.md`, or `draft/` when incomplete) lists every finding with its line and column:

- *unsupported* — not converted; the draft has a `TODO(hexpat2ksy)` comment at that position and the conversion is *incomplete*: no parser is made;
- *review* — converted under an assumption (for example the bit order or the byte order) that should be checked;
- *ignored* — no effect on the binary layout (colors, formatting, descriptions).

The report also lists renamed identifiers (Kaitai uses lower snake case) and the result of a Kaitai compiler check.

Bitfield members are assumed to start at the most significant bit (`--bit-order msb`, the default). Use `--bit-order lsb` if ImHex shows the pattern's bitfields the other way round; the bit-order check in the feasibility document shows how to find out.

For development, the converter also runs alone: `python -m hexpat2ksy convert FILE.hexpat` writes a draft and its report to `schemas/drafts/`, and `python -m hexpat2ksy activate` installs a reviewed draft as `schemas/protocol.ksy`. The monitor itself reads only the data folder; to monitor with such a schema, add it with `sirr protocol add`.

## Performance

The expected traffic is a few hundred datagrams per second, with payloads up to a few kilobytes. `python scripts/benchmark.py` measures the capacity on the current machine with synthetic messages. On the development machine (Apple silicon, macOS, SSD):

| Stage | Capacity |
| --- | --- |
| Decoding, normalization, rules and change tracking | about 1,800 flat messages/s; about 640 messages/s of about 1 KB with about 1,200 nested fields each |
| Recording (datagrams, index, warnings, change files), synchronized to disk | about 3,500 flat messages/s; about 1,250 nested messages/s |
| Terminal frame with every array expanded | about 4 ms (refresh interval: 40 ms) |

A recorded session of 30 minutes at 10 messages a second (18,000 synthetic messages of 1,042 bytes with 360 fields each; `python scripts/benchmark_viewer.py --messages 18000`):

| | |
| --- | --- |
| Size on disk | 20.6 MB (1,146 B per message: 1,066 B datagram with its header, 32 B index, 48 B changes) |
| Field list of the viewer | 0.04 s |
| Chart of one field over the session | 0.08 s |
| One decoded message | under 0.01 s |

Recording format 1 (before 0.7.0) stored every decoded field of every message, about 26 times the payload, and read every record for a field list or a chart.

The test suite checks sustained traffic at the expected rate with recording and rules enabled (no drops, processing queue stays nearly empty) and requires at least 3× headroom for processing and recording.

`python scripts/benchmark_live.py` measures what a live tab asks of `sirr report` while a session is recorded: each request by session length, with a warning on every message, by message size, with several live tabs open together, and with many sessions in a folder (`--quick` for small sizes). `tests/test_live_performance.py` holds the budgets for these requests.

## Limitations

- **Datagrams dropped by the operating system are not visible.** When the socket's receive buffer overflows before the monitor reads a datagram, the kernel discards it and none of the counters include it. At the expected traffic this does not happen; the monitor's own drops (full processing or recording queue) are counted.
- Enum values missing from the schema's enum are shown as plain numbers.
- Records waiting in memory are written on every regular shutdown, but are lost if the process is killed with SIGKILL or the machine loses power. Records counted as written are on disk.
- 64-bit integers larger than 2^53 can lose precision in JSON tools that use floating-point numbers.
- Source IP filtering is not implemented (not yet specified).
- Tested on macOS with Python 3.11 and 3.13, and on Ubuntu 24.04 (continuous integration). The code avoids POSIX-only behavior on Windows (keyboard input, signals, directory synchronization), and the Windows package is built and its parts are tested on macOS, but neither has been run on Windows by the tests; [docs/DISTRIBUTION_CHECKLIST.md](DISTRIBUTION_CHECKLIST.md) lists what to check there.

## Development

```sh
pytest -n auto                # all tests, in parallel (pytest-xdist, in the dev extra)
pytest -n auto -m "not slow"  # the quick run while working: without the slow tests
pytest                        # all tests, one after the other
pytest -m "not performance"   # without timing and capacity tests
pytest -m "not browser"       # without the viewer in a headless browser
```

Running the tests: `pytest -n auto` runs the whole suite on one worker per core; `-m "not slow"` leaves out the tests that take seconds (the browser, performance, end-to-end and stability tests, and the long comparisons of live sessions). `tests/conftest.py` schedules a parallel run: the tests of the browser module, of the live performance bench and of `test_shared_size.py` stay on one worker each (their module fixtures are made once), the longest test starts first, and the capacity and timing tests of `test_performance.py` and `test_live_performance.py` run last, one after the other, when the other tests have ended (other tests beside them make them fail). The Kaitai compiler's output is kept by schema for the run, so a schema is compiled once (`SIRR_TEST_COMPILE_CACHE=0` turns that off).

`tests/test_viewer_browser.py` opens the viewer, served by `sirr report`, in a headless Chromium and checks what the page shows: a recorded session at 1000×650, 1090×760 and 1400×900, with and without a field chart; the recordings list; the Monitor screen; and a running session that gets new messages. At each size it also checks the layout: the page does not scroll, the status bar is at the bottom, and nothing is under it or past the right edge. The test drives the page over the Chrome DevTools Protocol, with a small websocket client from the standard library (no Selenium, Playwright or Node). It uses Chrome or Edge, as `sirr report` does, and on macOS also Brave or Chromium. `SIRR_TEST_BROWSER=<executable>` sets a different browser. When no browser is found, the tests are skipped. The module takes about 2 minutes alone (one test fills a live session to 1,000,000 messages); in a parallel run it runs on one worker.

Tests use only synthetic data: the demo schemas in `schemas/demo/`, message builders in `scripts/demo_messages.py` and ImHex fixtures in `tests/fixtures/imhex/`. Tests that need the Kaitai compiler are skipped when it is not installed, and tests that need POSIX signals or pseudo-terminals are skipped on Windows.

Project documentation: [docs/REQUIREMENTS.md](REQUIREMENTS.md), [docs/ARCHITECTURE.md](ARCHITECTURE.md) (with the product principles) and [docs/IMHEX_FEASIBILITY.md](IMHEX_FEASIBILITY.md).

Releases: bump `__version__` in `src/sirr/__init__.py`, add the version to `CHANGELOG.md`, commit, then build the packages from that commit.
