# SIRR - Architecture

## 1. Architectural Principles

- Separation of concerns
- Modular and testable components
- Kaitai Struct as the runtime binary format definition
- Generic decoding and presentation
- Bounded buffering
- Non-blocking UI and logging
- Graceful shutdown
- Cross-platform Python implementation

### Product principles

SIRR is a general tool, like git: it knows nothing about any one
protocol, project or site, and everything specific comes from the user's files.

- **The protocol is data.** A schema (`.ksy`) or pattern (`.hexpat`) describes a
  format; no code is written per protocol, and no field name or value is ever
  written into the program.
- **One command, verbs below it.** `sirr run`, `protocol add`, `rules
  check`… Each verb does one thing and says what it did and what to do next.
- **The user's files are the user's.** Rules and settings files are created
  once and never overwritten; replaced schemas are backed up; installing or
  updating never touches the data folder.
- **Keep what was received.** Every datagram is stored as it arrived; everything
  derived from it can be rebuilt. A recording stays readable after the protocol
  changes because it carries its parser.
- **Never lose silently.** Drops, decoding errors and warnings are counted and
  shown; nothing is filtered away without a number saying so.
- **Local and self-contained.** One computer, no server, no database, nothing
  reachable from other computers, nothing loaded from the internet.
- **Problems in words, with the place.** An error names the file, line or field
  and the next step.
- **Few dependencies.** Each one is justified (Kaitai runtime, Rich, PyYAML).

## 2. Main Components

Packages of `src/sirr/` (D-29): `network` (reception), `decoding` (Kaitai
parsers, normalization), `core` (processing, state, rules, selection),
`recording` (the session format), `report` (the viewer's server, queries and
`export`), `viewer` (the page), `ui` (the terminal), `run` (the run
description, the monitors, shared ports, the running registry, the saved runs
and sends), `send` (generated messages, `replay`), `protocols` (the data
folder, `protocol add`, schemas, rules tools, `migrate`), `cli` (the
commands, `selftest`), `demo` (the packaged demo protocol).

### UdpReceiver
- Receives IPv4 unicast datagrams.
- Captures payload and source metadata.
- Sends RawPacket objects to the processing pipeline.
- Does not interpret binary message fields.

### SharedPort (`sirr/run/shared.py`)
- Used for every port of a `sirr run` with a protocol: two or more protocols
  on the same port (docs/DECISIONS.md, D-06 to D-08), and one protocol alone on
  its port, with or without an ID check (D-17, D-42). A port without a protocol
  (D-23) has no SharedPort.
- One UdpReceiver for the port; a dispatcher thread decodes each datagram with
  each protocol's parser and selects the protocol with `select_protocol`
  (`sirr/core/selection.py`).
- Passes the datagram with its decode result to that run's queue
  (`DecodedPacket`); the run's worker does not decode it again.
- A protocol whose schema fixes the size of its messages (`Recognition.exact_size`,
  confirmed by the samples of the check before start) is not decoded first for a
  datagram of another size; it is decoded later only if the selection still needs it
  (an ID check that a broken message could pass, or the reasons of an unmatched
  datagram). The selection is the same as when each protocol decodes each datagram.
- Datagrams that no protocol reads go to the port's unmatched session, with the
  reason of each protocol (`meter: 3 bytes left`). Alone on its port, a protocol
  without an ID check thus keeps only the datagrams it reads to the end (D-42).
- Before start, `check_shared_port` gives sample messages of each protocol to the
  selection and refuses protocols it cannot tell apart.
- The result of that check is kept (`sirr/run/check_cache.py`): making
  the samples from large schemas takes long, and the result depends only on the
  port, the protocols in their order (names, schemas, generated parsers), the
  versions of SIRR and of the Kaitai Struct runtime, and `CHECK_VERSION` in
  `shared.py` (one more whenever the check can give another result). The key is a
  SHA-256 over those (file contents, not times); the result, a refusal too, is
  `<data folder>/.cache/checks/<key>.json`, written atomically (a temporary file,
  then `os.replace`), at most 64 of them (the least recently used go). A changed
  schema or parser (`sirr protocol update`) gives a new key, so the check runs
  again; a file that cannot be read is ignored. `sirr run` prints one line for
  each check, also into the log of a start from the control API:
  `Check of udp/9004 (meter, status): 2.41 s`, or `...: kept result`.
