# SIRR — User Guide

SIRR (**S**end, **I**nspect, **R**ecord, **R**eplay) shows what a device sends over UDP while it sends it, keeps every
message it received, and lets you look back at them later. It understands a
message format from a Kaitai Struct schema (`.ksy`) or an ImHex pattern
(`.hexpat`), so you never write code for a new protocol.

This guide follows the way you use it: install, try the demo, add your own
protocol, monitor, look back, send test messages and play recordings again.
The [demo in ten minutes](#demo-in-ten-minutes) shows every part once. For
short recipes ("how do I…") see [USE-CASES.md](USE-CASES.md).

| You want to… | Command |
| --- | --- |
| watch a device live | `sirr run alpha --port 5005` |
| see what arrives before the format is known | `sirr run --port 5005` |
| teach the program a new message format | `sirr protocol add alpha.hexpat` |
| change a format you added | `sirr protocol update alpha.hexpat` |
| remove a format | `sirr protocol delete alpha` |
| see which protocols you have | `sirr protocol list` |
| say which values are expected | `sirr rules edit alpha` |
| send test messages without the device | `sirr send alpha --port 5005` |
| keep a command for every day | `sirr run alpha --port 5005 --save lab`, then `sirr run --saved lab` |
| see what listens, stop it from another terminal | `sirr status`, `sirr stop --port 5005` |
| `s` or `r` for a run in another terminal or in VS Code | `sirr session save --port 5005`, `sirr session reset --port 5005` |
| start and stop runs from the browser | `sirr report`, then **Monitor** (`M`) |
| use SIRR from VS Code | the SIRR extension ([VSCODE-INSTALL.md](VSCODE-INSTALL.md)) |
| move a data folder of 0.18 or before | `sirr migrate --dry-run`, then `sirr migrate` |
| play a recording again | `sirr replay alpha` |
| look at what was recorded, in the browser | `sirr report alpha` |
| list the problems of a recording, in the terminal | `sirr review alpha` |
| hand data to another tool (Excel, jq, Python) | `sirr export alpha --csv --fields …` |
| throw away a recording | `sirr session delete alpha@5005/20261124-145800` |
| find a file SIRR wrote | `sirr open exports` (or `recordings`, `protocols`) |
| check the installation | `sirr --self-test` |

`sirr` alone lists the commands; `sirr COMMAND --help` explains one.

---

## 1. Installing

### On Windows (the user package)

1. Copy `sirr-<version>-windows-x64.zip` to the computer and extract it.
2. Double-click `install.cmd` (or run it in a terminal).

That is all: no administrator rights, no Python, no Java, no network needed. The
installer puts the program in `%LOCALAPPDATA%\Programs\SIRR`, adds it to
your PATH and checks itself. It ends with:

```
  OK    python       Python 3.14.10 (...)
  OK    packages     kaitaistruct 0.11, PyYAML 6.0.3, rich
  OK    data folder  C:\Users\you\SIRR-Data (2 protocols)
  OK    decoding     the demo message decodes
  OK    rules        24 fields read from the demo schema
  OK    compiler     ...\kaitai-struct-compiler.bat compiles the demo schema
  OK    network      a UDP port can be opened (...)
Self-test passed.
```

Then **open a new terminal** (Windows Terminal, PowerShell or Command Prompt;
an old one does not know the new PATH yet).

- **Updating:** run the new package's `install.cmd`. Your protocols, rules and
  recordings are not touched. If SIRR still runs (runs, sends and replays that VS Code
  started keep running after VS Code closes), the installer lists them and asks
  whether to stop them (`[y/N]`): `y` stops them (each session is closed and kept)
  and updates; Enter changes nothing. Close VS Code before updating.
- **Removing:** `install.cmd -Uninstall`. The data folder stays.

### On a developer machine

See the [README](../README.md#install): `pip install -e ".[dev]"` in a
virtual environment, plus the Kaitai Struct compiler for adding protocols.

---

## 2. Trying the demo

The program comes with a made-up "demo" protocol, so you can try everything
before touching your own data. A second one, `demo_with_rule`, is the same format
with its rules filled in, to see what rules do (section 4):
`sirr run demo_with_rule --port 5001` with `sirr send demo_with_rule --port 5001 --invalid 10`.

In one terminal:

```
sirr run demo --port 5000
```

The port is where the device sends to; you give it every time, and no file
remembers it for you. The monitor fills the terminal and says `NO DATA`:
nothing is sending yet. To try it without a device, a developer can send demo
traffic with `sirr send demo --port 5000` in a second terminal (section 10).
The rules of `demo` are switched off, so these values are random and
`--invalid` is refused there; `sirr send demo_with_rule --port 5001 --invalid 10`
breaks rules on purpose.

Press `q` to quit. The last lines name the **session** that was recorded and
how to look at it:

```
Session: C:\Users\you\SIRR-Data\recordings\demo@5000\20261111-093000
View it: sirr report "C:\Users\you\SIRR-Data\recordings\demo@5000\20261111-093000"
```

---

## Demo in ten minutes

This demo uses every part of SIRR with the two demo protocols. You need the
installed program (section 1), three terminals and Chrome or Edge. Every
command can be typed as shown. The demo ports 5000 and 5001 are examples: use
two other ports when a program on your computer already holds them (macOS
uses 5000 for AirPlay).

**0. A fresh data folder (1 minute).** A new data folder keeps the demo apart
from your own protocols. In **each** terminal, name it before you start:

```
set SIRR_DATA=%TEMP%\sirr-demo              (Command Prompt)
$env:SIRR_DATA = "$env:TEMP\sirr-demo"      (PowerShell)
export SIRR_DATA=/tmp/sirr-demo             (macOS, Linux)
```

```
sirr protocol list
```

SIRR makes the folder on first use and lists `demo` (rules switched off) and
`demo_with_rule` (the same format, rules filled in). No port is stored: the
commands give it.

**1. Two saved runs (1 minute).** Keep the two runs as the saved run `lab`:

```
sirr saved add lab demo --port 5000
sirr saved add lab demo_with_rule --port 5001
sirr saved
```

`sirr saved add` checks each line and starts nothing. Make the saved send in
the same way (terminal 2):

```
sirr saved add bench send demo_with_rule --port 5001 --count 6000 --rate 20 --invalid 10
```

**2. Listen (terminal 1).**

```
sirr run --saved lab
```

Both runs start in one terminal; `1` and `2` choose the one shown. The screen
says `NO DATA`: nothing is sending yet.

**3. Send (terminals 2 and 3).** Terminal 2 sends to port 5001: every 10th
message breaks a rule.

```
sirr send --saved bench
```

Terminal 3 sends to port 5000. The `demo` protocol has no active rules, so the
values are random:

```
sirr send demo --port 5000 --count 6000 --rate 20
```

In terminal 1, press `2`: fields change, the header counts `Warnings`, and
each warning stands next to its field. Both senders end by themselves after 5
minutes; Ctrl+C ends one earlier.

**4. See what listens (a fourth terminal).**

```
sirr status
```

It lists the two ports, the protocols, `lab.run line 1` and `line 2` as their
origin, and since when.

**5. The viewer (3 minutes).** In the fourth terminal:

```
sirr report
```

The browser opens the list of recordings. The top bar says what listens:
`● lab: 5000, 5001`. Then:

1. Open `demo_with_rule@5001` and its newest session. It is marked ● and grows
   while you look. **Follow** keeps the newest message selected; click another
   message to pause (the button counts the new ones).
2. Press **Field** (`f`), type `sequence` and press Enter: a chart over the
   whole session and every change of the field.
3. Press **What changes** (`w`): the fields that change most, first. Fields
   that never change are hidden.
4. Press **Together** (`t`): the sessions of port 5000 and 5001 on one timeline
   with a lane for each. Choose a message to see what the other run received
   within 2 seconds.
5. Press **Monitor** (`M`): what listens (Stop and Save…), the saved runs
   `lab` and `bench` (▶ start, ■ stop), recent runs, "listen on a port…" and
   the form to send. The line under the panel shows the `sirr` command each
   button ran.

**6. Stop (1 minute).**

```
sirr stop --all
```

The runs end as with Ctrl+C: the sessions are kept and the ports are free.
Terminal 1 ends. In the viewer the sessions are no longer marked ●.
`sirr stop --port 5001` ends one port, `sirr stop --saved lab` the runs of
`lab`.

Then take data out and look at it:

```
sirr export demo_with_rule@5001 --csv --fields header.sequence,status.mode
sirr open exports
```

**7. The same in VS Code (3 minutes).** Install the extension (see
[VSCODE-INSTALL.md](VSCODE-INSTALL.md)) and set `sirr.python` to the Python
that runs SIRR. Set `sirr.dataFolder` to the demo folder
(`%TEMP%\sirr-demo`), so VS Code and the terminal use the same data.

1. Press the SIRR icon in the activity bar. The views are **Protocols**,
   **Monitor**, **Send** and **Recordings**. The status bar says
   `SIRR · nothing listens`.
2. In **Monitor**, *Ports* shows the lines of the saved run `lab` (its name
   beside it); press ▶ on *Ports* (with several saved runs, ▶ on `lab`). Both
   lines become ● "listening", and
   each port opens its live view in an editor tab (setting
   `sirr.openLiveOnStart`). The status bar changes to `SIRR ● lab: 5000, 5001`;
   a click on it, or on a ● line, opens the live view too.
3. In **Send**, the saved send `bench` is the target `→ 127.0.0.1:5001` (its
   name beside it), with the protocol `demo_with_rule  20/s` under it. Click the
   protocol: a send form opens in
   an editor tab with every option of `sirr send`, the command line it runs and
   the next messages it will make. Set *Every Nth message breaks one rule* to
   `5`: the preview marks every fifth message. Press **▷ Start sending**; the
   live tab of the port shows the messages, every fifth with a warning.
4. Each port's live tab is a session tab: a timeline, the messages (each row
   says what changed, or the warning), and on the right **Rule hits** and the
   selected message with its changed fields (the old value beside the new one)
   and its broken rules in red. A click on a message stops following; "↓ N new"
   (or End) follows again. Keys while the tab has the focus: `n` / `N` the next
   or previous anomaly, `a` anomalies only, `g` go to a number or a time, `f`
   chart a field, `w` What changes, `d` changes as anomalies, `t` Together, `p`
   the bytes. The chart, every change and What changes are in **SIRR: Field** in
   the panel (Ctrl+J). The secondary side bar (**SIRR Details**) shows only extra
   information about the session: its command, saved line, rules file, time.
5. Drag and drop. Drag the protocol `demo` from **Protocols** onto
   empty space in **Monitor**: one input box asks the port (a button
   in it changes the rules file) and shows the command line; Enter starts the
   run; it shows under *not saved*. Drag it onto the saved run `lab`, one of
   its lines or its "Add a line": the line is added to `lab`. Dropped on a run that is not saved,
   SIRR asks before it restarts the port with both protocols. In **Send**,
   "Send to a port…" asks `host:port` and makes a target (`→ 203.0.113.7:5005`);
   drag one or more protocols onto it: each one is a row under the target,
   at 10 messages per second. ▷ on a protocol sends that protocol; ▷ on the
   target sends all its protocols; ■ on the target stops them all. Dropped on
   the empty space of **Send**, an input box asks `host:port` first. Each
   target is kept as a saved send (`sirr send --saved 203-0-113-7-5005`). A
   protocol's right-click menu does the same as a drop: Listen on a port with
   this protocol…, Send with this protocol….
6. Under **Protocols**, right-click `demo_with_rule` → Copy this protocol… and
   name the copy `demo-bad`: `sirr protocol copy` makes a variant to change
   without touching the original. New rules file (a copy)… in the same menu
   makes another rules file to run with `--rules NAME`; "Add protocol" adds
   a `.hexpat` or `.ksy` from a file.
7. Open the Output channel **SIRR** (*View → Output*): it shows the command
   line of every button pressed. What you press you can also type.
8. Press ■ on *Ports* (`lab`; or *Stop every run*). Right-click a session under
   **Recordings**: Open, Together, Replay… (the range in one input box),
   Export… (one choice; the file goes into the exports folder). Open the
   rules file of `demo_with_rule` under **Protocols**: hover a field for its
   type and values; above each rule, its warnings in the latest session (a
   click opens the session with only those messages); a misspelt field gets a
   squiggle at save and Ctrl+. fixes it. *Help → Welcome* has the walkthrough
   "Get started with SIRR".

When you are done, `sirr stop --all` and delete the demo folder.

---

## 3. Adding your protocol

You have a description of the messages: a Kaitai schema (`alpha.ksy`) or an
ImHex pattern (`alpha.hexpat`). Give it to the program once:

```
sirr protocol add alpha.hexpat --port 5005
```

```
Converted alpha.hexpat (2 assumptions to review in ...\protocols\alpha\alpha.report.md)
Installed ...\protocols\alpha\alpha.ksy and generated its parser ...\protocols\alpha\parser\alpha.py
Recognized by no ID check; size: variable, checked for each datagram
Created the rules template ...\protocols\alpha\alpha.rules.ini (57 fields, all commented out)
Ready: sirr run alpha --port 5005
```

What happened:

| Step | Result |
| --- | --- |
| An ImHex pattern is converted to a Kaitai schema | `protocols/alpha/alpha.ksy`, with a report of everything the conversion assumed |
| The Kaitai compiler checks the schema and makes a parser | `protocols/alpha/parser/` |
| A rules template is created (only if there is none) | `protocols/alpha/alpha.rules.ini`: every field, switched off |

Now `sirr run alpha --port 5005` monitors it. A protocol is its format and its
rules; it does not know a port. The port is where the device sends to, and
you give it on the command line every time.

- **The name** is the file name; `--name beta` chooses another.
- **The port** given to `protocol add` only fills in the command printed at
  the end; nothing stores it.
- **Recognized by** tells how SIRR can tell this protocol's messages from
  others: its ID checks and its size. An ID check is a field whose value is
  always the same, wherever it is in the message. Write it in the pattern
  after the field, in the same struct:
  `std::assert(kind == 0x02, "not a status message");`. It becomes
  `valid` in the schema. It matters when the device sends several message
  types to one port:
  - **You monitor only one of them** (`sirr run meter`): SIRR gives meter only
    the datagrams that meter reads to the last byte. Each other datagram goes to
    a second recording, `port-5005-unmatched`, with the reason (for example
    `meter: 3 bytes left`). The screen shows it as a second run (press `2`): the
    latest such datagram as bytes, `0x44 0x4d ...`, with the bytes that changed
    in color. Your recording holds only your messages, numbered #1, #2, #3...
    `NO DATA` means "no message of this type".
  - **With an ID check**, SIRR also knows a broken message of your type (the
    ID is right, the rest cannot be read): it is an error in your recording and
    is shown. A message of another type fails the ID check and goes to
    `port-5005-unmatched`.
  - **Without an ID check**, SIRR cannot tell a broken message from a message
    of another type: both go to `port-5005-unmatched`, each with its reason.
  - **You monitor several of them together** (`sirr run meter status`): see
    "Several message types on one port" below; the same rules apply.
- **Messages filled to a fixed size.** If the device always sends, say, 1000
  bytes and only the first part is meaningful (its size depends on counts),
  end the struct with `padding[1000 - $];` (`$` is the current offset; write it
  after the bitfields, not inside one). The rest is skipped and not shown;
  *Recognized by* then says `size: 1000 bytes`. `u8 fill[1000 - $];` works too
  (ImHex highlights it), but it becomes a field of hundreds of elements.
- **The field under the mouse in VS Code's Bytes view:** `sirr
  protocol add` and `update` also make a second parser of the same schema with
  field positions (`protocols/alpha/parser-pos/`); with it the Bytes view names
  the field that holds the byte under the mouse. The monitor never uses it.
  A protocol added with an earlier SIRR has none: run
  `sirr protocol update alpha.hexpat` (or the `.ksy`) once. Until then the
  Bytes view works as before, without the label. If the Kaitai compiler cannot
  make it, the protocol is installed all the same and the command says so in a
  note.
- **A new version of the format:** `sirr protocol update alpha.hexpat`
  replaces the schema and the parser (`add` refuses a protocol that exists
  already, so nothing is replaced by mistake). The old schema is kept in
  `protocols/alpha/backups/`. Your rules and recordings stay as they are. The
  command tells which fields were added or removed and checks your rules
  against the new format:

  ```
  Fields added (1): status.level
  Fields removed (1): status.reserved
  Rules alpha.rules.ini: 1 problem found
    line 12   [status.reserved]  no such field in the schema
    fix them with: sirr rules edit alpha
  ```
- **Removing a format:** `sirr protocol delete alpha` lists what goes and asks
  `Delete protocol alpha? y/N`. The protocol's folder, rules included, is moved
  to `SIRR-Data\.trash\` (not deleted for good: it can be copied back).
  Recordings stay and can still be opened.
- **Bit order.** Bitfield members are taken to start at the most significant
  bit. If ImHex shows your pattern's bitfields the other way round, add with
  `--bit-order lsb`.

### When a pattern cannot be converted completely

ImHex patterns can do things a Kaitai schema cannot express. Then no parser is
made, and the command says exactly which lines:

```
alpha.hexpat could not be converted completely; no parser was made:
  line 8: not converted: union Value { u32 i ; float f ; } ;
The draft and its report are in ...\protocols\alpha\draft.
Complete ...\draft\alpha.ksy (remove its TODO markers) and run: sirr protocol add ...\draft\alpha.ksy
```

Open the draft, complete it at every `TODO(hexpat2ksy)` marker, delete the
markers, and add the draft as shown. Until the markers are gone, the program
refuses it. `sirr protocol list` shows such a protocol as
"draft needs completing".

### When the compiler rejects a schema

Nothing is installed and the previous version keeps working. The compiler's
message is printed; correct the `.ksy` and add it again.

---

## 4. Saying which values are expected (rules)

A rule says what a field should hold. A value outside it gives a **warning**:
the message is still decoded and recorded, but it is marked, counted and easy to
find later.

The template made by `protocol add` already lists every field with what it can
hold, each switched off with `;`:

```ini
; status.mode   enum operating_mode: idle (0), standby (1), running (2), fault (3)
;[status.mode]
;expected = idle, standby, running, fault

; samples[*].value   s4: -2147483648 … 2147483647
;[samples[*].value]
;min =
;max =
```

To switch a rule on, remove the `;` in front of its lines and fill it in:

```ini
[status.mode]
expected = idle, running

[samples[*].value]
min = -400
max = 400
```

| Key | Meaning |
| --- | --- |
| `expected` | allowed values, separated by commas: enum names or numbers, `true`/`false`, integers (decimal or `0x` hex), bytes as hex |
| `min`, `max` | inclusive limits for numbers (enums use their number) |
| `never_decreases = true` | the value must not be smaller than in the previous message (equal is fine): a timestamp or a counter that goes back gives a warning |

`samples[*].value` means every element; `samples[2].value` only the third.

**Rules that depend on other fields.** Sometimes the right value depends on
another field: a flag must be set only while the device runs. Give each case a
section with a label after `#` and a `when` condition:

```ini
[status.active #working]
when = status.mode in (running, standby)
expected = true

[status.active #resting]
when = status.mode not in (running, standby)
expected = false

[samples[*].value #temperature]
when = samples[*].kind == temperature and
       status.fault == false
min = -40
max = 125
```

| In a condition | Meaning |
| --- | --- |
| `==` `!=` | equal, not equal (enum names or numbers, numbers, `true`/`false`) |
| `<` `<=` `>` `>=` | compare numbers (an enum uses its number) |
| `in (A, B)`, `not in (A, B)` | one of the values, none of them |
| `and`, `or`, `not`, `( )` | join comparisons |

- Every rule whose condition is true is checked. If no rule of a field
  applies, the field is not checked in that message.
- There is no "otherwise": write the other case yourself, as above with
  `not in`.
- `[*]` in a condition is the same array element as in the section name.
- If a field of the condition is not in the message, the rule is skipped.
- The warning says which condition was true:
  `status.active: False: expected true (when status.mode in (running, standby))`.

`sirr rules check alpha --table` shows the rules of every field as a table,
to review them: one column per condition field, one row per case. The check
also says when two rules contradict each other, when a combination of values
has no rule (a note) and when a condition can never be true (a warning).
The combinations no rule covers are rows of the table too: `gap`, with the
condition values, and "not checked".

In VS Code the same tables are a preview beside the rules file: open the file
(Protocols → the rules file) and click the preview button in the editor's
title bar ("SIRR: Open Rules Preview to the Side"). The tables change when you
save and while you type; the gaps are marked in the warning colour, and a click
on a row goes to its rule. VS Code's Outline and the breadcrumbs list the
fields of the file with their rules and gaps.

**Editing.** `sirr rules edit alpha` opens the file in your editor: the
program Windows opens `.ini` files with (Notepad, unless you chose another one
with "Open with" → "Always"). Every time you save, the terminal checks the file
and says what is wrong and where; press Enter there when you are done:

```
Opened C:\Users\you\SIRR-Data\protocols\alpha\alpha.rules.ini in your editor.
Every save is checked here. Press Enter when you are done.
12:04:31  saved: 2 problems found
            line 14   [status.mdoe]  no such field in the schema (did you mean status.mode?)
            line 22   [samples[*].value]  max 3000000000 is outside what a s4 can hold (-2147483648 … 2147483647)
12:05:10  saved: OK: 3 rules active

Done.
```

With the environment variable `VISUAL` or `EDITOR` set (for example
`code --wait`), that editor is used instead: the file is checked when it
closes, and if something is wrong you are offered to open it again.

You can also edit the file with any editor and check it afterwards with
`sirr rules check alpha`. Rules take effect the next time you start
`sirr run`.

---

## 5. Monitoring

```
sirr run alpha --port 5005
```

The name and the port are required: `sirr run` alone lists your protocols and
shows an example, and `sirr run alpha` without a port prints the command and
the ports alpha was recorded on, instead of guessing which one you meant.

The screen shows the latest message:

- **The header:** `RECEIVING` or `NO DATA` (nothing arrived for 5 seconds),
  counters (received, decoded, errors, dropped, warnings, recorded), the message
  rate, the time and sender of the latest message and the latest decoding error.
- **The fields:** every field of the latest message, nested as in the schema.
  Enums show as `name (value)`; bitfield bytes show their raw bits as well;
  long arrays start collapsed.
- **Changes** are highlighted and fade after four screen refreshes without a change (0.16 s at 25 Hz).
- **Warnings** stand next to their field.
- A message that cannot be decoded completely is shown up to where decoding
  stopped, marked `PARTIAL: decoding stopped at <field>`.
- A message must be read **to its last byte**. If the schema ends before the
  datagram does, those bytes are not described by the schema: either the
  schema misses a part (padding, a checksum, a last field) or the datagram is
  of another message type. Without an ID check, the datagram goes to
  `port-5005-unmatched` with the reason `alpha: 4 bytes left`. With an ID check
  that it passes, it is a decoding error of alpha, `BytesLeft: 4 bytes left:
  the schema ends at byte 12 of 16`, with the fields read shown.
- If the device sends other message types to the same port, alpha's recording
  holds only the datagrams that alpha reads to the last byte (with an ID
  check, also its broken messages); the others are in `port-5005-unmatched`
  (press `2`), each with its reason (see section 3).
  Start the protocols together (`sirr run x y --port 5005`) and SIRR gives
  each type its own recording.

| Key | Action |
| --- | --- |
| `↑` `↓` / `k` `j` | move the cursor |
| `Tab` / `Shift+Tab` | next / previous array or structure |
| `.` / `,` | next / previous changed field |
| `PgUp` `PgDn`, `Home` `End` | scroll by page, start, end |
| `Space` / `Enter` | open or close the array under the cursor |
| `e` / `c` | open or close all arrays |
| `s` | save: end this session, keep it, start a new one, and say what it holds |
| `a` | list the problems (anomalies) of the session saved last; `a` again goes back |
| `r` | reset: after `y`, end this session, move it to the trash and start a new one |
| `1`–`9` | show another run, when several run together (below) |
| `q` or `Ctrl+C` | quit (`q` asks whether to keep the session) |

The same key does the same thing in the terminal, in VS Code and in the browser
viewer; [KEYS.md](KEYS.md) lists them all. `n` / `N` (the next and the previous
anomaly) work where there are anomalies: in the anomaly list (`a`), not in the
live view.

**Keeping a session.** After `q` you are asked:

```
Keep this session (1240 messages, 2 min)? n moves it to the trash [Y/n]
```

Enter keeps it. `n` moves it to the trash, `SIRR-Data\.trash\` (the one trash, also of
`sirr session delete` and `sirr protocol delete`), into
`.trash\<time>-alpha@5005-<session>\recordings\alpha@5005\<session>\`. The sessions of
`alpha@5005` there are the first to go when its disk limit is reached; until then you can
move the `<session>` folder back into `recordings\alpha@5005\` to keep it. Ctrl+C never
asks: the session is kept. A session in which nothing arrived is removed by itself.

**Several runs together.** Two devices of the same type on two ports, or
several message types on one port: monitor them in one terminal.

```
sirr run alpha --port 5005,5006
sirr run meter status weather --port 5005
```

Every protocol named goes on every port named. The top line lists the runs
(`alpha@5005`, `alpha@5006`) with their state, rate, warnings (⚠) and errors
(✗); `1`, `2`, `3` choose the one shown. `s` and `r` start new sessions for all of
them at the same moment, and `q` asks once for all of them. Each keeps its own
rules and sessions.

**Several message types on one port.** If the device sends all its message types
to one port, add each protocol and run them together on that port:

```
sirr protocol add meter.hexpat
sirr protocol add status.hexpat
sirr run meter status --port 5005
```

```
Port 5005 is shared by meter, status: SIRR selects the protocol of each datagram
```

SIRR opens the port one time and selects the protocol of each datagram:

1. A protocol can get a datagram only if it reads the datagram without an error
   and to its last byte (counts and lengths come from the datagram itself).
2. If more than one can, a protocol with an ID check (see *Recognized by* in
   section 3) wins over one without.
3. If more than one is still left, SIRR does not guess: the datagram goes to
   none of them. It is kept with the unmatched datagrams as `Ambiguous: meter and
   status both read this datagram to its end, and no ID check decides`.
4. If none can, the datagram is recorded as it is, in the extra session
   `port-5005-unmatched` (shown as one more run, `recordings\port-5005-unmatched\`),
   with the reason of each protocol.

Before it opens the port, SIRR gives sample messages of each protocol to this
selection. If a sample of one protocol goes to another one, SIRR does not start
and tells which two it cannot tell apart: add an ID check to one of them
(`std::assert(field == value, ...)` in its pattern), or send them to different
ports. The samples are small, medium and large (arrays of up to 3, 20 and 200
elements). Two protocols without an ID check whose sizes can be equal also give
a `Note:` at start: some of their datagrams may be ambiguous. Protocols on one port must also listen on the same address (`bind_ip`, section 8).

With large schemas this check can take seconds. SIRR keeps its result in
`SIRR-Data\.cache\checks\`, so the next start of the same protocols on the same
port is fast; after `sirr protocol update` (or a new SIRR version) the check runs
again. One line at start tells which it was:

```
Check of udp/5005 (meter, status): 2.41 s
Check of udp/5005 (meter, status): kept result
```

A sample that would not fit in one datagram (more than 65,507 bytes, as with
nested arrays of 20 or 200 elements) is not sent by a device either: SIRR stops
making it as soon as it is larger, and makes no larger samples of that protocol,
so this costs a fraction of a second. In VS Code, a start that takes more than a second
shows `SIRR: starting udp/5005…` until it listens. A start from VS Code or the
viewer waits at most 30 s; a run that needs longer goes on starting and shows in
Monitor when it listens.

**Saving the command.** A lab with several ports is typed again every day.
Add `--save lab` once: the command starts as usual and its arguments are kept
as one line in `SIRR-Data\saved\lab.run`:

```
sirr run meter status --port 5005 --save lab
sirr run alpha --port 5006 --save lab
sirr run --saved lab                 (both lines, in one terminal)
sirr run --saved lab --show          (prints the lines as commands, starts nothing)
sirr saved                           (lists the saved runs and sends)
sirr saved add lab meter --port 5009   (adds a line without starting)
sirr saved remove lab 2              (removes line 2; without a number, the file)
```

A saved file holds command lines, nothing else: every line also works typed
as it is. A line whose protocol or rules file is gone stops the start and
names the line. `sirr run alpha` without a port also lists the saved runs
that use alpha.

**Before the format is known.** `sirr run --port 5005` without a protocol
listens and records every datagram of the port in `recordings\port-5005-unmatched\`;
the screen shows the latest datagram as bytes, with the bytes that differ from
the one before in color, the sender and the size, and `NO DATA` as usual. SIRR
does not try your protocols on these datagrams and does not guess one. The
screen says so: `udp/5005 · no protocol · datagrams are recorded as bytes`.
Use it to see whether a device sends at all, from where, and how many bytes,
or to find the port it really sends to (`--port 5005,5006` listens on both).

**From another terminal.** `sirr status` shows every run that listens on this
computer (port, protocol, rules, where it came from, since when). `sirr stop
--port 5005` ends the runs of that port exactly as Ctrl+C in their terminal
would: the session is kept and the port is free again at once. `sirr stop
--saved lab` ends what the saved run started, `sirr stop --all` everything. A
run that crashed or was killed is not listed; its entry is removed. To add a
protocol to a port that listens, stop it and start again with both protocols.

Nothing is lost while you look around: reception, decoding and recording run on
their own, whatever the screen does.

### Saving, resetting, and looking at the problems (`s`, `r`, `a`)

Every message is written to disk as it arrives; these keys decide where one
recording ends.

- `s` **saves**: it closes the current session, keeps it and starts the next one
  immediately; no message is lost or recorded twice. The screen stays live and
  says what the saved session holds:
  `Saved 20261119-101500: 12 warned, 2 errors, 0 dropped · a: its anomalies`.
- `r` **resets**: it asks `Discard this session (240 messages)? y/N`. `y` closes
  the session, moves it to the trash, `SIRR-Data\.trash\` (as `n` after `q` does), and
  starts the next one; any other key keeps it. The run's sessions in the trash are removed
  first when its disk limit is reached; until then, move one back to keep it.
- `a` lists the **anomalies** of the session saved last, in time order: rule
  warnings, decoding errors and dropped messages. For each message you see its
  fields (with what changed highlighted), its warnings or where decoding
  stopped, and the file it is stored in.

With several runs, `s` and `r` act on all of them at the same moment.

A run that has no terminal of its own (started from VS Code or the browser, or in another
terminal) gets the same two actions as commands:

- `sirr session save --port 5005` does what `s` does, for every protocol on port 5005 and
  its unmatched session at the same moment. It writes for each run the session that ended,
  its messages, and the next session.
- `sirr session reset --port 5005` does what `r` does. It asks
  `Discard the sessions of udp/5005 (alpha@5005)? ... y/N` first; `--yes` does not ask.
  Without a terminal it needs `--yes`.

The running process reads the request within half a second and keeps receiving while it
switches. When nothing listens on the port, the command says so and changes nothing.

| Key | Action |
| --- | --- |
| `n` / `N` | next / previous anomaly |
| `.` / `,` | next / previous changed field of the message shown |
| `o` | open the session in the browser viewer |
| `a` or `q` | back to the live view |

`sirr review alpha` lists the sessions of `alpha` to choose from (Enter takes the
newest) and shows the same list, without receiving anything. `review <session
folder>` does it for any session.

A session you do not need goes with `sirr session delete alpha@5005/20261124-145800`
(or its folder). It lists the session and asks `Move session ... to the trash? y/N`;
the folder is moved to `SIRR-Data\.trash\`, the same trash as `r` and `n` after `q` (not
deleted for good: it can be copied back; the disk limit of its run removes it first). A
session that is being recorded now is refused: stop the run first.

---

## 6. Looking back: the browser viewer

```
sirr report alpha
```

opens the sessions of `alpha` in Chrome or Edge (`alpha@5005`: the sessions of
one port). `sirr report` alone lists all recordings; `--no-browser` only
prints the address. The viewer is served by the program on this computer
only (127.0.0.1, with a random key in the address); nothing is loaded from the
internet. Press Ctrl+C in the terminal to stop it. The same server starts and
stops runs and sends for the viewer's Monitor screen (below) and for the VS Code
extension.

What you can do there:

- **Find a moment.** A timeline of the whole session marks warnings, errors and
  dropped messages; click to go there. **Go to** takes a message number
  (`#1200`) or a time (`12:31:05`). The message list shows the time of day of
  every message; `n` / `N` jump between anomalies, and **Anomalies** (`a`)
  keeps only them. Switch a kind off (Warnings, Errors, Dropped) to hide its
  messages from the list, the timeline and `n` / `N`.
- **Read a message.** Its fields, with what changed since the previous message
  highlighted and the value it had before; its warnings or where decoding stopped; its bytes as a hex dump
  (copy them as a hex stream, a hex and ASCII dump, a hex dump, a C array or an
  escaped string).
  **Find a field** marks the fields whose name contains a text.
- **Same moment in.** When other runs were recording at the time of the
  message (for example `sirr run meter status --port 5005`), its detail lists them with their
  nearest message: `status #7 14:02:31.402 12 ms later`. Click one to open that
  session at that message.
- **Together.** When other runs recorded at the same time (for example
  `sirr run meter status weather --port 5005`), press `t` (or **Together**): one timeline with
  a lane per run and one list of all their messages in time order. Click a
  run's name on the timeline to hide or show its messages. Choose a message (in
  the list, on the timeline, or with `↑` `↓`): it opens with the messages the other
  runs received at that moment (within 2 seconds) beside it, each with its
  fields. It opens at the message selected in the session, and keeps the chosen
  message while a running session grows. **Open in its session** opens one of
  them on its own; `t` or `Esc` goes back.
