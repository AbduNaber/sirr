# Changelog

## Unreleased

- Two messages compared in the session tab: Ctrl+click (Cmd+click) a row, ⇄ in the Message
  header or Select for compare in a row's menu; the panel marks the fields that differ, with the
  other message's value. Esc ends it.

## 1.0.7

- No change in the extension; it is licensed under the GNU General Public License, version 3 or later.

## 1.0.6

- No change in the extension (the offline bundle's Windows installer is fixed).

## 1.0.5

- Start of a run, with SIRR from source in a Windows virtual environment, no longer waits 30 s and fails.

## 1.0.4

- Several live session tabs on a slow machine update together (the server lets their looks read at the same time).

## 1.0.3

- Start on Windows, right after a stop of the same runs, shows the check line of this start.

## 1.0.2

- Run in a terminal keeps a quoted path of the run's command line as one word.

## 1.0.1

- Several live session tabs on Windows update as often as one (the server shares a reading
  of the session between the tabs that wait for it).

## 1.0.0

- The first public release, under the GNU General Public License, version 3 or later. Copied command lines are quoted for
  PowerShell on Windows.

## 0.33.0

- **The message panel updated in place (D-55):** a draw of the panel makes its
  blocks as before (the info line, the alerts, the notes, a row for each field and branch, keyed
  by their path) and changes only what differs from the last draw (`panelReconcile`, `morph`: the
  text of a value, a class, the old value of a lit field), so a row is the same element from draw
  to draw. While following live: no lost clicks on the tree (a press that spans a draw still opens
  or closes a node), a selected value stays selected, and once the panel is scrolled the row at
  its top keeps its place (`anchorTake`, `anchorShift`). The structure with no message, an error,
  the find box marks, the menus and the keys are as before.
- **The warnings one line (D-55):** the alert lines of the warnings at the top of
  the message panel are now one line, always there and 22 px high in each case (`warningsLine`):
  "⚠ N warnings ▸" and the first warning's text cut with an ellipsis, or "No warnings" pale. It
  is a button (Enter, Space; `aria-expanded`) with no menu; a click opens the list of the
  warnings below it (the same `.alert.w` lines) and the arrow becomes ⌄, a click closes it. Open
  or closed stays for the next messages, kept in the page's state as its width (`warnOpen`); closed by default.
  At the top of the panel (not scrolled) the tree no longer moves between messages with 0 and 2
  warnings. The warned fields stay red in the tree; errors, unmatched and partial notes as before.
- **SIRR Field, the look of D-52/D-54:** the top bar a panel (the field picker a
  box with ∿, the value a pill, Watch / Chart / What changes a quiet segment, Changes as
  anomalies a pill with the accent while on). What changes: a head panel (find box, Group [*]
  On/Off, the count of decoded messages, the help in the tooltip of an `i`), the table framed
  with a dark bold sticky head, the change count beside a full-width bar, First and Last as
  `#N` with the time pale after it, the fields that never changed in one row "N fields never
  changed" that opens (kept). The Watch list in the same table. The chart: its summary as pills
  (a tint only for the rule and the warnings), a panel with the value axis or the lane names in
  a left gutter, a time axis below, light grid lines, "changes" named; on hover a dashed line
  and a box at the pointer (the line under the chart is gone). The list of changes: a "Changes"
  header with a count pill, the transitions as chips (a click shows only those changes, of those
  listed; ✕ all), a framed list with a dark head; its width 360 px, dragged from 240 to 600 px
  (kept).
- **Together in the session tab's look (D-54):** the list at the left is a framed panel with a dot
  of each session's colour before its name; each session is a card with its colour as a dot in
  its head, the message number, the time in a pill and how long before the chosen moment it came
  (ms below a second, s from a second on); an error or a warning is a tinted line in the card.
  The tree, the menus, the keys and the timeline are as before.
- **The rules preview, small changes (D-54):** the page reads as before (the same order, lines
  and text). A pill starts the status line: green "OK" before "N rules active", or red with the
  problems. Each decision table is in a thin frame with a dark bold head row and no lines between
  rows; the row under the pointer is highlighted; a gap row stays yellow. The field chips have
  round corners; the chip and the table of the field in the editor have a blue edge.
- **The time between two messages:** Shift+click on another change (list or chart) keeps the
  message selected as a mark; both rows are coloured (the mark paler), the chart shows both
  lines and the range between them with its time, and below the list
  "#A → #B · time · N messages · M changes between" with ✕. A plain click or ✕ takes the mark away.

## 0.32.0

- **The chart follows the selected message (D-53):** a line at the message selected in the
  session tab on every chart of SIRR Field; for one field its value there in the header
  ("fault (3) · #612", "— · #N" when the message lacks it); the change at or before it marked in
  the list of changes. The list of changes keeps its scroll place when the chart reloads.

## 0.31.1

- No change in the extension: the version follows SIRR 0.31.1 (the Windows installer asks to stop
  what still runs before an update).

## 0.31.0

- **Session tab, a new look (half of the send form's):** the bar, the timeline, Rule hits and the
  message are panels on a slightly lighter ground; LIVE is a green pill; Warnings above zero is an
  amber pill; buttons have small corners; the list keeps the editor's ground in a thin frame, with
  a dark bold header row and a bold selected row, and no row tones. The same rows, buttons and keys.
- **Find a field (D-53):** with no message the message panel shows the protocol's structure
  (types, arrays as [*]); a search box at its top marks the fields that agree (Enter / Shift+Enter,
  ↑ ↓, Esc); **What changes here** on the menu of a field or a structure; a grouped [*] row of What
  changes opens (▸) on the items that changed and "N items never changed".
- **Watch (D-53):** first on the menu of a field or a structure. One field: its chart. A structure
  or a [*] path: SIRR Field lists the fields in it that changed, grouped by structure ("k of n
  fields changed", "N fields never changed"); a click opens a chart with **← Watch: PATH**, back to
  the list as it was left.
- **Fix:** the send form uses the full width of its tab: Start sending stays at the right edge when
  VS Code is zoomed out; at most three columns of settings; Fixed fields rows have a width limit.

## 0.30.2

- **SIRR Details:** the Session view starts collapsed; Bytes and Rule hits stay open.
- **Bytes:** the fields are blocks: each top-level field a band of one of two calm tones, so
  neighbours stand apart; the field under the mouse is filled in yellow and the rest dims; a card
  under the dump names it with its value, its type and its bytes (it replaces the small label); the
  field selected in the message panel is filled the same way.
- **Send form, a new look:** the same rows and settings, as panels on a slightly lighter ground,
  inputs as darker wells, in the colours of the theme (dark, light, high contrast). Every setting is
  always in view (Rules and amount, Testing, Values): **More and its chips are gone**. The state is a
  pill (grey "not sending", green "SENDING" with the numbers); Start / Stop sending has the most
  contrast. "Nothing on this computer listens on udp/N" is an amber line with **Listen on udp/N**,
  which listens there with the form's protocol. The dialogs take the same inputs and buttons.
- **Fix:** Anomalies, a rule, its ✕ or Changes as anomalies no longer throw the session tab to the
  top: a live tab keeps following (the latest of the list), otherwise the nearest message stays selected.
- **Fix:** a send form of a saved line now shows "sending" (its status and ■ Stop sending) whenever
  a send of that line runs, whoever started it: ▷ of its row or of its target, a terminal, or a send
  that ran before the form opened; it goes back to ▷ Start sending when the send is stopped elsewhere.
  Its Stop sending stops that send too. The form and its row in the Send tree use one matching, so
  they always agree; a form that is not saved shows only the send it started.

## 0.30.1

- **A logo:** SIRR in block letters with an orbit; the activity bar, SIRR Details and SIRR Field
  show its one-colour S.

## 0.30.0

- **One live view for each port:** a port that starts again shows its new session in its ended live
  view (title, LIVE, SIRR Details, SIRR Field and the status bar follow) instead of leaving one tab
  per start; a live Together view does the same. A tab opened from Recordings, or one that shows an
  older session, is never changed.
- **New session** is the new name of Save in a live view ("New session: keep this one, start the
  next (s)"); the key `s` and what it does stay. Reset keeps its name.
- **Keys guide:** `?` in a session tab or Together (and **SIRR: Show the keys**) shows every key of
  the tab in a narrow list on the right, grouped by what you want to do; the tab keeps running and
  its keys keep working; `?` or Esc closes it.
- **Save as a saved run…** asks in VS Code's box at the top (pick a saved run or type a new name)
  instead of a form in a tab; the live view stays in front.
- **Replay** runs in SIRR's server: it shows in Send while it sends, and its ■ stops it.
- **A changed rules file** is a chip in the bar of a session still recorded, "rules changed ·
  restart the port" (its tooltip: it keeps the rules it started with; stop and start the port to
  use the new rules). A CodeLens says "not checked" for a rule newer than the session.
- **Rule hits** is a view of SIRR Details (between Bytes and Session): every rule broken in the
  active session tab; a click shows only its messages in the tab. The tab keeps one line: the rule
  broken most, "+N more" and the warnings; a click on it shows the view. The message gets the
  height of the list.
- **Stop** that finds nothing to stop says so. Monitor and the status bar name the same saved run.
- **Monitor:** a port in *not saved* keeps its row after it stops (■, Stop every run, a terminal or
  by itself), with its protocols and ▶; Remove… or saving it into a saved run takes it away. A
  port row that does not listen has **+ Add a protocol…** (several at once; a drop still works);
  an empty one says "no protocol yet". `≠ other` and its recording show only from the first
  datagram no protocol of the port reads, with their count. A protocol's row names only the ports
  it listens on or a row holds it on.
- **Words:** no "not saved" in a session's bar; no decision numbers in forms and settings; Add a
  protocol ends with "NAME is ready." and **Listen on a port…**; a port's tooltip shows its start
  in local time.

## 0.29.1

- **Bytes:** the field under the mouse in the theme's find-match colour and bold; the byte under
  the mouse outlined.

## 0.29.0

- **Several rows** in Protocols, Monitor, Send and Recordings (Shift, Ctrl+click); **Delete** (⌘⌫ on
  macOS) removes them after one question.
- **Starting a port** shows "SIRR: starting udp/N…"; a second start of the same protocols is fast.
- **Bytes:** the field of the byte under the mouse, and its bytes lit.
- **Together:** right-click menus on rows, headers and fields; the fields as a tree with Expand all
  (e) and Collapse all (c); Show bytes (p).
- **Fixes:** scrolling up in a live Together stops following; a port started again gets a new live
  tab.

## 0.28.2

- **Installs on older VS Code versions again** (0.28.0 and 0.28.1 asked for 1.140 or later, and
  older VS Code versions refused them). Needs 1.106 or later, the lowest version with every feature.

## 0.28.1

- **Expand All and Collapse All** in Protocols, Monitor, Send and Recordings, with SIRR's own
  icons.

## 0.28.0

- **Needs VS Code 1.140 or later** (corrected in 0.28.2: 1.106 or later).
- **Monitor:** one row for each port, its protocols and `≠ other` under it; a click opens one live
  view of the port. The Listen form takes several protocols. "Open a port…" listens only after
  ▷, so dropped protocols need no restart. Recent is gone.
- **Send:** a tree of targets: "Send to a port…", drop protocols on it, ▷ on one protocol or on
  the target for all.
- **Live tab:** `s` and `r` (and Save, Reset… in the "…" menu) for the whole port.
- **Go to (g):** the events around the selected message (changes, every warning, gaps, drops); the
  list grows as you go.
- **Icons:** SIRR's own icons for every button, menu item, Quick Pick and tree row; expand all and
  collapse all in the session tab.
- **Timeline:** always shown.

## 0.27.0

- **Send form:** one line (protocol → host : port at N /s, Start), the rest behind More with
  chips; no CLI flags on the labels.
- **While it sends:** "● 3,412 sent · 10.0/s · 5 min 41 s · 1,588 left"; how it ended when it
  stops.
- **Send tree:** one list as Monitor; one row and one button for each send; the rate on a ● row.
- **One trash** for every move to the trash (the terminal's r too).

## 0.26.0

The UI as one product: the same words, keys and icons in every tree and tab.

- **Names:** a run is `protocol@port`; "Move to trash…" replaces "Delete" for a protocol; one date form.
- **Keys:** `]` `[` (next and previous change of the selected field), `←` `→` `Shift+←` `Shift+→`
  (one second, one minute), `Backspace` (back), `g` with `+N`, `-N`, `+Ns`, `-Ns`; Together has PgUp,
  PgDn, `n`, `N`, `g`. The terminal's `n` and `N` now mean anomalies, not changed fields.
- **Live tab:** rate, time since the last datagram and source in the bar; "NO DATA 12 s" after the
  timeout; closing a live tab asks first (setting `sirr.askOnCloseLive`).
- **Monitor:** one list of ports (the Running section is gone); one inline button and a menu on each
  tree row; "Listen on a port with this protocol…" and "Send with this protocol…" on a protocol.
- **Recordings and Recent:** rows with date, duration, messages and anomalies; "Move to trash…" for a
  session (asks first, closes its tabs).
- **Menus:** right-click menus in the session tab, SIRR Field and Together; title icons on a session
  tab (Open in Together, Replay…, Export…, Show bytes; Stop and Open in a terminal… when live).
- **Languages and icons:** "SIRR Rules", "ImHex Pattern" and "Kaitai Struct" (`.ksy` no longer opens
  as plain YAML; use Change Language Mode to go back); own icons for the SIRR objects.
- **Value filter:** "Show only messages with this value" in the menu of a field.
- **Fixes:** `g` with a time no longer skips messages in that second; an array rule section shows
  its warnings in the CodeLens; an empty tree row has no expand arrow.
- **The Bytes view.** Copy as Hex stream, Hex + ASCII, Hex dump, C array or
  Escaped string (right-click, or the copy icon); the dump follows the width of the side bar and
  looks as a code block.

## 0.25.2

"Remove this line" (✕ on a line of a saved run or a saved send) asks first, in a modal message.
It is next to ■, and a wrong click removed the line with no question.

## 0.25.1

What changes has the "Group [*]" switch of the browser viewer: on, the elements of an array are one
row (`samples[*].value`); off, each element has its row. On by default; the choice is kept.

## 0.25.0

Live performance: the tabs read and draw only what is new, with one request for each look on
kept connections; a tab that is not shown waits. Rule hits and a chart's changes come in
pages. A list of more than 838,860 rows no longer stops there. When the oldest data files are
removed for the disk limit, a paused tab keeps its message. New setting `sirr.logLookTimes`.

## 0.24.0

Build protocol: a button on a `.hexpat` or `.ksy` builds the protocol from it; Kaitai's and the
converter's problems are in Problems on their line. Long live sessions: rule hits and Together
handle only what is new.

## 0.23.4

Live views at least 10 times a second (session tab and Together, reading only what is new);
the panel tab is "SIRR Field" and comes to the front for ∿ Chart a field and What changes
(new buttons in the session tab); "⚠ N gaps, not checked: …" above a rules field with gaps;
the list header no longer runs over Rule hits in a narrow tab.

## 0.23.3

The live session tab looks 4 times a second (was once) and reads only what is new: messages
come a few at a time, not as a jump once a second.

## 0.23.2

Fixes: a protocol dropped on Monitor or Send did nothing (VS Code's empty placeholder came
first); a live tab stayed "LIVE" after a run that received no message stopped; notes of
the rules check (gaps, duplicates) were errors in Problems, now Information.

## 0.23.1

Fixes: "+ send…" and a drop on Send (`sendPanels.open is not a function`); a protocol
dropped on Monitor or Send did nothing (its own drag data type now); rules files on
Windows were "not a rules file of a protocol" (drive letter case), so the rules preview,
Problems, hover, completion and CodeLens did not work; Add a protocol with the Windows
package did not find the Kaitai Struct compiler; the live session tab flickered with every
new message.

## 0.23.0

The UI of D-34, VS Code's own: a session tab per session (the messages with what changed,
Rule hits, the message; live: click to pause, "↓ N new"), the SIRR: Field panel view,
Together in a tab (and live for a saved run), rules files with hover, completion, Quick Fix
and the warnings of each rule, an input box for a dropped protocol, a question before a
restart, the Send form without a dialog, the status bar list of what listens, Recordings
with Together, Replay… and Export…, Open in terminal, and a walkthrough. SIRR Details holds
only the Session view; the framed browser viewer and the SIRR Details Outline are gone.

## 0.22.0

New screens: a send form per send (every option of
`sirr send`, the command line, the next messages from SIRR's own generator, Start /
Stop sending, Save to…); small forms instead of question chains for listen, add a
line, send to, save to, copy a protocol, a new rules file and add a protocol;
Protocols: + add protocol, ⧉ copy, + new rules file, Update…, Delete…; a run started
here opens its live view (`sirr.openLiveOnStart`), every Running row has "open live
view", and the status bar item opens it.
- **Rules preview**: "SIRR: Open Rules Preview to the Side" (editor title button, Ctrl+K V)
  shows a rules file's decision tables beside it, with the gaps; refreshed on save and
  while typing; a click on a row goes to the rule.
- **Outlines** of `.hexpat` (from the converter's parser), `.ksy` and rules files in SIRR
  Details and in VS Code's own Outline and breadcrumbs (a DocumentSymbolProvider).

## 0.21.4

- With `sirr.python` empty, the extension finds the Python of the SIRR Windows package
  (`%LOCALAPPDATA%\Programs\SIRR\python\python.exe`) before `python` on PATH. When the
  Python found has no SIRR, the message says where to point `sirr.python` and offers
  **Open Settings**.

## 0.21.2

The SIRR Details secondary side bar (Message, Rule hits, Outline; an activity bar
container on older VS Code versions); the viewer fits an editor tab (no page scrolling).

## 0.21.1

Protocols is the first view in the SIRR activity bar (Protocols, Monitor, Send, Recordings).

## 0.21.0

The viewer in an editor tab (a running or a recorded session), drag and
drop of a protocol onto Monitor and Send, rules files checked on save into Problems, the
schema and the conversion report opened from Protocols, running sends from `/api/sends`.

First version: the SIRR activity bar container with the Monitor, Send,
Recordings and Protocols views, the `sirr.*` commands, the status bar item and the
Output channel that shows every command line run.