- The sample generator (`sirr/send/ksy_sample.py`, also used by `sirr send`) stops as
  soon as the bytes it has made are more than a UDP datagram holds (65,507): each
  write of its writer (`_Writer`; a sized substream counts the bytes around it, and
  sized bytes, text and padding are checked before they are made) compares a running
  length with the limit, and `GenerationError` says "the message is larger than
  65,507 bytes (the most a UDP datagram holds)" without the exact size. A message
  never gets smaller while it is made, so the samples that fit are the same as
  before (a first check that spent over a minute making one sample of many
  megabytes now takes under 1 s).
  `CHECK_VERSION` 2: the note of a protocol whose smallest sample is too large has
  the new text.

### KaitaiDecoder
- Uses Kaitai-generated Python code.
- Decodes byte payloads.
- Reports technical parsing failures.
- Has no network or UI dependencies.

### MessageNormalizer
- Converts Kaitai objects into generic Python structures.
- Preserves nested structures and arrays.
- Exposes enum names and numerical values.
- Preserves bitfield subfields.
- Supports terminal display and JSON serialization.

### FieldChangeTracker
- Compares consecutive successfully decoded messages.
- Tracks changed field paths.
- Works independently of terminal rendering.
- Supports dynamic arrays.
- Provides change information to MonitorState.

### RuleEvaluator
- Loads optional expected-value rules.
- Evaluates normalized fields.
- Produces warnings without causing parsing failures.
- Does not contain hardcoded protocol field names.
- Conditional rules (`when`, `sirr.core.conditions`): each condition is parsed
  once at load with a whitelist over Python's `ast` and compiled into closures;
  evaluating one takes about 0.4 µs (D-15).

### MonitorState
- Stores counters and the latest message: decoded, or partial after a decoding error.
- Stores current field highlighting information.
- Provides snapshots for terminal rendering.
- Manages NO DATA status.

### TerminalMonitor
- Uses Rich.
- Refreshes at a configurable frequency.
- Displays the latest message and counters.
- Allows long arrays to be collapsed or expanded.
- Does not access UDP sockets or Kaitai parsers directly.
- `s` ends the session, keeps it and starts the next one (handed to the app,
  which passes a session switch marker through the datagram queue, the
  processing worker and the recording queue); after it, `a` shows the anomaly
  mode of the kept session, read with `SessionReader`. `r` asks, and after `y`
  ends the session the same way and moves it to the trash.

### SessionWriter
- Records one session (format 2, docs/RECORDING_FORMAT.md) in its own
  directory, holding the lock of its run's directory (`meter@5005`): every datagram as a
  frame in `NNNN.raw`, its warnings or decoding error in
  `NNNN.anomalies.jsonl`, the decoded fields as changes in
  `NNNN.changes.jsonl` (derived), an index `NNNN.idx` after the frames are
  on disk, a copy of the parser, `session.json` and `events.jsonl`.
- Runs independently of terminal rendering; rotates groups of files by size;
  keeps the sessions of its run within the size limit.
- Repairs the sessions of its run that ended improperly when it starts.

### SessionReader
- Reads a session directory without the program that recorded it: indexes,
  frames, warnings and errors, events, `session.json`; decodes a message
  from its frame with the session's parser copy; completes or rebuilds a
  change file that is missing, cut short or made with another parser.
- Keeps memory bounded: index entries are read when needed; reads past an
  index that lacks the last frames.
- Used by the anomaly mode, `review`, `report`, `export` and the tests.

### ReportServer (`sirr report`)
- Serves the viewer and answers its questions (listings, message index,
  decoded messages, field list, charts and changes) on 127.0.0.1 only, with a
  random token per run.
- `ranges.py`: `/api/field-ranges?path=…&n=N`, for the hover of VS Code's
  Bytes view: `{n, available, ranges: [{path, start, end}], more}`, the bytes of the payload
  (`end` not included) that each structure, array, item and leaf holds, with the session
  tab's paths (`samples[2].value`). It decodes that one payload again with the protocol's
  position parser (`sirr.decoding.positions`), which is used only when its copy of the schema
  is the session's (`parser/schema.ksy`); else `available: false`. Positions in a sized
  substream are relative to it: the walk adds the substream's start, so every range is
  absolute; a processed field (`process:`) gives only its own range. At most 10,000 ranges
  (`more`); a decoding error gives the ranges of the fields read before it; an unmatched
  message has none.
- Computes charts and changes from the change files, not from every message;
  the work follows the changes (a value is counted once per run of messages
  that keep it). Stops a chart when the same viewer asks for a newer one, and
  keeps the charts of ended sessions in memory.
