# SIRR - Software Requirements

## 1. Purpose

Develop a lightweight cross-platform Python application that receives UDP binary messages, decodes them using Kaitai Struct, monitors their fields in real time, highlights changes, and records all received messages.

## 2. Technology

- Python 3.11+
- Kaitai Struct (.ksy)
- Kaitai-generated Python parser
- Rich terminal interface
- INI settings files using configparser (`settings.ini`, `protocols/<p>/<p>.ini`); no config file holds a port
- pytest
- Python standard library sockets
- Recording format 2 (docs/RECORDING_FORMAT.md): received datagrams as the source of truth
- User interfaces (D-41, D-42): the terminal monitor; the VS Code extension (VS Code 1.106 or
  later: the lowest version with every feature of the extension, D-42 point 3); for users without VS Code, the browser viewer of `sirr report` as it is in this
  version (fixes only, D-33)

## 3. Network

- Support IPv4 unicast UDP.
- Default bind address: 0.0.0.0.
- The UDP port is given on the command line (`sirr run meter --port 5005`); no file holds one (D-20).
- Each UDP datagram contains exactly one binary message.
- Preserve raw payload, timestamp, source IP and source port.
- Expected traffic: a few hundred datagrams per second.
- Expected payload size: up to a few kilobytes.
- Show NO DATA after a configurable period without received datagrams.
- Continue listening after NO DATA.
- Support graceful shutdown via Ctrl+C.
- Source IP filtering is optional and not yet finalized.

## 4. Binary Decoding

- Use only Kaitai-generated Python parsers.
- Support big-endian structures.
- Support nested structures.
- Support dynamic arrays based on count fields.
- Support MSB-first bitfields.
- Support enums and fixed-size char arrays.
- Display enum names and numerical values together.
- Do not assume a specific message ID or hardcode protocol fields.
- Handle technical decoding errors without crashing.
- Keep semantic warnings separate from decoding errors.
- Expose all decoded fields to the terminal monitor.
- Do not automatically reject a successfully decoded message because of an unexpected field value.

## 5. Terminal Monitor

- Use a minimal Rich-based terminal interface.
- Default refresh rate: 25 Hz.
- Display total received messages, successfully decoded messages, technical decoding errors, packet rate, latest packet timestamp and source.
- Display all decoded fields hierarchically.
- Show nested structures and dynamic arrays.
- Allow long arrays to be collapsed and expanded.
- Display both raw bitfield bytes, where available, and decoded subfields.
- Highlight changed fields.
- Compare every successfully decoded message against the previous successfully decoded message.
- Remove highlights after four consecutive stable UI refresh intervals.
- Only the latest message must be displayed: the latest decoded one or, if a later message could not be decoded completely, the fields read from it, marked as partial with the field where decoding stopped.
- No terminal packet history is required; past messages are reviewed per session.
- `s` ends the session, keeps it and starts the next one without pausing
  reception or recording; datagrams received before it belong to the ended
  session, later ones to the new one, none lost or recorded twice. `a` then shows
  the anomalies of the saved session (rule warnings, decoding errors, dropped
  datagrams) with their messages; `q` returns to the live view. `r` does the
  same after a question, but moves the ended session to the trash.
- `sirr review SESSION` (a session folder, or a protocol name for one of its sessions) shows the same for any recorded session.
- Display NO DATA when no UDP datagram arrives within the configured timeout.
- Keep the latest message visible during NO DATA.

## 6. Recording

- Recording is always on. Every run is a session with its own directory
  `<data folder>/recordings/<protocol>@<port>/<start time>/`; several programs
  with different protocols or ports record at the same time.
- Every received UDP message must be recorded; dropped datagrams are recorded as
  events with their time and count.
- Disk use is bounded per protocol and port by removing whole old sessions; the
  running session is never removed.
- Store every datagram as received: payload bytes, receive time, source IP, source port and decoding status.
- Store rule warnings and technical error information with the message they belong to.
- Decoded fields are derived from the stored datagrams with the session's copy of the parser (changed fields per message are kept to make queries fast).
- Use size-based file rotation.
- File writing must not block UDP reception.
- Recording failures and dropped records must be observable.
- Recordings can be exported to JSONL (one object per message, with all decoded fields) and CSV for external tools.
- `sirr report` shows recordings in Chrome or Edge, served on 127.0.0.1 only. A session that is being recorded is shown live. The same server starts and stops runs and sends for the viewer's Monitor screen and the VS Code extension (D-30, D-31).

## 7. Warning Rules

- A protocol has a rules file (`protocols/<p>/<p>.rules.ini`) and may have others (`--rules NAME`).
- `protocol add` creates a template listing every field of the schema,
  switched off; `rules check` compares a rules file with the schema and
  reports problems with their line numbers; `rules edit` opens it and checks it.
- No protocol-specific expected values should be hardcoded.
- Expected values are defined in rules files.
- Unexpected values should produce warnings without changing successful decoding status.
- Warnings may be displayed in the terminal and are recorded with the message.

## 8. ImHex Conversion

- Provide a .hexpat to .ksy converter, used by `sirr protocol add`.
- Support the ImHex constructs commonly used to describe binary message formats.
- Allow partially successful conversions.
- Report unsupported constructs and their locations.
- Save incomplete results as draft .ksy files.
- Never install an incomplete conversion; never replace an installed schema
  silently (`protocol add` replaces it only when asked, after the compiler
  accepted the new one, and keeps the old one as a backup).
- Allow manual completion and review of generated drafts.
- Generate the Python parser from the installed .ksy using the Kaitai compiler.
- The converter is not required at application runtime.

## 9. CLI

Support both:

python -m sirr

sirr

All actions are subcommands of one command (`sirr run`, `status`, `stop`,
`saved`, `protocol`, `rules`, `send`, `replay`, `report`, `review`, `export`,
`session`, `open`, `migrate`; `config` only prints the command that replaced
it), with --help, --version and --self-test.
A protocol is chosen by name from the data folder; the command gives the port.
A port without a protocol is allowed (`sirr run --port N`): its datagrams are
recorded and shown as bytes (D-23). A run can be kept as a saved run or send
(`saved/NAME.run`, `saved/NAME.send`; D-21) and ended from another terminal
(`sirr stop`; D-22).

## 10. Quality and Testing

Tests must cover:
- Settings files and the run description
- UDP receiving
- Kaitai decoding
- Nested structures
- Dynamic arrays
- Enums
- Bitfields
- Technical decoding failures
- Generic warning rules
- Field change tracking
- Highlight expiration
- NO DATA detection
- Recording (format 2) and export
- Payload preservation
- Partial decoding of malformed messages
- Recording file rotation and retention
- Graceful shutdown
- ImHex conversion behavior
- Integration and performance testing

Use synthetic protocol examples for automated tests.

## 11. Out of Scope

- PCAP recording, and replay of PCAP files
- Multicast
- Web interfaces reachable from other computers, and desktop UI
  (`sirr report` serves the viewer, one static HTML file loading
  nothing from the internet, on 127.0.0.1 only with a per-run token)
- Databases, including SQLite
- Alert systems
- Replay of network captures other than SIRR recordings
- Message transmission other than synthetic test traffic and replays of
  recorded sessions

A synthetic UDP test sender is allowed (`sirr send`, `scripts/udp_test_sender.py`).
