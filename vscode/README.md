<p align="center"><img src="media/logo.png" width="128" alt="SIRR logo"></p>

# SIRR for VS Code

A thin view over a running SIRR (Send, Inspect, Record, Replay) in the VS Code activity
bar: the protocols, what listens (Monitor), the saved runs and sends (Send) and the
recordings. Every
button does what one `sirr` command does, and the command line it stood for is written to
the Output channel **SIRR**, so what you click you can also type (docs/DECISIONS.md, D-25).

## What you need

- SIRR installed in a Python the extension can run: `python -m sirr --version` must
  answer. The extension's version is SIRR's; the two must agree in the first two numbers;
  otherwise the extension says so and does nothing.
- No Node, no npm: the extension is plain JavaScript (D-31).

## Settings

| Setting | Meaning |
| --- | --- |
| `sirr.python` | The Python that runs SIRR. Empty: on Windows the Python of the SIRR Windows package (`%LOCALAPPDATA%\Programs\SIRR\python\python.exe`) when it is installed, else `python`; `python3` elsewhere. |
| `sirr.dataFolder` | The data folder (`SIRR_DATA`) for the server the extension starts. Empty: SIRR's default. |
| `sirr.openLiveOnStart` | A run started from VS Code opens its live view in an editor tab (a saved run with several lines: one tab per port). Default: on. |
| `sirr.liveTabs` | `perPort` (default): one live view for each port; `together`: one live Together view for a start with several ports. |
| `sirr.askOnCloseLive` | Closing a live view whose run still records asks "Stop recording?". Default: on. |
| `sirr.logLookTimes` | Write the times of the live views to the SIRR output channel (see below). Default: off; then nothing is measured. |

**A slow live view.** When a live view shows new messages in groups or late, switch
`sirr.logLookTimes` on (Settings, search "SIRR"), leave the tab in front for a minute and
open the output channel (SIRR: Show the commands run (Output)). About every 5 s each live
view that is shown writes one line, for example:

    look times demo@5005: 12.2 looks/s · request 7.3 ms (worst 11) · page 2.9 ms (worst 4.7) · take 0.1, draw 2.6, counts 0.0, bar 0.2, timeline 0.2, rows 1.1, hits 0.6, message 0.4 · newest row 29 ms old (worst 44) · no long frame

Looks a second (about 12 is normal), the request through VS Code to the server, the time of
the page (taking the answer and drawing it, then its parts; medians, the worst in brackets),
how old the newest row on the screen is while the tab follows live, and the frames of the
page longer than 50 ms. Copy the lines (with how many messages the session has, the message
rate, and what else was open) into the report; then switch the setting off.

## How it works

On activation the extension starts `python -m sirr report --serve`, which serves the viewer
and the control API on 127.0.0.1 with a token for this run only (D-30). The server ends
when the extension is deactivated (its standard input closes). The trees and the status bar
item (`SIRR ● lab: 5005 · not saved: 5009`, or `SIRR · nothing listens`) are refreshed every
2 seconds from `/api/running`.

## Words

The UI uses one word for one thing (D-38). A run is named `protocol@port` (`demo@5001`):
the live view's tab is "demo@5001 · live", and "demo@5001 · Nov 24 14:29" when the run has
ended; two protocols on one port are two runs with two names. `udp/PORT` names only an
action on the whole port (Stop of a port, Restart). A run that no saved run started is "not
saved". "Open" opens a session in a session tab; "the viewer" is only the browser viewer
("Open in the browser"). A date is "Nov 24 14:29", with the year when it is not this year
("Nov 24 2025 14:29"). Lines and saved runs are removed (Remove…); a protocol is moved to
the trash (Move to trash…).

## Views

- **The session tab** (D-34). A click on a port that listens (Monitor), or on a session
  under Recordings, opens the session in a tab of VS Code: filters (All / Anomalies, the
  kinds, a rule), a timeline, the messages (each row: the warning, the error or the fields
  that changed), and on the right one line of the rule hits (the rule broken most, "+N more" and
  the warnings of all; a click shows the **Rule hits** view of SIRR Details) and the selected message (its fields as a
  tree, the changed ones with the old value, the warned ones red; ∿ charts a field; a
  right-click gives its menu, below). Its warnings are one line above the tree, "⚠ 2 warnings ▸"
  and the first one, or "No warnings" (D-55): a click opens their list and closes it again, and
  it stays open or closed for the next messages. A live session grows; a click on
  a message stops following, "↓ N new" or End follows again. Keys while the tab has the
  focus: ↑ ↓ PgUp PgDn Home End, `n`/`N` and F8/Shift+F8, `a`, `g`, `f`, `w`, `d`, `t`,
  `p`, `e`/`c`, Esc, and the jump keys below. `?` shows the list of the keys of the tab in a
  narrow list on the right (the tab keeps running and its keys keep working; `?` or Esc closes
  it; also **SIRR: Show the keys** in the Command Palette). The same actions are
  `SIRR:` commands in the Command Palette. A key does the same thing in the session tab, Together, the terminal
  monitor and the browser viewer; [docs/KEYS.md](../docs/KEYS.md) lists every key of each
  tool. The page asks the server through the extension; it has no address or
  token of its own.
