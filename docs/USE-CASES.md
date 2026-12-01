# SIRR — Use Cases

Short recipes for common situations. Each one says what you want, what to run
and what to look at. The [User Guide](USER-GUIDE.md) explains the commands in
full. `alpha` stands for your protocol's name throughout.

---

## Is the device sending at all?

```
sirr run alpha --port 5005
```

- `RECEIVING` and a rising `received` counter: messages arrive.
- `NO DATA`: nothing arrived for 5 seconds. Check the port you gave, the
  device's destination address, and the Windows firewall question (allow
  private networks).
- `received` rises but so does `errors`: messages arrive but do not match the
  schema; see [Every message fails to decode](#every-message-fails-to-decode).

---

## What arrives on a port, before the format is known?

```
sirr run --port 5005
```

SIRR records every datagram of the port as bytes and shows the latest one, with
the bytes that changed in color, the sender and the size. It does not try your
protocols and does not guess one. When you know the format, add the protocol and
run `sirr run alpha --port 5005`. The first recording stays in
`recordings\port-5005-unmatched\`.

---

## Start with a new protocol from an ImHex pattern

```
sirr protocol add alpha.hexpat
sirr run alpha --port 5005
```

Read `protocols\alpha\alpha.report.md` once: it lists what the conversion
assumed (byte order, bit order). If the pattern uses something the converter
cannot express, the command lists the lines; complete the draft it leaves in
`protocols\alpha\draft\`, remove its `TODO(hexpat2ksy)` markers and add the draft.

---

## Try a protocol before the device is available

```
sirr run alpha --port 5005                                (terminal 1)
sirr send alpha --port 5005 --invalid 10 --truncate 25    (terminal 2)
```

Messages in the protocol's layout arrive, with values that follow your rules.
Every 10th one breaks a rule (a warning) and every 25th is cut short (a decode
error), so you also see how problems look. `send` prints which message breaks
what; the monitor shows the same. Works for every protocol, added from a
`.hexpat` or a `.ksy`.

---

## Check that a message has the size the device sends

The device sends messages with 3 items of 4 chunks each, and your protocol
definition gives their size:

```
sirr send alpha --port 5005 --count 1 --max-count 0 --set item_count=3 --set "items[*].chunk_count=4" --keep
```

The command ends with `Saved in ...\sent\alpha@5005\<time>`. The file
`sample-000001.bin` in that folder has the size the protocol gives for that
layout.
Compare it with the size in your protocol definition; open it in ImHex with the same pattern to see the fields
side by side with the values in `sample-000001.json`.

---

## Get warned when a value is out of range

```
sirr rules edit alpha
```

Find the field in the file (every field is listed), remove the `;` before its
lines and fill in the limits:

```ini
[samples[*].value]
min = -400
max = 400
```

Save the file; the terminal tells you at once if a name or a limit is wrong.
Press Enter there when you are done, and restart
`sirr run alpha --port 5005`. From now on, a value outside the range is marked in
the monitor, counted in `Warnings`, and findable later.

---

## A value changed — when exactly, and how often?

```
sirr report alpha
```

In the browser, press `f` and type part of the field's name. Next to the chart is every
change: time, message number, old and new value, and a summary of the most
frequent changes. Click a change to see that message. Press `d` (**As anomalies**) to
step through the changes with `n` / `N`.

---

## What went wrong in the last run?

In the monitor, press `s`: the session is saved, a new one starts without losing a
message, and the screen says how many warnings and errors it holds. `a` lists
them; `n` / `N` step through them, `o` opens them in the browser. (A run you do
not want to keep: `r`, then `y`, moves it to the trash.)

Afterwards, without receiving:

```
sirr review alpha
```

---

## What happened at 14:32?

```
sirr report alpha
```

Type `14:32` in **Go to** and press Enter. The list jumps to the message nearest
that time (on the session's first day); the timeline marks problems around it.

---

## Every message fails to decode

1. Look at the monitor: `PARTIAL: decoding stopped at <field>` names where the
   schema and the message part ways.
2. In the viewer, open the message's bytes: the position where decoding stopped
   is marked.
3. Typical causes: wrong byte order (`meta/endian`), wrong bit order of bitfields
   (add again with `--bit-order lsb`), an array size taken from the wrong field,
   or a message type the schema does not know. `BytesLeft: N bytes left` means
   the schema ends before the datagram: a missing last part (padding, checksum),
   or the datagram of another protocol on the same port (start both together:
   `sirr run x y --port 5005`).
4. Correct the `.ksy` (or the pattern) and replace the protocol's schema:
   `sirr protocol update alpha.ksy`. Old recordings still decode with the
   parser they were recorded with; their bytes are all kept.

---

## Get the values into Excel

```
sirr export alpha --csv --fields header.sequence,samples[*].value --from 09:00 --to 09:30
```

One row per message; `samples[*].value` gives the list of all elements in one
cell. For everything, with errors and original bytes, use `--jsonl`.

---

## Check an old recording against new rules

You changed `protocols\alpha\alpha.rules.ini` and want to know what last
Tuesday's session would have warned about:

```
sirr run alpha --port 5005        (terminal 1)
sirr replay alpha                 (terminal 2: choose last Tuesday's session)
```

`replay` sends to the port the session was recorded on (`alpha@5005`). The
replayed messages are recorded as a new session with the new rules; open it
with `sirr report alpha`. `--from 14:30 --until 14:40` replays only part of it.

---

## Give a recording to a colleague

Copy the session folder, for example
`SIRR-Data\recordings\alpha@5005\20261111-093000`. It contains the messages and
the parser they were recorded with, so on the other computer:

```
sirr report D:\from-colleague\20261111-093000
```

The recording contains the protocol's data: share it only where the protocol may
go.

---

## The same lab every day

```
sirr run meter status --port 5005 --save lab
sirr run alpha --port 5006 --save lab
```

From the next day on, `sirr run --saved lab` starts both lines in one
terminal and one process (`1`, `2`, `3` switch between the runs). `sirr saved`
shows what is saved; `sirr run --saved lab --show` prints the lines as
commands. A test send is kept the same way: `sirr send meter --port 5005
--invalid 10 --save bench`, then `sirr send --saved bench` (all lines of a
saved send go out at the same time). `sirr stop --saved lab` ends the runs
of `lab` from another terminal.

---

## What listens? Stop it from another terminal

```
sirr status
sirr stop --port 5005
```

`sirr status` lists every run of this computer: port, protocol, rules file,
where it came from (a saved run and its line, or ad hoc) and since when.
`sirr stop --port 5005` ends that port's runs exactly as Ctrl+C would: the
session is kept and the port is free again. `sirr stop --saved lab` ends the
runs of a saved run, `sirr stop --all` every run.

---

## Watch a run while it records, and start runs from the browser

```
sirr report
```

A session that `sirr run` records is marked ● and grows while you look: **Follow**
keeps the newest message selected. The top bar says what listens. **Monitor**
(`M`) starts and stops runs and sends, saves a run as a saved run and shows the
`sirr` command each button ran. In VS Code the same screens are in the SIRR
activity bar (see [VSCODE-INSTALL.md](VSCODE-INSTALL.md)). The User Guide has a
[demo in ten minutes](USER-GUIDE.md#demo-in-ten-minutes).

---

## An old data folder (0.18 or before)

Every command stops and says so while the folder has `configs\`. Run:

```
sirr migrate --dry-run
sirr migrate
```

The first shows what will change and changes nothing. Each config becomes a saved
run (`sirr run --saved NAME`), rules files move next to their protocol, and the
old folders go to `.trash`. Recordings stay and still open.

---

## Watch two devices at the same time

Point the second device at another port and give both ports; `1` and `2` switch
between them:

```
sirr run alpha --port 5005,5006
```

Recordings are kept apart (`recordings\alpha@5005\`, `recordings\alpha@5006\`);
the viewer shows both. Each device can also run in its own terminal
(`sirr run alpha --port 5005` and `sirr run alpha --port 5006`).

---

## One port, several message types

The device sends METER, STATUS and WEATHER messages, all to port 5005. Each has
its own pattern. Add each:

```
sirr protocol add meter.hexpat
sirr protocol add status.hexpat
sirr protocol add weather.hexpat
```

Each one says how SIRR recognizes it, for example:

```
Recognized by ID: msg_id = 1; size: 15 bytes
Recognized by no ID check; size: 16 bytes
Recognized by ID: magic = "WX"; size: variable, checked for each datagram
```

Write the rules of each (`sirr rules edit meter` ...), then run them together on
the port:

```
sirr run meter status weather --port 5005
```

Each message goes to the protocol that reads it to its end; each protocol has its
own sessions, rules and counters, and Together (`t`) in the viewer shows them on
one timeline. Datagrams that no protocol reads are kept in
`recordings\port-5005-unmatched\`, with the reason of each protocol, so that you
can look at their bytes and add a protocol for them.

If SIRR answers that it cannot tell two protocols apart, give one of them an ID
check: a field whose value is always the same, written in its pattern after the
field: `std::assert(kind == 0x02, "not a status message");`. Add the
protocol again and run once more.

---

## Test scenarios with the same protocol

The same packet layout, different expectations: for example normal operation
and a stress test with wider limits. Each scenario is a rules file of the
protocol, `protocols\alpha\<scenario>.rules.ini`, chosen with `--rules`:

```
sirr rules copy alpha stress
sirr rules edit alpha --rules stress
sirr send alpha --port 5005 --rules stress --invalid 10
sirr run alpha --port 5005 --rules stress
```

`sirr rules copy` makes `stress.rules.ini` as a copy of `alpha.rules.ini`
(`--from OTHER` copies another rules file of the protocol); changing one never
changes the other. The session's
`session.json` names the rules file it ran with.

---

## The protocol got a new version

```
sirr protocol update alpha-v2.ksy --name alpha
```

The new schema replaces the old one (kept in `protocols\alpha\backups\`); the
rules stay. The command lists the fields added and removed and checks every
rules file of the protocol; fix what it reports with `sirr rules edit alpha`.
Recordings made before still open with their own parser. (`protocol add` refuses
a protocol that exists, so nothing is replaced by mistake.)

---

## After a power cut

Start the monitor as usual. A session that was interrupted is repaired and
named in the startup output ("Repaired a session that had not been shut down
properly"). Every message that had been counted as recorded is there; the
viewer marks the session as "not shut down properly" and shows its length as
"≥".

---

## The disk is filling up

Each protocol on each port (`recordings\alpha@5005\`) keeps all its sessions
within `max_total_size_mb` (10 GB by default; `SIRR-Data\settings.ini`, or
`sirr protocol edit alpha` for one protocol); when a new file is needed, the
oldest whole sessions are removed first. Lower the limit, or move old sessions
elsewhere: the viewer opens a session folder wherever it is.
