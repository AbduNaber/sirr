# Recording format 2

Status: implemented in 0.7.0.

This document describes how sessions are recorded from 0.7.0 on, why, and what
reads them. It replaces the JSONL data files of format 1. Sessions recorded in
format 1 are not converted and are not opened by the 0.7.0 tools.

## Why

Format 1 stored every decoded field of every message as a JSON record:

- on disk, about 26 times the payload;
- to list the fields or to draw the chart of one field, the viewer read and
  parsed every record of the session;
- the writer encoded every field of every message.

Most of a format 1 record is field names and values that did not change since
the previous message.

## Principle

**The received datagram is the source of truth.** A session stores every
datagram as received: its bytes, time and source. Everything else is either
written once at receive time and cannot be recomputed (rule warnings, decoding
errors), or derived from the datagrams and rebuilt when missing or out of date
(decoded fields, change files). A derived file never holds anything that
cannot be recomputed from the datagrams and the session's parser copy.

## Session directory

```
<data folder>/recordings/<protocol>@<port>/<start time>/   (before 0.19: recordings/<config name>/)
  session.json            session description (format_version 2)
  events.jsonl            events without a message: dropped datagrams and records
  parser/                 copy of the parser used: the generated module and the
                          generated modules it imports; schema.ksy when known
  0001.raw                datagrams (source of truth)
  0001.idx                index of 0001.raw
  0001.anomalies.jsonl    warnings and decoding errors of messages in 0001.raw
  0001.changes.jsonl      changed fields per message in 0001.raw (derived)
  0002.raw ...
```

A data file number groups its four files. Rotation, retention and removal act
on the group: a group is complete or absent. Retention removes whole sessions
first, then the running session's oldest groups. The sessions of the run in the trash
count toward its limit and go first: those in the data folder's trash (oldest first,
each with its `<time>-<protocol>@<port>-<start time>/` folder), then those in an old
`<protocol>@<port>/.trash/`, then the oldest others. Other runs' sessions in the trash
and what else the trash holds are not touched.

There is one trash, the data folder's `.trash` (D-39). A session the user does not keep
(`r` then `y` in the terminal, `n` after `q`, `sirr session delete`) moves out of the
recordings into
`<data folder>/.trash/<time>-<protocol>@<port>-<start time>/recordings/<protocol>@<port>/<start time>/`
(`-2`, `-3` when the name is taken), as `protocol delete` moves a protocol. There it is a
session like any other, not listed by the readers; to keep it, move its
`<start time>/` folder back into `recordings/<protocol>@<port>/`. A session that is
recorded now (the latest of its folder while the folder's `.lock` is held) is refused;
the lock is held during the move when it is free. To find a run's sessions there,
retention reads the names in the trash once and looks only into those of its run.
A `<protocol>@<port>/.trash/<start time>/` written by an older version still works:
retention empties it after the data folder's trash; nothing new goes there.

A session in which nothing was received, recorded or noted is removed when it ends.

### `NNNN.raw`: datagrams

A sequence of frames, append-only. Each frame is a 24-byte header followed by
the payload.

| Offset | Size | Field |
| --- | --- | --- |
| 0 | 2 | magic `UR` |
| 2 | 1 | frame version, 1 |
| 3 | 1 | status: 0 decoded, 1 decoded with warnings, 2 decoding error, 3 unmatched (since 0.16.0) |
| 4 | 4 | payload length (u32, little-endian) |
| 8 | 8 | receive time, microseconds since the Unix epoch (i64) |
| 16 | 4 | source IPv4 address |
| 20 | 2 | source port (u16) |
| 22 | 2 | UTC offset of the receive time, in minutes (i16): the time zone of the computer that received it |
| 24 | n | payload |

Frames are self-describing so that a data file can be read, and its index
rebuilt, without the index (after a crash, or when the index is lost). A
truncated last frame (power loss) is ignored.

### `NNNN.idx`: index

Format 1's index with version 2: a 16-byte header (`UMIX`, version 2, record
size 32) and one 32-byte record per frame: frame offset (u64), receive time
(i64), file number (u32), payload length (u32), status (u8), padding. An entry
is written only after its frame is synchronized to disk. Frames after
the last entry are found by scanning `NNNN.raw` from there.