- **What changes.** Press `w` (or **What changes**): every field of the session
  by how often it changed, most first, with when it first and last changed and a
  small chart of when. In a large structure this finds the few fields that move
  among hundreds that do not; **Least first** turns it round (rarely changing
  fields such as states are often the interesting ones). It is a tab of the field
  panel: click a field and the **Field** tab charts it; the **What changes** tab
  (or `w`) brings the list back as you left it, and `w` again returns to the
  chart. Drag the panel's edge to make it bigger. To look at one moment, drag on
  the timeline over it: the list then counts only that range (a click on the
  timeline still chooses a message).
  In the detail, each field shows the same count (×N), and **Hide unchanging**
  hides the fields that never change (a field with a warning always stays).
- **Follow a field over time.** Press `f` (or **Field**, or "chart" next to a
  field) and type part of its name: you get a chart over the whole session and every
  change it made: when, in which message, from what to what, and the most frequent
  changes (`idle (0) → running (2)`). Rule limits are drawn on the chart and
  warned values are red. For an array, choose all elements (`[*]`) or one.
- **Treat changes as events.** With **As anomalies** (`d`) on, the messages in
  which the chosen field changed are marked like anomalies, so `n` / `N` visit
  them.

`?` lists the keyboard shortcuts; they work everywhere except while you type in
a text box. The panes can be resized by dragging their borders, and ◐ switches
between the dark and the light theme.