- **The selected field** (D-38). A tab has one selected field: the last field
  clicked in the message panel (its row is marked) or charted (`f`, ∿, a row of What
  changes). `d` (Changes as anomalies) acts on it; `f` opens its pick list with it active.
  SIRR Field follows a click in the message panel only while it already shows a chart of
  that tab (and not while Changes as anomalies is on, so that its marks stay); charting in
  SIRR Field moves the mark in the tab.
- **The jump keys** (D-38). `]` and `[`: the next and the previous message in
  which the selected field changed (also on layouts that type them with AltGr or Option;
  `SIRR: Next change (])` and `SIRR: Previous change ([)`). `→` and
  `←`: one second later or earlier by receive time (the first message at or after the
  time, the last one at or before it, in the filter shown); `Shift+→` and `Shift+←`: one
  minute. Backspace: back to where the last jump started (the last 20 places; `]` `[`
  `←` `→` `g` `n` F8 Home End and a timeline click are jumps). `g` also takes `+5` / `-5`
  (messages from the selected one) and `+10s` / `-1.5s` (seconds). While live, a jump
  stops following, as a click does. When a jump finds nothing, a short note in the tab
  says so ("no later change", "select a field first").
- **The events in Go to** (D-41 point 4; D-45 point 1). `g` (and a
  click on the status bar item) opens one list. Under the empty input are the events of the
  session, in message order, each with its message number and time of day: a change of an enum
  or a boolean field ("#1,204 · 11:12:05.185 · status.mode idle → fault"; the session's schema
  says which fields; the value is compared with the decoded message before it), every message
  with warnings (its first warning; "+2" when it has 2 more), a gap in reception (no datagram
  for longer than the run's NO DATA time, else 5 s) and a drop. The list opens around the
  selected message, and the event at or before it is active. The list can be very long, so it
  comes in parts: when you go near its first or last row, the next part comes, and the active
  row stays. With the mouse, choose "Show earlier events…" (the first row) or "Show later
  events…" (the last row). Choose an event: its message is selected, as when you type its
  number. A number, a time, `+5` / `-5` and `+10s` / `-10s` work as before; other text filters
  the events that the list has. In a live view the list grows at its end while the session
  records. Together keeps its input box (no events).
- **Two messages compared.** Ctrl+click (Cmd+click on macOS) a row: that message is
  compared with the selected one, which stays selected. The same is ⇄ in the Message header
  (it marks the selected message; then select another one) and Select for compare in a row's
  menu. The compared row has a bar on its left; the panel's title reads "Message #12 ⇄ #5",
  and a line above the tree says the time between them and how many fields differ. The fields
  that differ are marked as a change is, with the compared message's value after ←; the fields
  only it has are listed below the tree. ↑ ↓, `n` and the other moves keep comparing each
  message selected with it (live too). Ctrl+click it again, ⇄, its ✕ or Esc ends the
  comparison.
- **The menus in the tabs** (D-38 point 11). A right-click gives a short menu
  (8 items at most) that does not repeat the click; an item with a key shows it, as "Show
  bytes (p)". Where a SIRR menu is shown, VS Code's Cut, Copy and Paste are not.
  - A row of the message list (it is selected first, as a click): Show bytes (p), Open in
    Together (t) (at the row's time), Select for compare (see Two messages compared, below),
    Replay from this message… (a session that has ended:
    the Replay input with `#N-#LAST` filled in), Copy row (number, time and the row text,
    tab separated), Copy message as JSON (all decoded fields, as the server wrote them: 64-bit
    numbers exact).
  - A field of the message panel (it becomes the tab's selected field first): Chart this
    field (f), Changes as anomalies (d), Show only messages with this value, Next change (]),
    Previous change ([), Add a rule for this field…, Copy value, Copy path. Show only messages
    with this value (D-38 point 11) is the value filter: the list shows only the
    messages in which that field (the path clicked, as `samples[1].kind`) has the value it has
    in the message shown (an enum by name and number, a number exact also beyond 2^53, a bool,
    a string). It takes the place of the rule filter, so one filter is on at a time: the chip
    reads `status.mode = fault ✕` with the count of messages next to it ("the latest 1,000,000
    of … messages with this value" when there are more than the tab keeps); ✕ or Esc clears it,
    All or Anomalies and a rule chosen replace it; the kind chips do not cut it (as with a
    rule). `n`/`N`, ↑ ↓ and ← → move inside it; `]`, `[` or a click on the timeline that go to a
    message outside it clear it, as with a rule. A decoding error never matches. It works on a live session too
    (the new messages come with the looks). Add a rule opens the rules file the session was
    recorded with (the protocol's file in the data folder; the protocol's own file for a
    session without rules) and adds at its end a section of the field's path, with `[*]` for
    each index (`[samples[*].value]`; `[samples[*].value #2]` when the file has that section
    already); the cursor is on the line below, the rule is yours to write.
  - A rule in the Rule hits view of SIRR Details: Open the rule in the rules file (its section, by field and condition).
  - SIRR Field: a point of the chart: Copy #N = value (the message a click there goes to,
    its time and the value); a row of What changes: Changes as anomalies (d), Copy path.
  - A row of Together (selected first), and the header of a column (its message): Open in its
    session tab (as its ↗), Show bytes (p), Copy row, Copy message as JSON (the
    session's tab need not be open).
  - A field of a column of Together (a value, a structure or an array): Open in its session tab
    (that message, with that field selected), Show bytes (p), Copy value (as the column shows
    it), Copy path.
  - The timeline and the chips have no menu; the rest of a column of Together (its alerts, "no
    message yet") keeps the Copy of the page. The commands that need a menu's place are not
    in the Command Palette; Show bytes, Open in Together, Changes as anomalies and Next and
    Previous change are, for the active tab.
- **The session actions** (D-38 points 9 and 15). The title bar of a session tab has
  codicon buttons: Open in Together (t), Replay…, Export…, Show bytes (p); a live view also Stop
  (its port, as ■) and Open in a terminal…. Each is also a `SIRR:` command in the Command Palette
  while a session tab (a live one for the last two) is active. Replay…, Export… and Together run
  the same function from a row of Recordings, a title button, the palette or a menu of the tab.
  Together of a live view is Together (live) of its saved run when a saved run started it, else
  Together of the session; the same for a session recorded now in Recordings.
- **SIRR: Field** (panel). The chosen field of the active session tab: its chart (a band
  with the rule limits, a lane per value, or a lane per field of a structure), the most
  frequent changes, the latest changes (a click selects the message; "Load older changes"
  adds the ones before, up to 50,000), and What changes (a click charts that field; **Group [*]**, on by default, makes the elements
  of an array one row, `samples[*].value`). **Changes as
  anomalies** (`d`) counts the messages in which the field changed as anomalies in the session
  tab (Δ), at most the latest 1,000,000 of them (the panel says so when there are more). A
  rule chosen in the session tab shows at most its latest 1,000,000 messages, with the same
  note.
- **Together.** `t` in a session tab, or a recording's context menu: the sessions recorded
  at the same time, in time order, a lane for each, and the latest message of each at the
  chosen moment side by side. **Together (live)** on a saved run that listens follows all
  its sessions. Keys: ↑ ↓ PgUp PgDn Home End move in the list (End follows
  again while live); `n` / `N` the next / the previous row with a warning, an error or an
  unmatched message; `g` goes to a time of day (`09:12:14`), `+5` / `-5` rows or `+10s` /
  `-10s` from the selected row; `?` the list of the keys. Each column shows its message's fields as a
  tree, as the session tab's message panel (⌄ / › on structures and arrays, the values on the
  right; the first level open). The tree has one fold state for all columns: a click on a node
  folds or unfolds it, by its path, in every column, so the sessions stay side by side line for
  line where they have the same fields. **Expand all** and **Collapse all** (the buttons above
  the columns, and `e` / `c`, as in the session tab) do every node of every column, also of the
  messages that come later. `p` shows the bytes of the selected row's message in the Bytes view
  of SIRR Details (as `p` in the session tab); while the view is shown it follows the selected
  row of the active Together tab.
- **The status bar.** `SIRR ● lab: 5005, 5006` (D-25 rule 3); a click lists what listens:
  open the live view of a run (`demo@5005`), or stop a port (`Stop udp/5005`). A second item shows the selected message of the active
  session tab and its anomaly counts, `#1,201 · 09:12:14.250 · 3 ⚠ 0 ✗` (with `2 ≠` and
  `· 5 dropped` when there are some); a click asks a message number or a time.
- **One set of signs**: ⚠ a message with warnings, ✗ a decoding error, ≠ an
  unmatched message (another message type), "dropped" for drops, in the rows of a session tab
  and of Together, Recordings and the status bar item; the chips name them (Warnings, Errors,
  Unmatched, Dropped).
- **Show bytes** (`p`, the title button, the menu of a row; D-38 point 12): the
  **Bytes** view of SIRR Details comes forward with the hex dump of the selected message, and
  follows the selection of the active session tab (it looks as a code block of a
  Markdown preview: a caption "#7 · Nov 24 11:12:05.185 · 44 bytes · from 127.0.0.1:54789",
  local time as in the tab, and under it "decoded to the last byte", the error with "stopped at
  offset 0x12", or the note of an unmatched message; then the dump in a framed box, offset and
  ASCII muted, the byte where decoding stopped red and framed; the mouse over a byte marks its
  character and back). The dump follows the width of the view: 16, 8 or 4 bytes a line, the
  largest that fits with offset, hex and ASCII in the editor font; when even 4 with ASCII do not
  fit, the ASCII column goes, so the hex is always seen (no sideways scroll from 180 px). Right-click
  the dump: **Copy as** Hex stream, Hex + ASCII, Hex dump, C array or Escaped string (the text of
  the browser viewer's Copy as) of the selected bytes (a selection in the hex or the ASCII column),
  or of all when nothing is selected; the copy icon in the view's title copies as Hex stream. The
  status bar says "Copied 44 bytes as Hex stream". The tab keeps the keys, also the
  first time, when the view's page loads only after p. While it is shown, the tab sends it
  the message it already has, each message once, at most every 120 ms.
  **The fields as blocks**: every byte of a field has a band of its
  top-level field (`header`, `status`, `device_name`, …; a nested field shares its parent's), in
  the hex and the ASCII column, the gaps between its bytes too, with small rounded ends on each
  line; neighbouring fields differ by two calm tones of the theme, and a byte no field holds
  (padding, the bytes after a decoding stop) has no band. **The field under the mouse**: the
  innermost field that holds the byte is filled in the logo's yellow with bold text, and the
  rest goes dim; the byte itself stays framed. The card under the dump (in a fixed place: it
  never covers a byte, and "Put the mouse on a byte to see its field." while nothing is under
  the mouse) names it: its path (the bit fields of one byte all named), its **value** as the
  session tab shows it (`1`, `running (2)`, `true`, `"SENSOR01"`, `structure, 3 fields`,
  `array, 2 items`), its **type** from the schema (`u4`, `enum operating_mode · b3`, `str`), and
  its **bytes**, `4–7 · 4 bytes` (offsets from 0); `no field` for a byte no field holds. The
  field selected in the session tab's message panel is filled the same way, without dimming
  the rest. A selection, Copy as and the stop mark work as before. For the blocks the view asks
  the report server once for each message it shows (`/api/field-ranges`): the server decodes
  that payload again with the protocol's position parser, which `sirr protocol add` and
  `update` make; the value and the type are asked only when the mouse first rests on a field of
  a message (`/api/message`, as the tab asks it, and `/api/schema` once a protocol). A protocol
  added with an earlier SIRR has no position parser until `sirr protocol update FILE` (the demo
  protocols get theirs by themselves); until then, and for a session recorded with another
  version of the schema, the dump has no blocks and the card says "fields not known for this
  message". With no session tab active it says so. On a VS Code older than
  1.106 (no secondary side bar) the bytes are a read-only text document beside the session, as
  before (plain text with the same caption words, 16 bytes a line, the stop byte marked `[`); the
  tab keeps the focus. The ⌗ button of the message panel is gone.
- **The live view.** A run started from VS Code opens its live session in a session tab,
  "demo@5005 · live" (`sirr.openLiveOnStart`; one tab per port, or one Together tab with
  `sirr.liveTabs`). A port with several protocols opens one live Together tab of them,
  "Together · udp/5005 · live" (D-43). A click on a port that listens in Monitor
  (`udp/5005`) opens its live view; so does the first item of its menu. A click on a protocol
  under it opens that protocol's live view, and a click on `≠ other` opens the port's unmatched
  session. **One live view for each port:** when a port starts again (or its row is clicked) and
  its live view still shows its last session, now ended, that tab shows the new live session in
  its place ("demo@5005 · live" again) instead of a new tab opening; the same for a live Together
  view of a port with several protocols or of a start (`sirr.liveTabs`). A tab opened from
  Recordings, or one that shows an older session, is never changed: then a new tab opens. A start
  from a terminal opens nothing, as before. A live view looks about 12 times
  a second with one request (`/api/live`) on a kept connection. A tab that is not visible
  (another tab in front of it in its group) does not look; when it is shown again it gets
  at once everything it missed. The same for Together and the Field panel. When SIRR
  removes the oldest data files of a long session for the disk limit, every message gets a
  new number: the tabs see it and read their numbers again.
- **The bar of a live view** (D-38). As the terminal monitor: the rate (messages
  a second over the last 2 s, from the receive times of the index), the time since the last
  datagram and its source ("20.0 msg/s · last < 1 s ago · from 203.0.113.5:40001"). After the
  run's `no_data_timeout_seconds` (5 s by default) without a datagram, "● LIVE" becomes
  "NO DATA 12 s" in the warning colour; the unmatched session of a shared port shows no NO DATA,
  as in the terminal. When the run has ended the bar shows no rate. A field that changed stays
  marked in the message panel for four draws (about 800 ms) after its last change in any
  message, the terminal's rule; a paused or ended view marks what changed from the message
  before, as before.
- **Closing a live view** (D-38). When its run still records and no other view of
  the run is open (another live view, or a live Together that shows it), a modal question asks
  "demo@5001 still records (1,779 messages). Stop recording?": **Stop recording** stops the
  port as ■ does (every run on it); **Keep recording** (and Esc) keeps it. VS Code tells only
  after the tab is closed, so the tab is gone either way. Not asked when the run has ended or
  the window closes; `sirr.askOnCloseLive` turns it off. **Stop every run** (Monitor title)
  asks too and lists the runs; a single ■ does not ask.
- **New session and Reset** (D-41 point 4): the terminal's `s` and `r` for the run of a
  live view, in the tab's "…" menu and the Command Palette. **New session: keep this one, start
  the next (s)** runs `sirr session save --port N`; **Reset: move this session to the trash,
  start the next (r)…** first asks in a modal question "Discard this session of demo@5001
  (1,779 messages)?" (**Move to trash**; Esc keeps it), then runs `sirr session reset --port N
  --yes`. Both end every session of the port at the same moment (each protocol on it and its
  unmatched session) and the run goes on: the live view opens on the next session in the same
  place, and the status bar says what was kept or discarded. The kept session is in
  Recordings; a discarded one is in the data folder's `.trash`.
- **Forms and input boxes.** "Listen on a port…", Add a line…, Save
  to…, Copy this protocol…, New rules file (a copy)… and Add protocol open a small form in an
  editor tab with the command line it will run. **Save as a saved run…** asks in VS Code's box
  at the top instead: pick a saved run or type a new name; each item shows the command Enter runs. The listen form takes several protocols for one
  port (D-43): each chosen protocol is a chip with ✕, and "+ add a protocol…" adds
  one; the "runs:" line shows the command (`sirr run meter status --port 5005`). When SIRR cannot
  tell two of the protocols apart (D-08), the form shows the reason. A protocol dropped on
  Monitor (or its menu item **Listen on a port with this protocol…**) asks only the port in an
  input box (a button changes the rules file); several protocols dropped together (select them
  with Ctrl or Shift in Protocols) open the listen form with all of them. Dropped on a saved run
  or one of its lines, the line is added to that saved run; dropped on a port that listens, SIRR
  asks before the restart (the sessions split; datagrams in the short gap are not recorded). An
  error that needs you is a notification with its action ("Add meter to it (restart)").
- **The Send panel.** A click on a protocol of a target opens its send form, filled in; a
  protocol dropped on a target is added to it; dropped elsewhere on Send (or its menu item
  **Send with this protocol…**) it asks `host:port` first. The form: rules file, rate, count,
  invalid, truncate, steady or wild, seed, keep, fixed fields (`--set`), the command line, and
  **the next messages** (`/api/send-preview`; nothing is sent). **▷ Start sending**, ■ Stop
  sending, **Save**.
- **Recordings.** A session's row is its date and time ("Nov 24 14:58"), with its duration,
  messages and anomalies (warned messages ⚠, decoding errors ✗): "12 min · 100,000 msg · 3 ⚠
  0 ✗"; the session recorded now shows "recording" (its numbers are in its live view); one
  that was not shut down properly has "≥" before its duration. The folder name and the size
  are in the tooltip. Right-click a session: Open, Together, Replay… (the range in one input
  box; when nothing listens on the port, SIRR offers to start it), Export… (JSONL or CSV,
  all messages or the anomalies; into the exports folder, D-19), Open in the browser (the
  browser viewer, until Q-04 is decided; only on a recording, D-34 rule 8), and Move to
  trash… (never on the session recorded now). Move to trash… asks in a modal
  question "Move the session “demo@5001 · Nov 24 14:58” to the trash?" (detail: `runs: sirr
  session delete demo@5001/20261124-145800 --yes`), then the session folder goes to the data
  folder's `.trash`. Never on the session recorded now. An open tab of the session (its
  session tab, a Together tab with it) closes after the move, since its files are gone; the
  question says so when one is open.
- **Open in a terminal…** on a port that listens (a ● line, or a run that is not saved): SIRR
  asks, stops the background run (every port of its process) and starts the same command in a
  terminal (the terminal screen; a new session).
- **Rules files and Problems.** A rules file under a protocol opens in the editor. Each save
  runs `sirr rules check PROTOCOL --rules NAME --json`; its problems appear in the Problems
  view under the word that is wrong (cleared when the check passes). A hover on a field
  shows its type and values from the protocol's schema (`/api/schema`); completion offers
  the field paths, enum values and the keys of a rule; Ctrl+. changes a misspelt field to
  the one SIRR suggests; above each rule a CodeLens counts its warnings in the protocol's
  latest session (a click opens that session with only those messages).
- **Rules preview (decision tables).** With a rules file of a protocol open, the preview
  button in the editor title (or **SIRR: Open Rules Preview to the Side**, Ctrl+K V / Cmd+K V)
  opens its decision tables beside it, as Markdown's preview does: one table per field from
  `sirr rules check PROTOCOL --rules NAME --table --json`, one column per condition field,
  one row per alternative of a rule, and the gaps (condition values no rule covers) in the
  warning colour as "not checked". The field list at the top jumps to a table; the field the
  cursor is in is marked; a click on a row goes to the rule's line. The tables follow every
  save and, 500 ms after you stop typing, the unsaved text too (`--stdin`: the text is
  checked from a copy in the data folder's `.tmp`, never next to your file).
- **Schema files.** The protocol's `.hexpat` or `.ksy` opens from the Protocols view (a hint
  says once that SIRR reads it only at `sirr protocol add`); a `.hexpat` with a conversion
  report gets the report's unsupported constructs in Problems, and the report itself opens
  as a Markdown preview.

## The four views

Each row has at most one button (▶ or ■; D-38 point 11) and a right-click
menu whose first item is what a click does. Every Remove… and Move to trash… asks first in a
modal question that names the thing.

**Several rows and Delete**. In each of the four trees, Ctrl+click (⌘+click on
macOS) and Shift+click select several rows, as in VS Code's Explorer; a plain click still does
what the row does. Delete (⌘⌫ on macOS) removes the selected rows, each with its own action:
Protocols: Move to trash…; Recordings: a session to the trash; Monitor: Remove this line…,
Remove… of a saved run or an opened port, Remove from this port…; Send: Remove this target…,
Remove from this target…. The remove item of a row's menu does the same for the selected rows of
its kind. Several rows get one question that names them, grouped ("Move 3 sessions to the
trash?", up to 10 names, then "+N more"), and the selected rows that are skipped: rows with no
remove action (a group, an add row such as "Open a port…", a run folder) and a session
recorded now. What sends
stops first; the protocols removed from a port that listens go in one restart of the port. What
SIRR refuses is listed in one message at the end. One row gets the question it always had.

- **Monitor**: one list, *Ports* (D-38 point 1). With one saved run its lines
  are directly under Ports (the saved run's name beside it); with several, each saved run is a
  group by its name. D-43: each port is one row, `udp/5005`, with its protocols
  beside it ("meter, status · listening"). Under it is one row for each protocol and, while the
  port listens and from the first datagram that no protocol of the port reads, `≠ other` with
  their count ("12 datagrams", in the warning colour; its unmatched session, which Recordings
  lists only from then on). A port without a protocol records everything as bytes: its `≠ other`
  shows always. A line of a saved run is one port row for each port it names. A port row is ○ when
  idle and ● "listening" when it listens; the rate and NO DATA are in the live view. The ports
  that no saved run holds (a drop, the form, a terminal) are one more group, *not saved*. A
  click on a ● port opens one live view of the port; a click on a ○ port only selects it. A
  protocol row has no button: to add or remove a protocol on a port that listens, SIRR must
  restart the port. Each saved run ends with "Add a line…", which opens
  the listen form for it (as Add a line… in its menu). Then "Open a port…" (D-47: the listen form opens from the + of the view's title, a protocol's
  menu and a drop of protocols on Monitor). Earlier runs are in Recordings (Monitor has no Recent, D-46).
  Each of the four trees has Expand All and Collapse All as the last two buttons of its title
  (D-48, D-49).

  "Open a port…" asks only the port and makes a row "udp/5007 · no protocol yet" in *not
  saved*. It does not listen yet: **+** (Add a protocol…, also in its menu) picks protocols for it,
  one or several, and protocols dropped on it are its protocols too; no restart is necessary. ▶
  starts `sirr run PROTOCOLS --port 5007` (with no protocol, `sirr run --port 5007`: the
  datagrams as bytes). When it listens, it is an ordinary port row. A port in *not saved* keeps
  its row after it stops (■, Stop every run, a terminal, or by itself): it is again a row that
  does not listen, with its protocols, + and ▶. The row stays after a reload of the window until
  you remove it (Remove…) or save the port into a saved run. A protocol's row in Protocols names
  only the ports it listens on or a row holds it on. The menus:

  | Row | Button | Menu |
  |---|---|---|
  | port of a line, listening | ■ | Open the live view · Stop · Open in a terminal… · Remove this line… |
  | port of a line, idle | ▶ | Start · Remove this line… |
  | saved run, running | ■ | Stop · Together (live) · Add a line… · Remove… |
  | saved run, stopped | ▶ | Start · Add a line… · Remove… |
  | port that is not saved | ■ | Open the live view · Save as a saved run… · Open in a terminal… · Stop |
  | port in *not saved*, not listening | + ▶ | Start · Add a protocol… · Remove… |
  | protocol of a port that listens | – | Open the live view · Remove from this port… (asks, then restarts the port) |
  | protocol of a port opened here | – | Remove from this port… |
  | ≠ other | – | Open the live view |

- **Send** (D-43 point 3) is a tree of targets, as Monitor's ports. **+ Send to a
  port…** asks `host:port` and makes a target, `→ 203.0.113.7:5005`, with "drop protocols here".
  Drag protocols from Protocols onto it (several at once is fine): each one is a row under the
  target, `meter  10/s` (10 messages per second at first). A click on a protocol opens its send
  form, where you change the rate and the other settings; **Save** in the form writes the changes back to
  that protocol. Each row has one button: ▶ on a protocol sends only that protocol; ▶ on the
  target sends each of its protocols that does not send yet (one `sirr send` each, all at the
  same time). While any protocol of a target sends, the target's button is ■ and stops all of
  them; ■ on a protocol stops only that one. The right-click menu starts with the click action:
  on a protocol, Open in a send form · Send (or Stop sending) · Remove from this target…; on a
  target, Send (or Stop sending, then Send for the protocols that do not send) · Remove this
  target…. Each Remove asks; what sends stops first.
  The tree is kept as saved sends: one saved send file for each target (`saved/203-0-113-7-5005.send`,
  so `sirr send --saved 203-0-113-7-5005` sends the same from a terminal). A saved send of another
  name whose lines all go to one host and port is that target (its name shows next to it); one
  with lines to several targets shows by its name, its protocols with their targets. A target
  with no protocol is kept in this window only, until a protocol is dropped on it.
  Below the targets, "not saved" lists the sends no saved send has: an open send form
  ("demo_with_rule → 5099") and sends of other processes (their command). A form that sends is
  one row with its process; its Save puts it under its target.
  A ● row shows the rate of its send: "10.0/s", with a count "10.0/s · 1,588 left",
  "waiting for the first datagram" before the first one; a target says "1 of 2 sending · 10.0/s".
  A saved send that runs as a whole (`sirr send --saved`) shows "3 lines · 10.0/s"; its lines
  say "1,000 sent", the rate, or "waiting".
- **The Send form** (D-40): panels on a slightly lighter
  ground, inputs as darker wells, all in the colours of your theme. The top line holds what every
  send needs: the protocol → host : port at N /s, **Save**, the state and **▷ Start sending** (the
  button with the most contrast). Start stays off until the port is a number between 1 and 65535
  (its tooltip says why). When nothing on this computer listens on that port, an amber line says so
  with **Listen on udp/N** (it listens there with the form's protocol and opens its live view).
  Every other setting is always in view, in three panels: **Rules and amount** (rules file, stop
  after), **Testing** (every Nth message breaks a rule, every Nth message is cut short) and
  **Values** (steady or wild, the seed, keep sent messages). The labels have no CLI flags: the
  "runs: sirr send …" line is the one place for the command. Fixed fields and the preview follow.
  The state is a pill: "not sending" in grey; while a send of the form runs a green
  **SENDING** with what went out, in the words of the live view: "3,412 sent · 10.0/s · 5 min 41 s",
  with a count "· 1,588 left"; before the first datagram "waiting for the first datagram". A line above the preview says which message went
  out last ("last sent: #3,412"; without a seed the messages are random and the preview shows
  examples; with a seed it shows the first messages of the send). When the send ends, the top
  line has Start again and a note says how it ended ("Sent 5,000 in 8 min 20 s"), or the problem
  in red. The Send tree and the forms share one look at the running sends: every second while
  something sends or a send form of a saved protocol is open, none otherwise.
- **Recordings**: `protocol@port` folders with their sessions, the one being recorded
  marked; a click opens the session tab. A session's menu: Open · Together · Replay… ·
  Export… · Open in the browser · Move to trash…; the session recorded now has the same menu
  without Move to trash….
- **Protocols**: name · source · parser state; below it the schema, the report and the rules
  files. No button on a protocol; its menu: Listen on a port with this protocol… (the port
  input of a drop on Monitor) · Send with this protocol… (the `host:port` input of a drop on
  Send) · New rules file (a copy)… (`sirr rules copy`) · Copy this protocol… (`sirr protocol
  copy`) · Update from a file… (a file picker, then the flow of Build protocol) · Move to
  trash… (asked in a modal message; the folder goes to the data folder's `.trash`). "+ add
  protocol (.hexpat or .ksy)…" (also in the title) picks a file and adds it; a `.hexpat`
  that converts only to a draft opens its conversion report.
- **Build protocol** (D-36): a button on an open `.hexpat` or `.ksy`, and **SIRR: Build
  protocol** on a right-click of one in Explorer, saves it and builds the
  protocol from it (`sirr protocol update`, or `add` the first time). Kaitai's and the
  converter's problems go to Problems on their line; a build that works clears them. A
  port that listens with the protocol is restarted when you agree. **Update from a file…** of
  a protocol does the same with the file you pick (D-38 point 15).

## Languages and icons

Three languages (D-38 points 8 and 13), each with its own file icon:

- **SIRR Rules** (`*.rules.ini`): comments (`;` and `#` at the start of a line), the section
  header with its field path, `[*]` and `[N]` and the `#label`; the keys `min`, `max`,
  `expected`, `never_decreases` and `when` (a key SIRR does not know is marked); numbers,
  booleans and enum names; in `when` the fields, `== != < <= > >=`, `in`, `not in`, `and`,
  `or`, `not` and brackets, also on the indented lines that go on with the condition. Toggle
  Line Comment writes `;`. Hover, completion, quick fixes, CodeLens, Problems and the preview
  work for this language and, as before, for every `*.rules.ini`.
- **ImHex Pattern** (`*.hexpat`): keywords, the built-in types (`u8`…`u128`, `s8`…, `float`,
  `double`, `char`, `bool`, `str`, `padding`), numbers (hex, binary, octal, decimal),
  strings and characters, `//` and `/* */` comments, `#include`, `#pragma` and `#define`,
  attributes `[[...]]`, `@` and the operators; brackets and quotes close by themselves.
- **Kaitai Struct** (`*.ksy`): the YAML grammar of VS Code, so the colours stay those of YAML,
  with YAML's editor settings (spaces, a tab size of 2, folding by indentation). A `.ksy` is
  now in the language "Kaitai Struct", no longer "YAML": an extension that works only on
  YAML (the YAML language server and its schemas, for example) no longer sees it. To get YAML
  back for a file, click the language in the status bar (Change Language Mode) and pick
  YAML; for every `.ksy`, set `"files.associations": { "*.ksy": "yaml" }`. Build protocol
  goes by the file's extension, so it works in both.

SIRR's things have own coloured icons in the trees and on the tabs: a protocol, a `.ksy`, a
`.hexpat`, a rules file, a saved run, a port that is idle and one that listens, a session
being recorded and a recorded session, and a send that runs (the send form's tab too). The
buttons stay VS Code's own icons; the three buttons that make something new (Listen on a
port…, Send to a port…, Add a protocol…) are `+`, and ▶ only starts something that
exists. Colour is never the only sign: a line also says "listening", a send "▷ sending", a
session "recording". The languages' icons are file icons too: VS Code shows them where the
file icon theme has none of its own (Material Icon Theme, for example, has none for `.ksy` and
`.hexpat`, and keeps its gear for a `.rules.ini`).

## The SIRR Details side bar

The secondary side bar shows only extra information (D-34): for the active session tab,
**Bytes** (the hex dump of the selected message, above), **Rule hits** (every rule broken in the
session, its count first (`172 · field · message`), most first, live while it records; a click shows only that rule's messages
in the tab, the chip `rule: …` there, Esc or ✕ ends it; the rule that filters is marked; its
right-click: Open the rule in the rules file) and under it **Session** (collapsed at first: open it when you need it), with only
what the tab bar does not show: started and ended (`Nov 24 14:29`; the full time
in the tooltip), the rules file (a click opens it, as Add a rule finds it), the parser and the
command (a click copies it). The name, the state, the counts and the saved line are in the tab
bar and the status bar item. With the side bar closed nothing that you need to read a session
is lost. The outlines of `.hexpat`, `.ksy` and rules files are in VS Code's own Outline and
breadcrumbs. On a VS Code older than 1.106 Rule hits and Session appear in an activity bar container
"SIRR Details" (without Bytes: the bytes document instead).

## Get started

*Help → Welcome* has the walkthrough **Get started with SIRR**: add a protocol, listen,
send, look at a session, check your rules. With no protocol yet, Protocols shows a button
for the first one.

## By hand

The same from a terminal: `sirr status`, `sirr run`, `sirr stop`, `sirr saved`, `sirr send`,
`sirr report`, `sirr protocol list`. See the user guide in the SIRR repository
(docs/USER-GUIDE.md, "Demo in ten minutes", step 7, for a walk through the views).
The extension and the terminal must use the same data folder: set `sirr.dataFolder`
to the folder `SIRR_DATA` names.