- `live.py` (D-37): a `LiveSession` for each session that is recorded
  now (`queries.is_running`; at most 8, dropped after 60 s without a request, when the
  session ends or when its folder is gone). It reads the index, anomaly, change and
  event files from where its last read stopped (whole lines and records only; the index
  of a data file before its other files, as the writer makes them visible), follows new
  data files and the removal of the oldest, and keeps the counts, the anomaly lines
  and the row changes of the latest 10,000 messages (at most 8 MB of anomaly lines) and
  the rule hits (`queries.RuleHits`: for each rule, at most 10,000, its counts and its
  latest 10 messages; at most 2,000,000 positions of messages hit in `array('I')`, the
  oldest data files' forgotten first and read again from their anomaly files for a page;
  for each data file 8 bytes for each rule it has hits of; the hits of a removed data file
  are forgotten). `/api/session`, `/api/index`, `/api/rows`, `/api/message` and
  `/api/rule-hits` of such a session are answered by the functions of `queries.py` on a
  `SessionReader` made from what it keeps (`SessionReader.known`), so the answers are
  those of a `SessionReader` for the same files; older messages are read from the files.
  `/api/fields`, `/api/changes` (the whole session) and `/api/chart` count
  on: a follower for each (the paths, What changes by grouping, at most 4 charts, dropped
  after 60 s without a request) reads the change and anomaly lines from where it stopped,
  with its own lock, and counts the messages indexed since its last request with the same
  passes as for a session that ended (`queries.ChartCounter`, `queries.ChangeCounter`).
  A running chart's time slices do not move as the session grows (`GrowingSlices`: a
  power-of-two width; two neighbours become one when it outgrows 2,048); its totals and
  changes are those of a chart counted from scratch. A change file that is not current is
  answered from the files. A removal for the disk limit does not start the
  counts again. Each counter keeps what each data file added (a "share": the totals, the
  slices it covers in the grid of the chart's slices, its lane keys and fields; for What
  changes the changes of each field; for the fields its path table) and the removal takes the
  shares of the removed files away and joins the others (`remove_files`; the cost follows the
  shares kept, about the slices of a chart, not the messages left, and no file left is read).
  The first decoded message of a data file is compared with the last one before it (its
  "border"): the join leaves out the border of the first file left, as a count of those files
  compares their first message with nothing. What a count keeps in the order it first sees it
  (a chart's first 32 values as lanes, the first 200 transitions of a field, the order of the
  fields) is kept for each data file as a count starting there would keep it, and every data
  file counts the values and transitions of the files before it. When the paths of the files
  left come in another order than in the count so far, or a chart's shares go over
  `CHART_SHARES_BYTES` (32 MB estimated: a structure of hundreds of fields that change often),
  that counter counts the files left again, as before (`CannotJoin`). After a removal a
  chart's slices start at the slice of the earliest time left (a grid that does not move; the
  width only grows), and the drop events before it are left out of its range. A chart keeps
  13 to 100 KB for each data file (100 data files: 1.3 to 10 MB), What changes about 5 KB.
  The LiveSession keeps the message counts of the data files it saw removed (the latest
  4,096), so that a look can say how many messages were removed (below), and the latest
  20,000 drop events (older ones are counted only).
  One lock for each LiveSession; none is held while another session is read. A session
  that is not recorded now is read with a new `SessionReader` for each request.
- Answers have a limit: `/api/rule-hits` lists the rules most hit (at most
  200, 60 KB) with their latest 10 messages, the hits of each rules-file section
  (`fields`), and with `rule=` or `field=`/`when=` a page of 5,000 messages from `from=`
  (`last=1`: the latest before `to=`; `count` and `messageCount`: the hits and the
  messages of the rules chosen); `/api/chart` lists its latest 500 changes, and
  `/api/chart-changes` gives older ones (pages of 1,000, `last=1` for the latest before
  `to=`) and the message numbers of the changes (`numbers=1`, pages of 25,000). Pages have
  one shape: `from` and `to` say which messages they cover completely. A chart keeps its
  latest 50,000 changes and the numbers of at most its latest 2,000,000; older ones are
  counted again from the data files near them. `/api/value-matches?field=&value=`
  (a concrete path, the value as JSON) gives the messages in which a field has a value, in
  pages of 5,000 of the same shape (`from=`, `last=1`/`to=`), from the change files (the value
  at message N is that of the field's last change at or before N; a decoding error never
  matches), kept as runs of numbers (at most 1,000,000 runs, the oldest forgotten first), for
  an ended session once and kept like a chart, for a live one counted on by a follower (at
  most 4); a look carries a page of it (`value`). The clients keep at most 1,000,000
  messages of a rule and numbers of a field's changes, the latest (asked for from the end
  with `last=1`), and 50,000 listed changes, and say so when there are more.
  `/api/events?at=&before=&after=` (the events of Go to, `report/events.py`)
  gives a window around message `at`: at most 500 events on each side, of the same shape
  (`from`, `to`, `earlier`, `later`). Each event depends only on its message and the message
  before it, so a window reads only its part of the index, change and anomaly files (a binary
  search in their lines). The work of one side stops after 50,000 messages or 8 MB of lines;
  the answer then has fewer events, and the next request goes on from `from` or `to`. Nothing
  is counted on: a live window reads the files as an ended one.