### `NNNN.anomalies.jsonl`: warnings and errors

One line per message with rule warnings or a decoding error, written at
receive time because it depends on the rules and parser in effect then:

```json
{"i": 4502, "warnings": [{"field": "status.fault", "message": "expected false, got true"}]}
{"i": 4999, "error": {"kind": "EndOfStreamError", "offset": 30, "field_path": "samples[0].kind", "message": "..."}}
{"i": 5003, "unmatched": {"kind": "ValidationNotEqualError", "offset": 2, "schema_path": "/types/header/seq/0", "message": "..."}}
```

*Unmatched* (status 3, since 0.16.0): the datagram failed one of the schema's ID
checks (a `valid` or `contents` on a field that is always there), so it is a
message of another type that shares the port, not a message of this protocol
(docs/DECISIONS.md, D-17). It is recorded like every datagram, but it is not a
decoding error and not an anomaly; `unmatched` holds the check it failed.
Without ID checks a datagram is never unmatched. Readers that know only
statuses 0 to 2 treat it as not decoded. Only sessions recorded by 0.16.0 hold
it: from 0.17.0 such datagrams are recorded in the port's unmatched session
(`port-<N>-unmatched`) instead.

`i` is the position of the message in its data file (from 0), so that a group
stays readable when retention removes older groups.

### `NNNN.changes.jsonl`: changed fields (derived)

The decoded fields of each message, stored as the differences from the
previous decoded message. Fields are flattened to leaf paths with concrete
array indexes (`samples[2].value`); an empty array is a leaf whose value is
`[]`; values are the JSON values of the exported records (numbers, strings,
booleans, `{"name", "value"}` for enums, hex strings for bytes). The `_raw`
bytes of size-limited structures are not a field.

```json
{"format": 1, "parser": "<sha256 of the parser copy>", "file": 1}
{"paths": ["header.magic", "header.version", "header.sequence", "status.mode", "..."]}
{"i": 0, "full": [[0, "DM"], [1, 2], [2, 0], [3, {"name": "idle", "value": 0}]]}
{"i": 1, "set": [[2, 1]]}
{"i": 2, "set": [[2, 2], [3, {"name": "running", "value": 2}]]}
{"paths": ["samples[2].value"]}
{"i": 3, "set": [[2, 3], [12, 5]]}
```

- Paths are numbered in a table that grows with `paths` lines, so a changed
  value costs its number, not its name.
- Each file starts with the full fields of its first decoded message (`full`),
  so a file can be read without the files before it (retention may have
  removed them).
- Messages that failed to decode have no line and are never the previous
  message, as in the format 1 viewer.
- A message without a line had no change.
- `del` (present only when needed) lists paths that disappeared (a shorter array, a missing conditional
  field).

The writer produces this file from the decoded result it already has; it never
decodes twice. When the file is missing, shorter than its data file, or was
made with another parser (`parser` hash), readers rebuild it from `NNNN.raw`
with the session's parser copy and say so.

### `session.json`

As in format 1, with `format_version: 2` and the parser copy's file names and
hash. `whole_datagram: true` (since 0.12.2): a datagram was decoded only if the
parser read it to its last byte, otherwise it is an error of kind `BytesLeft`;
readers decode the session the same way. Without it, bytes left are ignored.

### Unmatched sessions of a port

When protocols share a port (docs/DECISIONS.md, D-06), and since 0.28.0
also for a protocol alone on its port (D-42), the datagrams that no protocol
reads to its end are recorded under the name `port-<N>-unmatched`,
with the settings of the first protocol named for the port (D-26). Such a
session has no `parser/` copy; its `session.json` has `protocol`,
`parser_module`, `parser_class` and `rules_file` null and `unmatched_port: N`.
Every message is an error in the anomalies file: of kind `Unmatched`, whose
message names each protocol and why it did not read the datagram, or (since
0.13.0) of kind `Ambiguous`, which names the protocols that all read it. Readers show
that stored error and the raw bytes instead of decoding.