### Starting and stopping from the viewer

The **Monitor** button (or `M`) shows what listens on this computer, the
saved runs and sends, the recent runs and a form to listen on a port. Each
button does what the command of the same name does (Stop, Save…, ▶ start,
■ stop, ✕ remove, Start sending) and the line under the panel shows the
command it ran, so the terminal is never a mystery. A click on a running run
opens its live session.

### A session that is running now

Open `sirr report` while `sirr run` records: the session is marked ● in the
lists and shown as *running*. New messages appear within a second; **Follow**
keeps the newest one selected, and choosing another message pauses following
(the button counts the new messages; click it to follow again). A chart or
What changes that is open grows with the session. The top bar always shows
what listens on this computer, as `sirr status` does: `● lab: 5005, 5006 ·
ad hoc: 5009`, or "nothing listens".

### VS Code

The SIRR extension puts the same screens into the VS Code activity bar:
**Protocols**, **Monitor** (what listens and the saved runs),
**Send** and **Recordings**, a status bar item with what listens (a click: open
a live tab or stop a port), and an Output channel **SIRR** with the command line
of every button. A session (recorded or live) opens in a session tab of VS Code:
the messages with what changed, Rule hits, the selected message; the field
charts are in **SIRR: Field** in the panel; Together opens its own tab. In
SIRR Field, What changes lists the fields that change most first, with the
message number and the time of the first and the last change; the fields that
never changed are in one row that opens. Beside a chart, the list of changes
has its transitions as chips (a click shows only those changes); click a change
to select its message, then Shift+click another one: both stay marked and the
line below the list gives the time between them ("#5,790 → #6,028 · 23.8 s ·
238 messages · 31 changes between"); ✕ or a plain click removes the mark. Drag
the edge between the chart and the list to make the list wider. A drop
asks only the port; a send opens its form at once. A rules file gets Problems,
hover, completion, a Quick Fix and the warnings of each rule; its preview shows
the decision tables. The extension starts `sirr report --serve` with the Python
of its `sirr.python` setting and ends it with VS Code. Install it as
[VSCODE-INSTALL.md](VSCODE-INSTALL.md) says; the demo above uses it in step 7.

---

## 7. Taking data out (`export`)

```
sirr export alpha --csv --fields header.sequence,samples[*].value
sirr export alpha --jsonl
sirr export alpha --jsonl --only-anomalies --from 09:10 --to 09:15
sirr open exports
```

- **CSV:** one row per message (number, time, status and the fields you name);
  opens in Excel.
- **JSONL:** one line per message with every decoded field, the original bytes,
  warnings and decoding errors; for scripts and tools such as `jq`.
- `--from` / `--to` take a message number (`#120`) or a time (`09:10`,
  `09:10:30`, or a full ISO 8601 date and time).

The file goes into `SIRR-Data\exports\`, named after the session:
`alpha@5005-20261111-090000.csv` (a second export of the same session gets `-2`,
`-3`...). Nothing is ever replaced, and you choose no path: the command prints
where the file is, and `sirr open exports` opens the folder in Explorer.

With `alpha`, its sessions are listed to choose from (Enter takes the newest; when the command runs from a script, the newest is used and named). You can also give any session folder.

---

## 8. Where everything is: the data folder

Everything you add, record or export is in **one folder**,
`%USERPROFILE%\SIRR-Data` (on Linux and macOS `~/SIRR-Data`). To
use another one, set the environment variable `SIRR_DATA`. SIRR writes
nowhere else, and no command asks you for a path.

```
SIRR-Data\
  .running\            one small file per run that listens (what sirr status reads); .trash\, the
                        trash, holds what protocol delete, session delete, migrate, r and
                        n after q moved away; .cache\checks\, the kept results of the check
                        of a shared port (SIRR removes the old ones; safe to delete)
  protocols\alpha\      alpha.ksy (and alpha.hexpat), its report, parser\, backups\, draft\,
                        alpha.rules.ini (expected values; other rules files: bench.rules.ini),
                        alpha.ini (the settings alpha changes; optional)
  settings.ini          display and recording settings of every protocol (no port, no path)
  recordings\alpha@5005\     one folder per session of alpha on port 5005
  exports\             what sirr export wrote
  sent\                what sirr send --keep wrote
  saved\lab.run        a saved run: command lines (sirr run --saved lab); saved\bench.send likewise
```

No file holds a port: the command gives it, every time.

`sirr open exports`, `sirr open recordings` and `sirr open protocols` open
that folder in Explorer (Finder on macOS; on Linux the desktop's file manager,
or the path is printed when there is no desktop).

`sirr protocol list` shows what is there:

```
PROTOCOL        FROM     PARSER                  RULES                       RECORDED ON PORT
alpha           .hexpat  ok                      alpha, bench                5005, 5006
demo            .ksy     ok                      demo                        5000
demo_with_rule  .ksy     ok                      demo_with_rule              -
```

### Two devices, or two sets of rules

To watch two devices of the same type, point them at two ports and give both:

```
sirr run alpha --port 5005,5006
```

Each port records into its own `recordings\alpha@<port>\`; `1` and `2` switch
between them. The same protocol on the same port cannot run twice at the same
time; one port can be opened by one program only.

To test the same protocol with another set of rules (a stress test, another
device version), give the protocol a second rules file and choose it with
`--rules`:

```
sirr rules copy alpha stress
sirr rules edit alpha --rules stress
sirr run alpha --port 5005 --rules stress
sirr send alpha --port 5005 --rules stress
```

`sirr rules copy` makes `stress.rules.ini` in `protocols\alpha\` as a copy of
`alpha.rules.ini` (`--from OTHER` copies another rules file of the protocol); a
name that exists is refused. `rules edit --rules` only opens a rules file that
exists. Changing `stress.rules.ini` never changes `alpha.rules.ini`. The session records
which rules file it ran with.

### Settings

The display and recording settings of every protocol are in
`SIRR-Data\settings.ini`, made with these values:

| Section | Key | Default | Meaning |
| --- | --- | --- | --- |
| `network` | `bind_ip` | `0.0.0.0` | address to listen on (`0.0.0.0`: all network cards) |
| `processing` | `queue_capacity` | `1024` | datagrams waiting for decoding |
| `monitor` | `refresh_rate_hz` | `25` | screen updates per second |
| `monitor` | `no_data_timeout_seconds` | `5` | silence before `NO DATA` |
| `monitor` | `array_collapse_threshold` | `16` | arrays longer than this start collapsed |
| `recording` | `max_file_size_mb` | `100` | size of one group of recording files |
| `recording` | `max_total_size_mb` | `10240` | all sessions of one protocol on one port together, those in the trash too; its sessions in the trash are removed first, then the oldest sessions; `0` = no limit |
| `recording` | `queue_capacity` | `4096` | records waiting to be written |

One protocol can change a setting for itself: `sirr protocol edit alpha` opens
`protocols\alpha\alpha.ini`, every setting written out as a comment; remove the
`;` before a line to use it. Every save is checked (an unknown key, a wrong
value) before `sirr run` would find it. No setting is a port or a path: the
port is on the command line, the parser is the protocol's (found again at every
start, so a new version of the protocol never breaks anything), the rules are in
the protocol's folder and the sessions go to `recordings\`. Unknown keys are
refused, so a typo is reported instead of being ignored.

Data folders made before 0.19 have `configs\` and `rules\`. Every command
then stops and says so; run `sirr migrate --dry-run` to see the changes, then
`sirr migrate`: each configuration becomes a saved run (`saved\alpha.run`,
one line such as `alpha --port 5005`, started with `sirr run --saved alpha`),
its rules file moves next to
its protocol, the settings it changed go to `protocols\alpha\alpha.ini`, and
the old folders go to `SIRR-Data\.trash\`. Your recordings stay where they
are and still open. `sirr config copy` or `edit` print the command to use
instead.

---

## 9. What is recorded, and how safe it is

- **Every message received is recorded as it arrived**, whether it could be
  decoded or not, with its time and sender. A session can therefore always be
  decoded again later, even with a corrected protocol.
- Each session keeps a copy of the parser it was recorded with, so old sessions
  open as they were recorded, even after the protocol changed.
- Messages counted as recorded are on the disk: a power loss does not take them.
  A session that was interrupted (power loss, killed program) is repaired
  automatically the next time the same protocol starts on the same port.
- Recordings take about the size of the messages plus 10–15 %: 30 minutes of
  1 KB messages at 10 a second is about 21 MB.
- **Recordings contain the protocol's data and field names.** Treat them as
  confidential as the protocol itself.

---

## 10. Testing without the device (`send`)

The program can make up messages in your protocol's layout and send them to a
running `sirr run`, so you can try everything before the device is there:

```
sirr run alpha --port 5005             (terminal 1)
sirr send alpha --port 5005            (terminal 2)
```

`send` takes the same name and port as `run`. The protocol and the rules come
from the protocol's folder, and **every value follows the rules**: an `expected` field
gets one of its values, a `min`/`max` field stays inside, a `never_decreases`
field never goes back. With rules that have `when`, each message is worked out
as a whole before it is written, so a condition may name a field that comes later
in the message; every case of every condition comes in turn, so all of them are
tested. A case no message can have (for example a value `--set` excludes) is
named once at start; when no message can follow the rules at all, `send` stops
and names the rules that do not fit together. So the monitor shows no warning
unless you ask for one:

```
sirr send alpha --port 5005 --invalid 10 --truncate 25
Sending alpha messages to 127.0.0.1:5005, following alpha.rules.ini (3 rules).
Every 10th message breaks one rule.
Every 25th message is cut short.
  #10     status.mode: fault (3): expected one of idle, running
  #20     samples[0].value: -401: below minimum -400
  #25     cut after 18 of 72 bytes
Sent 50 datagrams, 4 breaking a rule, 2 cut short.
```

| Option | Meaning |
| --- | --- |
| `--invalid 10` | every 10th message breaks one rule, in turn; the monitor shows a **warning** for exactly that message and field |
| `--truncate 25` | every 25th message is cut short; the monitor shows a **decode error** |
| `--rate 50` | messages per second (default 10) |
| `--count 100` | stop after 100 messages (default: until Ctrl+C) |
| `--set status.mode=2` | fix a field instead of a generated value (repeatable); it wins over the rules and over `--invalid` |
| `--seed 1` | the same messages every time |
| `--wild` | a new random value for every field in every message (without it, values are steady: they change as a device's would) |
| `--max-count 5` | largest array size (default 3); a message larger than a datagram (65,507 bytes) is refused: "the message is larger than 65,507 bytes (the most a UDP datagram holds)" |
| `--keep` | also save every message as a file (`SIRR-Data\sent\alpha@5005\<time>\`), to open in ImHex |
| `--rules stress` | follow another rules file of the protocol (`protocols\alpha\stress.rules.ini`) |
| `--host 203.0.113.7` | send to another computer |
| `--save bench` | also keep the command as a line in `SIRR-Data\saved\bench.send`; `sirr send --saved bench` sends every line again, all lines at the same time, until every line has ended or Ctrl+C (`--show` only prints them) |

The lines `send` prints are the warnings the monitor will show: before sending,
each message is decoded and checked against the rules the same way.

A schema or pattern that was not added can be tried too, without rules:
`sirr send C:\inbox\gamma.ksy --port 5007`.

---

## 11. Playing a recording again (`replay`)

```
sirr run alpha --port 5005             (terminal 1)
sirr replay alpha                      (terminal 2)
```

`replay` lists the sessions of `alpha` (on every port; `alpha@5005` lists one
port's) to choose from and sends that session's messages again to the port it
was recorded on: byte for byte, decoding errors included, and
with the same time between them as when they were received. In terminal 1 you
watch it again, and `run` records it as a new session with **today's** parser
and rules. That is how a recording is checked against new rules, or against a
corrected protocol. The original session is never changed.

| Option | Meaning |
| --- | --- |
| `--from 14:32`, `--until 14:35` | only part of the session (a time, or a message number such as `#1200`) |
| `--port`, `--host` | send to another port than the one recorded, or to another computer |

The new session sees the messages coming from this computer, at today's times.

## 12. When something does not work

| You see | What to do |
| --- | --- |
| `'sirr' is not recognized` | Open a new terminal after installing. Still not? Run `install.cmd` again. |
| `NO DATA` while the device sends | Is the port right (the one you gave with `--port`)? Did Windows ask about the firewall and was it allowed for private networks? Is the device sending to this computer's address? |
| `sirr run alpha needs a port` | Give the port: `sirr run alpha --port 5005`. The line below names the ports alpha was recorded on before. |
| `startup error: cannot listen on 0.0.0.0:5005` | Another program (or another monitor) uses the port. Choose another one. |
| `another sirr records alpha@5005` | A monitor of this protocol on this port is already running, maybe in another terminal: `sirr status` shows it, `sirr stop --port 5005` ends it. |
| Every message is a decoding error | The schema does not match the messages: look at where decoding stops (`PARTIAL: …`) and compare with the protocol. For a converted pattern, check the conversion report and the bit order. |
| `protocol add` says the compiler was not found | Run `sirr --self-test`; reinstall if the compiler check fails. |
| The rules do not seem to work | `sirr rules check <name>`; rules are read when `run` starts. |

`sirr --self-test` checks the installation at any time.

The program exits with code 0 when stopped normally, 1 for a settings
problem (or a protocol or rules file that was not accepted), 2 for a wrong
command, 3 when it cannot start (port in use, parser missing, …) and 4 when it
had to stop before decoding every received message.

### What a running send has sent

A running send writes what it has sent to `SIRR-Data\.sending\<pid>.json`. The VS Code Send tab
reads it through the report server, also for a send you started in a terminal. The file goes
when the send ends; a file left by a send that was killed is removed the next time it is read.