- `looks.py`: `GET /api/live?looks=<JSON list>`, one request for each look
  of a live view, for one session or several (Together). For each session: the new part
  of the index (from the messages the client has), the session summary, the rows of the
  new messages or of a range, the latest message, the rule-hit overview and a page of a
  rule's messages, from one refresh of its `LiveSession` (or one `SessionReader` for a
  session not recorded now). One line of JSON, a newline, then the index columns of each
  session. At most 100,000 messages of index in one answer (`more`: the client asks again
  from `to`). The answer, and `/api/session`, name the first data file (`first`); when it
  is not the client's, the oldest data files were removed and every message has a new
  number: the answer says `reset` and starts at 0. When the LiveSession saw
  the removed data files whole, the answer says `removed` (how many messages) instead: the
  client takes them away from the start of what it has (index columns, rows, counters, a
  rule's messages, As anomalies marks, the selection, the scroll position) and the index goes
  on from its count less `removed`; the numbers the look gave (a range of rows, a message, a
  rule page) are moved down the same way. `/api/chart` and `/api/chart-changes` asked with
  `first=` say the same (`first`, `removed` or `reset`) for the Field panel. A look that
  gives `drops` and `parts` (what the client has) gets only the newer drop events (at most
  the latest 10,000; `dropCount` and `dropped` count all) and the data file ranges from the
  last one it has (all after a removal). A look with `source` gets the source
  of the latest message (read from its frame header alone) when the answer has new messages.
- Connections: HTTP/1.1, a connection is kept for more requests; closed
  after 15 s without one; at most 64 kept (a connection over that gets one answer); 128
  may wait to be accepted. `stop` shuts the kept connections down.
- `control.py` (D-30 rule 1): the control API every UI uses, `POST /api/start`,
  `/api/stop`, `/api/saved-add`, `/api/saved-remove`, `/api/send`,
  `/api/send-stop`, `/api/protocol-add` (a file path on this computer; `update:
  true` for an update), `/api/protocol-copy`, `/api/protocol-delete`,
  `/api/rules-copy` (D-32), `/api/send-preview` (the first messages `sirr send`
  would make, from the same generator, nothing sent) and `GET /api/protocols`,
  `/api/saved`; `/api/outline` (GET with a
  path under the protocols folder, POST with an editor's text) answers the outline of a
  `.hexpat`, `.ksy` or rules file (`sirr/protocols/outline.py`). Each action calls the
  same function as the command of the same name, answers with the command line
  it stands for, and starts `sirr run` or `sirr send` as a detached process
  (one process per command, D-22) whose output goes to `.running/<name>.log`.
  A start waits until the runs listen (their running files are there) or the
  process ends, at most `START_WAIT_SECONDS` (30 s: a first start of large schemas
  on a shared port checks them first); its answer has the lines of
  the check before start (`lines`). After that wait the process is not killed: the
  refusal says "sirr run did not listen within 30 s; it may still be starting, and
  shows in Monitor when it listens (see LOG)". The extension posts every start in
  one place (`starting` in `commands.js`, through `call`): from 1 s on it shows a
  progress notification "SIRR: starting udp/5005…" (`progressAfter` and
  `startingTitle` in `helpers.js`) until the answer comes.
  `sirr report --serve` prints one JSON line (address, port, token) and serves
  until its standard input closes: how a program such as the extension runs it.
- The viewer is kept in parts in `sirr/viewer/source/`: `viewer.html` with an
  `<!-- include NAME -->` line for its stylesheet and each script
  (`data.js`: the code that needs no page, used by the tests too;
  `screens.js`, `field.js`, `input.js`, `monitor.js`, `together.js`). They are put back together when it is
  served, so the browser still gets one file that loads nothing else.

### RunSpec (`sirr/run/runspec.py`)
- The description of one run, built from the command and the data folder
  (D-20, D-26): protocol, port, bind address, parser module, schema, rules
  file, settings and the name `protocol@port` that names its recordings. The
  unmatched session of a port is a RunSpec without a protocol.
- `Settings`: the display and recording settings, from `settings.ini` with the
  protocol's `<p>.ini` on top; unknown keys and the keys of old configs are
  errors that name the file. No port anywhere.

### Data folder and protocol library (`sirr.protocols`)
- `library`: the data folder (`protocols/<p>/` with the schema, parser, rules
  files and `<p>.ini`; `settings.ini`; `recordings/`; `exports/`), the demo
  protocols, the parser of a protocol folder.
- `add`: `protocol add` and `update`: conversion (via HexPatConverter),
  compiler check in a staging folder, backup, parser generation and the rules
  template; the position parser (the same schema compiled with
  `--read-pos` into `parser-pos/`, with a copy of that schema; a compiler that
  cannot make it is a note, not a failure); for `update` the fields added and removed and a check of every
  rules file of the protocol. `protocol delete`: the protocol folder moved to
  the data folder's `.trash`.
- `sirr/run/running.py` (D-22): the running registry, `<data folder>/.running/`:
  one JSON file per run that listens (with its NO DATA timeout), written by `StopWatcher` in `cli/run.py`
  when the runs start and removed when they end; `sirr status` prunes the
  files of dead processes (`os.kill(pid, 0)`, or `OpenProcess` on Windows);
  `sirr stop` writes a `.stop` file that the watcher thread reads every 0.5 s
  and ends that port's monitors as Ctrl+C would. Files, never signals.
- `migrate`: `sirr migrate` (D-24, D-27): reads the configs of 0.7 to 0.18
  with `configparser` alone and turns each into a saved run, moves rules files
  next to their protocol, writes changed settings to `<p>.ini` and moves
  `configs/` and `rules/` to `.trash/`. While `configs/` exists, `data_folder()`
  raises `MigrationNeeded` and every other command stops.
- `schema`: reads the fields of a `.ksy` (YAML) for the rules template and
  `rules check`. The monitoring runtime never reads `.ksy` files.
- `rules_tool`: the rules template and the check against the schema.
- `rules_analysis`: conditional rules against the schema, the analysis per
  field (contradictions, duplicates, gaps, conditions that are never true) and
  the decision tables of `rules check --table`. It uses the monitor's own
  compiled conditions (`sirr.core.conditions`); no other code evaluates rules
  (D-15: one engine; the viewer and other front ends only show its output).

### Command line (`sirr.cli`)
- Dispatches the subcommands; resolves protocol names, `protocol@port` and
  "a session of a protocol". One module per group of commands: `run`,
  `library` (`protocol`, `rules`, and `config`, which only prints the new
  command), `traffic` (`send`, `replay`), `sessions` (`report`, `review`,
  `export`), `folders` (`open`), `saved` (`saved`), `running` (`status`,
  `stop`); `common` holds what they share.
- `selftest` checks an installation (`sirr --self-test`).

### Sending (`sirr.send`)
- `sender` makes test messages from a protocol's schema (`ksy_sample`) or
  from an ImHex pattern; `replay` sends a recorded session again.

### HexPatConverter
- Converts supported ImHex constructs to Kaitai syntax.
- Produces draft output and conversion reports.
- Never installs anything itself: `protocol add` installs a complete
  conversion after the compiler accepted it.
- Is an internal module used by `sirr protocol add`, never imported by
  the monitoring runtime.

## 3. Data Flow

UdpReceiver
    -> RawPacket
    -> Bounded Processing Queue
    -> KaitaiDecoder
    -> MessageNormalizer
    -> FieldChangeTracker / RuleEvaluator
    -> MonitorState
    -> TerminalMonitor

The recording path must be independent of terminal rendering and preserve received messages even when decoding fails.

With a shared port, a dispatcher sits between the receiver and the queues of the
runs: UdpReceiver -> port queue -> dispatcher (decodes with each protocol that can
read a datagram of that size, selects one) -> that run's queue -> its worker
(normalizes, checks rules).

## 4. Common Data Models

RawPacket:
- payload
- timestamp
- source_ip
- source_port

ProcessingResult:
- raw_packet
- decoded_message, if available
- normalized_message, if available
- decode_status
- technical_error, if any
- warnings

MonitorSnapshot:
- received_count
- decoded_count
- parse_error_count
- dropped_packet_count
- recording_error_count
- current_rate
- last_packet_timestamp
- latest_message
- highlighted_fields
- no_data_status

## 5. Concurrency

SIRR uses Python threads and bounded queues.

Roles:
- UDP receiver thread
- Dispatcher thread of a shared port
- Processing worker
- Session writer thread
- Rich terminal rendering in the main thread

Queue capacities, overload behavior, and shutdown draining must be explicit and testable.

Avoid introducing asyncio or multiprocessing without demonstrated need.

## 6. Schema Management

`sirr protocol add`:
name.hexpat -> converter -> name.ksy + report (or draft/ when incomplete)
name.ksy -> Kaitai Compiler (staging) -> protocols/name/parser/

name.ksy -> Kaitai Compiler --read-pos -> protocols/name/parser-pos/

Runtime:
sirr run name --port N -> protocols/name/parser/ -> generated Python parser
sirr report (/api/field-ranges) -> protocols/name/parser-pos/ -> one message again

The position parser keeps each field's start and end (`_debug`), which costs
time and memory on every message: the monitor never imports it, so reception
does not change. Only the report server uses it, for one message a request.

The command names the protocol and gives the port; the parser module is found
in the protocol's parser folder at every start (the module the others do not
import), so a schema with a new `meta/id` keeps working. The rules file
(`protocols/<p>/<p>.rules.ini`, or `--rules NAME`) and the recording folder
(`recordings/<p>@<port>/`) follow from the names. No file holds a path or a
port (D-19, D-20). A schema is checked by the compiler before it is installed.

Generated Kaitai Python modules must never be edited manually.

## 7. Settings

`<data folder>/settings.ini` holds the display and recording settings of every
protocol (made with the defaults); `protocols/<p>/<p>.ini` holds the settings
one protocol changes (`sirr protocol edit`). The port is never a setting.

A protocol's rules files (`protocols/<p>/*.rules.ini`) hold the optional
expected-value warnings.

## 8. Error Handling

Separate:
- Socket errors
- Technical decoding errors
- Expected-value warnings
- Recording errors
- Buffer overflow events

Do not interpret unexpected decoded values as technical parsing errors.

## 9. Extension

Terminal presentation must depend on normalized state rather than network or parser implementation.

The architecture should allow future presentation layers without modifying UdpReceiver or KaitaiDecoder.

The presentation layers are the terminal monitor, the browser viewer of
`sirr report` and the VS Code extension; none of them modifies UdpReceiver or
KaitaiDecoder.

**Send status files (D-40).** While it sends, each `sirr send` process keeps
`<data folder>/.sending/<pid>.json`: pid, parent, command, started, updated, host, port, sent,
rate (the last 2 s, as the terminal monitor computes it), count and left (`null` without
`--count`), last (the time of the last datagram), ended and exit, and for `--saved` each line. The process writes a temporary file and replaces the status file with it, at most
twice a second and only when datagrams go out; at the end it writes `ended`/`exit` and removes
the file. Readers (`sirr.send.progress.read_sends`) remove the files of processes that do not
exist any more and files that say `ended` and are older than 5 s. `/api/sends` merges these files
into the sends the server spawned (by pid, or by parent pid for a Windows launcher) and also lists
the sends started in a terminal (`started_here: false`). SIGTERM ends a send as Ctrl+C does.

**A saved send sends all its lines at the same time (D-41).** `sirr send --saved NAME`
is one process: each line sends in its own thread (`send_messages` with a `stop` event; its wait is
`time.sleep` in steps of at most 0.1 s to the same absolute times, so each line keeps its pace), and
the main thread waits for all of them. Ctrl+C or SIGTERM sets the event and ends all lines. A line
that fails is reported and the other lines go on; the exit code is then not 0. The status file stays
one per process: `saved.lines` has each line (line, command, host, port, count, sent, rate, left,
state: sending, ended or failed with its `error`); the totals are the sums, `rate` the sum of the
lines' rates, `count` and `left` only when every line has a count, and `host`/`port` are `null`.
The threads share one interpreter: together the lines reach what one send reaches alone (on the
development Mac about 9,000 datagrams a second without rules, 2,700 with rules); below that each line keeps its
rate.