## The running files (`<data folder>/.running/`)

Not part of a session. While a run (a protocol on a port) listens, its process
keeps one small JSON file `<protocol>@<port>.json` here (docs/DECISIONS.md,
D-22): `name`, `pid`, `protocol`, `port`, `rules_file` (file name or null),
`saved` (`{"file": "lab.run", "line": 1}` or null for an ad hoc run), `start`
(ISO 8601, UTC) and `command`. The process removes the file when the run ends,
however it ends; `sirr status` removes the files of processes that do not
exist any more. `sirr stop` writes `<protocol>@<port>.stop` next to it: the
process reads it within half a second and ends that run as Ctrl+C would. The
unmatched session of a port has no file of its own; it ends with its port.

## What reads a session

| Reader | Reads |
| --- | --- |
| `sirr review` (terminal) | `.idx`, `.anomalies.jsonl`; decodes a message from `.raw` when shown |
| `sirr report` (browser) | everything, through a local server (below) |
| `sirr export` | `.raw` (decoded with the parser copy), `.anomalies.jsonl` |
| `sirr replay` | `.raw` |

`SessionReader` (Python) is the one implementation; the browser never reads
session files itself.

### `sirr report`

Starts an HTTP server bound to `127.0.0.1` on a free port, opens the viewer in
Chrome or Edge and serves until Ctrl+C. The URL carries a random token; other
requests are refused, so other users of the same computer cannot read the
session. Nothing listens on another address.

The viewer asks for what it shows:

| Request | Answer |
| --- | --- |
| sessions of a recording directory | list with times, counts, size, state |
| a range of messages | index rows (number, time, status, size) |
| one message | decoded fields, warnings or error, payload, fields changed since the previous decoded message |
| the field list | every leaf and structure path of the session's change files |
| a field or structure's changes | time slices, change list, per-field counts (from `.changes.jsonl`) |
| the anomalies | from `.anomalies.jsonl` and `events.jsonl` |

### `sirr export`

Writes a session, or part of it, for other tools:

- `--jsonl`: one line per message in the shape of a format 1 record, so
  existing `jq` commands keep working;
- `--csv --fields a,b`: one row per message, one column per field;
- `--from`, `--to` (time or message number), `--only-anomalies`.

Decoding speed bounds its time: about 1–3 ms per message.

## Writing

The writer thread keeps format 1's behavior: bounded queue, batches, a batch is
synchronized to disk (fsync; F_FULLFSYNC on macOS) before its index entries are
written and before its records count as recorded; rotation before a file
exceeds `max_file_size_mb`; retention; recovery of sessions that did not end
properly (rebuilding the index from frames and the change file from
`.raw`). Shutdown drains the queue within a bounded time and reports what it
could not write.

## Measured effect

A synthetic session of 30 minutes at 10 messages a second (18,000 messages of
1,042 bytes with 360 fields each, made by `python scripts/benchmark_viewer.py
--messages 18000`), in format 2:

| | Format 2 |
| --- | --- |
| Bytes per message | 1,146: 1,066 B frame (payload + 24 B header), 32 B index, 48 B changes |
| Session size | 20.6 MB (format 1: about 26 times the payload per message) |
| Choosing a field (field list) | 0.04 s (only `.changes.jsonl` is read) |
| Chart of one field | 0.08 s |
| Opening a message | under 0.01 s (decoding from `.raw`) |

## Tests

- Writer: frames, index and change files of recorded demo sessions read back
  exactly; rotation, retention by groups, recovery after a cut (truncated frame,
  missing index entries, missing or stale change file).
- Changes: rebuilt change files equal the ones written at receive time;
  flattening of nested structures, arrays growing and shrinking, enums,
  conditional fields; decoding errors skipped.
- Reader and server: same answers as reading the frames and decoding them
  directly; token required; bound to 127.0.0.1 only.
- Export: `--jsonl` output equals format 1 records for the same datagrams.
- Performance: writer capacity and change queries on the measured session.

## Out of scope

Compression (excluded), databases, servers reachable from other computers,
reading format 1 sessions.
