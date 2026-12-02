# Changelog

## 1.0.7

- **License:** SIRR is licensed under the GNU General Public License, version 3 or later
  (`GPL-3.0-or-later`), from 1.0.0 on. The history of the repository was written again for
  this: every commit has new identifiers, and so do the tags `v1.0.0` to `v1.0.6`. A clone made
  before takes the new history with `git fetch origin`, `git reset --hard origin/main` and
  `git fetch origin --tags --force`. The release packages are built again; SIRR works as in 1.0.6.

## 1.0.6

- **Offline bundle, Windows:** `install-windows.cmd` stopped with "C:\...\tools already exists":
  the source has a `tools` folder of its own, and the installer made one again for Java and the
  Kaitai Struct compiler. They now go into the existing folder. The installer marks its folder,
  so that an installation that stopped halfway is removed and made again on the next run.

## 1.0.5

- **Windows, SIRR from source in a virtual environment:** a run started through the report
  server (Monitor's Start, VS Code, `/api/start`) waited 30 s and said it did not listen,
  although it ran. There `python.exe` is a launcher that starts the interpreter as its child,
  and the server waited for a running file with the launcher's pid. A running file now also
  names its parent process, and the start answers with the run's own pid. The Windows package
  was not affected.
- **Offline bundle, Windows:** `install-windows.cmd` takes the first of `python`, `py -3` and
  `py -3.14` to `py -3.11` that runs and is Python 3.11 to 3.14 (before, `py -3` was taken
  even when it was not one of those). An earlier installation of the script in the target
  folder is removed and installed again; any other existing folder is still refused. `-Test`
  runs the tests as continuous integration does (the timing tests alone, after the others).
- **`check-windows.cmd`** (next to the GitLab bundle): checks the files, installs the Windows
  package, the extension and the offline bundle, runs the full test suite and writes a report.
- **Tests:** the tests that start `sirr send` find its status file through a launcher too;
  continuous integration runs the Windows tests in a virtual environment.

## 1.0.4

- **Several live tabs on a slow machine:** each look held the session's lock alone until its
  answer was written, so on a slow machine or file system (Windows) the looks of several tabs
  went one after the other: 9 tabs got about 1 update a second each, 1 tab about 8. A refresh,
  which reads what is new and changes what is kept, still runs alone; the looks that waited
  for it now read and answer together.
- **`sirr --help` on Linux and macOS** wrote the paths of the data folder with Windows separators
  (`protocols\NAME\NAME.ini`); it writes them as the system does.
- **README:** rewritten: a hexpat example, how the parts connect, install for each system (the
  Windows package and the `.vsix` are on GitHub Releases), rules, commands, the data folder and
  how to run the tests.
- **Tests:** the capacity tests take the fastest of 3 rounds (another process or a busy disk
  only slows a round); CONTRIBUTING.md runs the timing tests alone, as continuous integration
  does.

## 1.0.3

- **A start after a stop on Windows** (Monitor's Start, VS Code, `/api/start`) could show the
  check line of the earlier start ("Check of udp/N (a, b): 0.01 s" instead of "kept result")
  and its error lines. The starts of a run name share one log, and a stopped run writes its
  last lines ("Stopped.", its sessions) after the stop has answered. On Windows the stopped
  process wrote them at its own place in the log, over the first line of the next start. The
  log is now opened so that every process adds at its end, as on Linux and macOS.

## 1.0.2

- **Windows, output to a pipe or a file:** `sirr` writes UTF-8 there. It wrote the ANSI code page
  (cp1252): a character outside it (the terminal's ▸ ● ⚠, an arrow in a message) stopped the
  command, and one inside it (µ, —) reached the VS Code extension and the run logs, which read
  UTF-8, as another character. A console is as before.
- **`sirr protocol update` with a parser open:** the old parser folders go aside before the new
  schema is written, both or neither. When a file of one stays open in another program (a run or
  `sirr report` reading it, Windows), nothing is changed and the command says so; before, the new
  schema was written and the protocol was left without its parser.
- **A run's command line with a quoted path** (a space or a quote in it) is read as one word by
  the viewer's Save of a run and by VS Code's Run in a terminal; they split it at each space.
- **Stopping a run** waits up to 30 s (was 5 s) for each step to finish what is queued. On a slow
  disk the writing was cut off with the process: the records left were lost and the session was
  not ended. A usual stop ends at once, as before.

## 1.0.1

- **Several live tabs on Windows:** each look of a live session read what was new under the
  session's lock, one after the other. On Windows a reading can take 10 to 100 ms (a busy disk
  after many files were written, or a virus scanner), so 9 tabs got about 1 to 8 updates a second
  each instead of about 11. Looks that wait while another one reads now share a reading that
  began after they asked: they see the same messages, and 9 tabs update as often as one. A
  look also keeps the index and data files it reads open until it ends (4 opens instead of
  about 12; on Windows an open costs far more than a read).
- **A file written once and put in place on Windows** (a run's running file, the kept result of
  the check before start, a saved run or send) waits up to about 2 s while a virus scanner holds
  the new file (it waited 0.1 s): a run could fail to start, and the check of a port ran again
  at the next start.

## 1.0.0

The first public release, under the GNU General Public License, version 3 or later (see `LICENSE` and `THIRD-PARTY-NOTICES.md`).

- **Windows:** a copied command line is quoted for PowerShell (a quote in a path is doubled), so
  it gives the same words when it is pasted into the VS Code terminal. A file that another SIRR
  process replaces or reads at the same moment is tried again for a moment instead of failing
  (running files, saved runs and sends, `session.json`, change files, the check cache, the send
  status file); moving a session to the trash moves all of it or nothing; `protocol add` and
  `protocol update` report an old parser folder they cannot remove instead of putting the new
  parser inside it. `sirr report` stops at once even with a connection kept open.
- **Parsers are loaded without writing `.pyc` files**, so a session's parser folder holds only
  what SIRR wrote (the disk limit counted the cache files before).
- **Documentation:** a short `README.md`; the full reference in `docs/REFERENCE.md`; new
  `CONTRIBUTING.md` and `SECURITY.md`; `docs/DECISIONS.md` in English with its open questions.
- The offline bundles and the `.vsix` carry the license files, and the GPL-3.0 text of the
  Kaitai Struct compiler that the bundles include.
- Tests run on Ubuntu 24.04 (Python 3.11 and 3.13) and Windows (Python 3.13) in GitHub Actions.

## 0.33.0

- **SIRR Field in a new look** (as the session tab): a top bar panel, What changes with a find
  box, Group [*] On/Off, a bar beside each count, First and Last as the message number with its
  time, and the fields that never changed in one row that opens; the chart with a value axis, a
  time axis and a box at the pointer; the list of changes with its transitions as chips (a click
  filters the list) and an edge to drag.
- **The time between two messages:** Shift+click a second change (in the list or on the chart):
  both stay marked and SIRR Field says the time, the messages and the changes between them.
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
- `/api/changes` gives the time of each field's first and last change (`first_ts`, `last_ts`).
- **The live message panel keeps its rows (D-55):** while the session tab follows a live session,
  the message panel is no longer drawn again for each message: its rows stay, only the values
  that changed change (lit as before), and rows come or go only where the tree changed (an array
  longer or shorter, a node opened or closed). A click on the tree is no longer lost, a value can
  be selected with the mouse, and once the panel is scrolled the row at its top keeps its place
  when warning lines above it come and go.
- **The warnings of a message are one line (D-55):** in the session tab's message panel the
  warnings are one line above the tree, always there: "⚠ 2 warnings ▸" and the first warning's
  text, or "No warnings" pale. A click (or Enter, Space) opens their list below the line and
  closes it again; it stays open or closed for the next messages. So the tree no longer moves down
  and up when a live message has more or fewer warnings than the one before.

## 0.32.0

- **The chart follows the selected message:** in SIRR Field a line at the message selected in the
  session tab, the field's value there in the header ("fault (3) · #612"), and the change at or
  before it marked in the list of changes.

## 0.31.1

- **Fix: updating while SIRR still runs.** Runs, sends and replays started from VS Code keep
  running after VS Code closes (on purpose), so `install.cmd` could not replace the files. It now
  lists what runs ("udp/5005: meter, since …"), asks "Stop them now? [y/N]", stops them cleanly on
  y (a run's session is closed and kept) and installs; on N it changes nothing and says what to
  do. VS Code still open is named. Double-clicked, its window waits for a key at the end.
- `sirr status --json` for programs.

## 0.31.0

- **The session tab in a new look**, half way to the send form's: panels for the bar, the
  timeline, Rule hits and the message; a green LIVE pill and an amber Warnings pill; the list as
  before, with a dark header row and no row tones.
- **Find a field:** with no message the message panel shows the protocol structure; a search box
  marks the fields that agree; What changes here on a field's menu; a [*] row of What changes
  opens on the items that changed.
- **Watch:** on a field's or a structure's menu: one field opens its chart; a structure lists the
  fields in it that changed, by structure; a click opens a chart, ← goes back to the list.
- **Fix:** the send form uses the full width of its tab, so Start sending stays at the right edge
  when VS Code is zoomed out.

## 0.30.2

- **The send form in a new look.** The same rows and settings as panels on a slightly lighter
  ground, inputs as darker wells, in the colours of the theme. Every setting is always in view
  (More and its chips are gone). A state pill ("not sending", green "SENDING"), the Start / Stop
  button with the most contrast, and "Nothing listens on udp/N" as an amber line with Listen on
  udp/N.
- **Bytes: the fields are blocks.** Neighbouring top-level fields stand apart in two calm tones;
  the field under the mouse is filled in yellow and a card under the dump gives its path, value,
  type and bytes. The field selected in the message panel is filled too.
- **Fix: a send form shows "sending"** whenever a send of its line runs, whoever started it (the
  row's ▷, the target's ▷, a terminal). The form and its row use one matching.
- **Fix: the Anomalies filter no longer jumps to the first message.** A live tab keeps following;
  otherwise the nearest message stays selected. The same for a rule from Rule hits.
- **SIRR Details:** the Session view starts collapsed.

## 0.30.1

- **A logo.** SIRR in glowing block letters with an orbit ring: the extension's icon and the top of
  the READMEs. The activity bar, SIRR Details and SIRR Field show its one-colour block S (before,
  a pulse line).

## 0.30.0

Fixes and changes in VS Code (D-51).

- **One rule for the saved run of a port.** A port that was started and then saved into a saved
  run belongs to it everywhere: Monitor, the status bar, `sirr status`, `sirr stop --saved` and the
  saved run's Stop (before, that Stop did nothing and the status bar said "not saved"). A stop
  that stops nothing says so.
- **A replay shows in Send** as a row with its Stop (`POST /api/replay`; it writes the status file
  of a send). Before, it was a hidden process.
- **A changed rules file is told.** A running session keeps the rules it started with (New session
  does not read the file again); the live view shows the chip "rules changed · restart the port",
  and the CodeLens of a rule the session did not check says "not checked in …".
- **A warning row always has its text.** A growing session is served up to the last message
  whose anomaly line is read.
- **Rule hits:** one summary line in the session tab; the full list is a view of SIRR Details.
- **Monitor:** a port that is not in a saved run keeps its row after it stops; `+` Add a
  protocol… on a port row that does not listen (a drop still works); `≠ other` and its recording
  show only when a datagram arrived that no protocol reads, with the count; a port that starts
  again shows its new session in its live view instead of opening one more tab.
- **Words:** the session action "Save" is "New session" (the key `s` and `sirr session save` are
  unchanged); no decision numbers and no folder paths in the forms; after Add a protocol:
  "<name> is ready." with Listen on a port….
- **Keys:** `?` shows the keys of a session tab and of Together as a list beside the page.
- **Save as a saved run…** asks in the box at the top; the live view stays in front.

## 0.29.1

- **Bytes: the field under the mouse stands out.** Its bytes are shown in the theme's find-match
  colour and in bold (before, the word-highlight colour was too close to the background), and the
  byte under the mouse is outlined; high-contrast themes also get a border.
- **Development:** the test suite runs in parallel (`pytest -n auto`, about 2 minutes instead of
  about 9.5); `pytest -n auto -m "not slow"` is a quick run of about 30 s.

## 0.29.0

Several rows and Delete, a fast start of a shared port, the field under the mouse in Bytes, and
Together with menus and a field tree (D-50).

- **Several rows in the trees**: Protocols, Monitor, Send and Recordings select
  several rows with Shift and Ctrl+click. Delete (⌘⌫ on macOS) and the remove item of a row's menu
  remove the selected rows, each with its own action, after one question that names them.
- **A fast start of several protocols on one port**: the result of the check before
  start is kept in the data folder (`.cache/checks/`), so the next start of the same protocols takes
  no check. The sample generator stops as soon as a sample is larger than a datagram (a first start
  with a large schema went from over a minute to under a second). `sirr run` prints how long the check took. The
  control API waits up to 30 s for a start; VS Code shows "SIRR: starting udp/N…" while it waits.
- **The field under the mouse in Bytes**: a small label names the field of the byte
  under the mouse ("header.sequence · bytes 4–7") and its bytes are lit. `sirr protocol add` and
  `update` also make a parser with field positions for it; run `sirr protocol update NAME` once for
  a protocol added before.
- **Together** (D-50): right-click on a row or a column header: Open in its session
  tab, Show bytes (p), Copy row, Copy message as JSON; on a field: Open in its session tab, Show
  bytes (p), Copy value, Copy path. The fields are a tree with one fold state for all columns, with
  Expand all (e) and Collapse all (c). `p` shows the selected message in the Bytes view.
- **Fixes:** scrolling up in a live Together stops following (before, every new message took the
  list back to its end); a port that starts again gets a new live Together tab, not the ended one;
  Copy message as JSON works when the session's tab is not open.

## 0.28.2

- **The VS Code extension installs on older VS Code versions again.** 0.28.0 and 0.28.1 asked for
  VS Code 1.140 or later, so older VS Code versions refused them ("not compatible"). The requirement is now the
  lowest VS Code with every feature of the extension, 1.106 (the Bytes view in the secondary side
  bar; D-42 point 3, corrected).

## 0.28.1

Expand all and collapse all in every tree of VS Code (D-48, D-49).

- **Protocols, Monitor, Send and Recordings** each have Expand All and Collapse All as the last
  two buttons of their title, with SIRR's own icons (the same as in the session tab). Before,
  only Recordings had Collapse All, with VS Code's icon.

## 0.28.0

Several protocols on one port, events in Go to, s and r in VS Code, and SIRR's own icons
everywhere (D-41 to D-47).

- **A saved send starts all its lines at once** (D-41), as a saved run does; each line keeps its
  own rate and a failed line does not stop the others. `--saved` sends its lines together.
- **A protocol alone on its port is always selected** (D-42, Q-02): a datagram it does not read
  to its last byte goes to the port's unmatched session `port-<N>-unmatched` with its reason (for
  example "meter: 3 bytes left"). The screen no longer flickers between two message types, and the
  note at start about other message types is gone. The unmatched session of a protocol's port is
  live while the port listens.
- **No limit on the number of runs** (D-42): `sirr run` takes any number of protocols and ports.
  The terminal keeps 1 to 9 for the first nine runs; `0` shows the next run.
- **`sirr session save --port N` and `sirr session reset --port N`**: the terminal's s and r for
  a run in the background. Every protocol of the port and its unmatched session end at the same
  moment; no datagram is lost. Reset asks y/N unless `--yes`.
- **VS Code requires 1.140 or later** (D-42).
- **VS Code, Monitor** (D-43, D-47): one row for each port, `udp/5005 · meter, status · listening`,
  with its protocols and `≠ other` under it; a click on the port opens one live view of the port.
  The Listen form takes several protocols; a drag of several protocols takes all of them. "Open a
  port…" makes a port that listens only after ▷, so protocols dropped on it need no restart.
  Remove from this port… on a protocol. Recent is gone (Recordings lists the earlier runs, D-46).
- **VS Code, Send** (D-43): a tree of targets. "Send to a port…" makes `→ 203.0.113.7:5005`;
  protocols dropped on it are its rows (each kept in one saved send file per target). ▷ on a
  protocol sends only that one, ▷ on a target sends all that do not send yet; ■ stops all. The
  form's "Save to…" is "Save".
- **VS Code, live tab:** `s` and `r` (and Save, Reset… in the tab's "…" menu) save or reset the
  sessions of the port; the tab moves to the next session.
- **VS Code, Go to (g):** under the empty input, the events around the selected message: changes
  of enum and boolean fields, every message with warnings, gaps in reception, drops. The list
  grows when you come near its first or last row (D-45).
- **VS Code, icons** (D-44, D-46): SIRR's own icons everywhere VS Code takes an icon file:
  buttons, menu items, Quick Picks and tree rows, also new icons for a saved send, a send that
  does not send, a run's folder, "not saved", and expand all / collapse all in the session tab.
- **The timeline** is shown always, also without anomalies (D-45).

## 0.27.0

Send as one product, and one trash (D-39 and D-40).

- **One trash.** The terminal's r and the "no" after q move a session into the data folder's
  `.trash`, where `sirr session delete`, `sirr protocol delete` and `sirr migrate` also move
  things. The disk limit removes the run's sessions in that trash first, then those in an older
  `recordings/<run>/.trash`, then recorded sessions. Nothing new goes to a run's own `.trash`.
- **The Send form: one line, then More.** The top line is protocol → host : port at N /s, Save
  to… and ▷ Start sending (off until the port is set). The rules file, stop after, the testing
  settings, the values, the seed and keep are behind More; each one that is not its default shows
  as a chip with ✕. The labels have no CLI flags; the "runs:" line is the one place for the
  command. Fixed fields and the preview stay.
- **While it sends.** The form shows "● 3,412 sent · 10.0/s · 5 min 41 s · 1,588 left", and
  when the send ends "Sent 5,000 in 8 min 20 s" (or the problem). Above the preview: the number
  sent last.
- **The Send tree is one list, as Monitor.** One row for each send: saved lines ○ or ● with the
  rate, the sends that are not saved below them (an open form, or a send from a terminal); a form
  that sends and its process are one row. One button (▶ or ■), the rest in the menu, which starts
  with the click action. "Open" and "Sending now" are gone.
- **A send reports what it sent.** `sirr send` keeps `.sending/<pid>.json` in the data folder
  (sent, rate, count, left, the last datagram; per line for `--saved`), at most twice a second.
  `/api/sends` gives these fields, also for a send started in a terminal. SIGTERM ends a send as
  Ctrl+C does (the totals are printed, the status file goes).

## 0.26.0

The VS Code UI as one product (D-38).

- **Words and names.** A run is named `protocol@port` wherever one run is named (the live view
  `demo@5001 · live`), so two protocols on a shared port get two titles; `udp/PORT` is only for an
  action on the whole port. "not saved" replaces "ad hoc", "Open" is the session tab ("viewer" is
  only the browser viewer), and the live view is called "live view". "Changes as anomalies (d)"
  and "Move to trash…" (for a protocol; "Delete" had the same behaviour) are the new names. Dates
  have one form ("Nov 24 14:29", with the year when it is not this year).
- **Keys.** [docs/KEYS.md](docs/KEYS.md) is the one table of keys for the terminal monitor, the
  VS Code session tab and Together, and the browser viewer; a test checks the three key maps
  against it. Visible changes:
  - **Terminal: `n` and `N` now go to the next and previous anomaly** (anomaly view and
    `sirr review`). The changed fields moved to `.` and `,`. `a` opens and closes the anomaly view.
  - **Browser viewer: `r` no longer reloads.**
  - **Session tab:** one selected field (the last one clicked or charted); `d` and `f` act on it.
    New keys: `]` and `[` (next and previous change of the selected field; also with AltGr),
    `←` `→` (one second), `Shift+←` `Shift+→` (one minute), `Backspace` (back to where the last
    jump started). `g` also takes `+N`, `-N`, `+Ns` and `-Ns`.
  - **Together:** PgUp, PgDn, `n`, `N` and `g`.
- **The live tab.** The bar shows the rate (the last 2 s, as the terminal), the time since the last
  datagram and the source of the latest datagram. After the run's timeout "● LIVE" becomes
  "NO DATA 12 s" (the timeout is in the running file and `/api/running`; older files: 5 s). A
  changed field stays lit for four draws. Closing a live tab asks first ([Stop recording] or
  "Keep recording") unless the run has ended, the window closes or another live view shows the
  run; the setting `sirr.askOnCloseLive` turns this off. "Stop every run" asks and lists the runs.
- **Monitor and the trees.** Monitor is one list of ports: the Running section, its "open live
  view" rows and "nothing listens" are gone. The top row is always Ports; saved runs are groups by
  name, and the runs that are not saved are one more group. A line shows ○ or ● "listening"; a
  click on a ● line opens its live view. Each tree row has one inline button (▶ or ■) and a menu
  for its other actions; Remove and Move to trash end in "…" and ask. A protocol gets "Listen on a
  port with this protocol…" and "Send with this protocol…"; its Copy button and the "+ new rules
  file (a copy)" rows are gone. "Open in the browser" stays only on a recording. Update from a
  file and Build protocol share one flow; Build protocol is also in the right-click menu of
  Explorer.
- **Recordings, Recent and the trash.** A session row in Recordings shows its date, duration,
  messages and anomalies ("Nov 24 14:58 · 12 min · 100,000 msg · 3 ⚠ 0 ✗"), with the folder in the
  tooltip; a session recorded now shows "recording". Recent rows read "demo@5017 · Nov 24 14:46".
  The list keeps the rows of ended sessions: 120 sessions in about 2 ms after the first request
  (73 to 83 ms before). **New `sirr session delete RUN/SESSION`** moves a session into the data
  folder's `.trash` (as `protocol delete` does); it refuses a session that is recorded now. There
  is a control API action for it, and "Move to trash…" in VS Code, which asks first and closes the
  session's open tabs.
- **Menus.** Right-click menus in the session tab, SIRR Field and Together, with the keys in their
  titles. A row: Show bytes (p), Open in Together (t), Replay from this message… (an ended
  session), Copy row, Copy message as JSON. A field: Chart this field (f), Changes as anomalies
  (d), Next change (`]`), Previous change (`[`), Add a rule for this field… (a new section at the
  end of the protocol's rules file), Copy value, Copy path. A rule hit: Open the rule in the rules
  file. A chart point: Copy #N = value. A What changes row: Changes as anomalies, Copy path. A
  Together row: Open in its session tab, Copy row. The ⧉ button is gone.
- **Session actions and the bytes.** The title of a session tab has icons: Open in Together (t),
  Replay…, Export…, Show bytes (p); a live tab also has Stop and Open in a terminal…. Each of
  these runs one function from a tree row, a title icon, a menu or the Command Palette. The Session
  view keeps only started, ended, rules file, parser and command. One set of signs everywhere:
  ⚠ warnings, ✗ errors, ≠ unmatched, "dropped". The status bar reads
  "#7 · 11:12:05.185 · 1 ⚠ 0 ✗".
- **Languages and icons.** Own languages with syntax colours: "SIRR Rules" (`*.rules.ini`),
  "ImHex Pattern" (`*.hexpat`) and "Kaitai Struct" (`*.ksy`). **`.ksy` files now open as the
  "Kaitai Struct" language** instead of plain YAML; to go back, use Change Language Mode. The
  rules features follow the language and still the file name. Own flat coloured icons for
  protocol, `.ksy`, `.hexpat`, rules file, saved run, port (idle and live), recording, session and
  sending, in the trees, on the tabs and as file icons. Buttons stay codicons; the three "new"
  title buttons use +.
- **The value filter.** "Show only messages with this value" in the menu of a field: the list
  shows only the messages where that exact path has that exact value, with its count, in the place
  of the rule filter ("status.mode = idle ✕", Esc). One filter at a time. Values compare by JSON
  type and value (64-bit numbers exact). **New `/api/value-matches`** answers in pages of at most
  5,000 numbers. At 100,000 messages an ended session takes about 0.25 s once, then under 1 ms a
  page; a live session takes 1 to 2 ms a look.
- **Fixes.**
  - `g` with a time in the session tab compared text: it skipped the messages within that second
    and never matched a one-digit hour.
  - A rules section with an array path (`[samples[*].value]`) was read as `samples[*`, so its
    CodeLens showed no warnings. One shared reader of section headers now serves the CodeLens,
    completion, Problems, the quick fix, the preview and the outline.
  - A tree row with an empty list of children showed an expand arrow.
- **The Bytes view.** Copy the selected bytes, or all of them, as Hex stream,
  Hex + ASCII, Hex dump, C array or Escaped string (the formats of the browser viewer), from a
  right-click on the dump or the copy icon of the view. The dump follows the width of the side
  bar (16, 8 or 4 bytes a line; the ASCII column goes only when even 4 do not fit) and looks as
  a code block: a caption with the message, its time, size and source, the decode line, the
  bytes in a framed box; a byte and its character are marked together under the mouse.

## 0.25.2

- **"Remove this line" in VS Code asks first.** Its ✕ is next to ■ on a line of a saved run that
  listens, and it removed the line with no question. It now asks in a modal message, as the
  remove of a saved file does. The other lines stay; a run of the line goes on.

## 0.25.1

- **What changes in VS Code has the "Group [*]" switch of the browser viewer.** It asked
  always for the elements of an array as one row (`samples[*].value`); off, each element has
  its row (`samples[0].value`, `samples[1].value`, …). On by default; the choice is kept. An
  answer for the other grouping that comes late is not shown.

## 0.25.0

Live performance (D-37): the cost of a request about a session that is
recorded follows the data that is new since the last request, not the data recorded so far,
and the size of an answer has a limit. The numbers are from `scripts/benchmark_live.py` on
one macOS computer; Windows is not measured yet.

- **The report server keeps what it read of a live session** (`LiveSession`): the index, the
  rule hits, the fields, What changes and the charts count on from the last request. At
  300,000 messages: fields 555 ms to 2 ms, What changes 1,327 ms to 1 ms, a chart 1,703 ms
  to 5 ms.
- **Answers with a limit**: Rule hits gives an overview and pages (4.7 MB to 40 KB at
  300,000 messages); a chart lists the latest 500 changes and gives older ones in pages
  (`/api/chart-changes`). The tabs keep at most 1,000,000 numbers of a rule or a field.
- **One request for each look** (`/api/live`), on kept connections (HTTP/1.1 keep-alive).
  A tab that is not shown does not look. With 9 live tabs: no failed requests (5 to 9
  before), 9 connections (2,449 before).
- **Drawing in VS Code follows what is new**: counters, timeline and list count on; the
  page time of a look at 1,000,000 messages is 14 ms to 1.8 ms. A list of more than
  838,860 rows no longer stops at that row. The setting `sirr.logLookTimes` writes the look
  times to the SIRR output channel.
- **A shared port leaves out protocols by their exact size** before it decodes: 9 protocols
  of different sizes on one port, 725 µs to 83 µs for each datagram.
- **A removal for the disk limit does not start the counts again**: with 200,000 messages
  left, a chart just after a removal 1,190 ms to 24 ms; a tab takes the removed messages
  away from the start (0.6 KB read, 2.5 MB before) and a paused tab keeps its message. A
  look lists only the new drop events and data file ranges.
- API changes: `/api/rule-hits` and the chart's change list have a new shape (above); the
  browser viewer follows them.

## 0.24.0

- **Build protocol (D-36)**: in VS Code, a "SIRR: Build protocol" button on
  an open `.hexpat` or `.ksy` saves it and builds the protocol from it (`sirr protocol
  update`, or `add` the first time). The problems are shown like a compiler's: in Problems,
  on their line of the file you edit. Kaitai's YAML path is found in the `.ksy`; for a
  `.hexpat`, the converter now keeps the pattern line of each line it writes, so Kaitai's
  message about the converted schema lands on the pattern. A build that works clears them;
  a protocol that listens is restarted when you agree. Nothing is built on save.
- SIRR remembers the file a protocol was built from: `sirr protocol update NAME` needs no
  file; `/api/protocols` has `built_from`; `/api/protocol-add` has `problems`. In a terminal
  a problem is printed as `file:line:column: error: …`.
- **Long live sessions**: rule hits count on from what was counted (they read the whole
  session every second: 43 ms per 100,000 messages); Together merges only new messages
  into its order (it sorted all of them at every update).

## 0.23.4

Changes to the live views, the rules editor and `--rules` (D-35):

- **Live views at least 10 times a second**: the session tab and Together look every
  80 ms from the start of the previous look and read only what is new. Measured in VS
  Code at 50 messages a second: 12 updates a second, no long frame. Together reads only
  new messages too (it read every session's whole index once a second).
- **SIRR Field** (the panel tab's new name) comes to the front when the session tab asks
  for a field; the session tab's bar has "∿ Chart a field" and "What changes" buttons.
- **Gaps in the rules editor**: above the first rule of a field whose rules leave values of
  their condition fields unchecked, "⚠ 3 gaps, not checked: …"; a click opens the
  decision tables.
- **`--rules NAME` with no such file is an error** (`rules check`, `rules edit`) that lists
  the protocol's rules files and how to make a new one (`sirr rules copy`); it made an
  empty file that checked "OK".
- In a narrow session tab the list's header no longer runs over Rule hits.

## 0.23.3

- **The live session tab moves smoothly**: it looks 4 times a second (was once), so new
  messages come a few at a time instead of as one jump a second. A look that finds nothing
  new reads and draws nothing; one that does reads only the new part of the index
  (`/api/index?from=N`, new), so a long session does not make it slower. Measured in VS
  Code at 20 messages a second: an update every 270 ms, no long frame.
- **`sirr send --invalid` without active rules** stays refused (there
  is no rule to break) and now says so, and offers `--wild` for random values.

## 0.23.2

- **A protocol dropped on Monitor or Send still did nothing** in 0.23.1: VS Code puts an
  empty placeholder under each drag data type when the drag starts and the extension's
  data after it; the drop read only the first. It reads every item of its type now. Checked
  in VS Code: a drop on Monitor asks the port and starts the run, its live tab opens; a
  drop on Send asks host:port and opens the Send tab.
- **A live tab stayed "LIVE" after its run stopped** when the run had received no message:
  SIRR keeps no empty session, so the tab could not read it any more. The tab (session,
  Together, and the browser viewer) now asks whether the run still listens and ends:
  "This session ended without a message". One failed answer no longer breaks the session
  tab's list for good.
- **Rules notes were red errors in Problems** (a gap, a duplicate, a rule that narrows
  another): they are Information now.

## 0.23.1

Fixes for Windows:

- **"+ send…" and a protocol dropped on Send** said `sendPanels.open is not a function`:
  the open send forms were kept in a field with the name of the method.
- **A protocol dropped on Monitor or Send did nothing**: the drag carried the protocol's
  name under the Protocols tree's own data type, where VS Code puts its own data first.
  It has a type of its own now.
- **Rules files on Windows** (the rules preview, Problems on save, hover, completion,
  CodeLens): "is not a rules file of a protocol in the data folder", because VS Code
  writes the drive letter in lower case (`c:\`) and SIRR in upper case (`C:\`). The
  case does not count on Windows now.
- **Add a protocol from VS Code** said "the Kaitai Struct compiler was not found" with
  the Windows package: only `sirr.exe` put the package's compiler and Java on PATH, and
  VS Code starts `python -m sirr`. `sirr` does it itself now, whichever way it starts.
- **The live session tab flickered** with every new message: each second it drew the
  rows of its last block empty until they came again. They stay now; only new rows are
  asked for. Rule hits are drawn again only when they change.

## 0.23.0

- **The VS Code UI of D-34.** The extension has its own UI now; the
  browser viewer is no longer framed in VS Code (D-33):
  - **A session tab** for every session, recorded or live: filters, a timeline, the
    messages (each row says what changed, or the warning or error), Rule hits and the
    selected message with its changes and broken rules. A live session follows the latest
    message until you click one; "↓ N new" follows again. The keys of the browser viewer
    work in it; its actions are `SIRR:` commands.
  - **SIRR: Field** in the panel: the chart of a field, every change, What changes, As
    anomalies.
  - **Together** in its own tab; **Together (live)** for a saved run that listens; the
    setting `sirr.liveTabs`.
  - **Rules files**: hover, completion, a Quick Fix for a misspelt field, the squiggle
    under the wrong word, and the warnings of each rule in the latest session.
  - A dropped protocol asks only the port; a drop on a port that listens asks before the
    restart; "+ send" opens the send form at once (its protocol is chosen in it); the
    status bar lists what listens to open or stop; Recordings has Together, Replay… and
    Export…; Open in terminal; a walkthrough "Get started with SIRR".
  - SIRR Details holds only extra information (the Session view); the outlines are in
    VS Code's own Outline.
- **Control API**: `/api/rows` (what a message list shows for a range of messages, from the
  change files), `/api/schema` (the fields of a protocol's schema), and `folder` in
  `/api/list`.

## 0.22.0

- **VS Code with forms.** The extension now has screens and forms instead of
  chains of questions:
  - **A send form** in an editor tab: host, port, rules file, rate, count,
    every Nth message broken or cut short, steady or wild values, seed, keep,
    fixed fields (`--set`), the command line it runs, and **the next
    messages**, made by `sirr send`'s own generator without sending anything.
    ▷ Start sending, ■ Stop sending, Save to… a saved send. It opens from
    "+ send to a host and port…", a click on a saved send's line, or a drop.
  - **Small forms** for listen on a port (protocol or none, port, rules file,
    also save to a saved run), add a line, send to, save to, copy a protocol, a
    new rules file and add a protocol, each with the command line it runs; an
    error stays in the form.
  - **Add and copy in Protocols**: + add protocol (a file picker; a draft opens
    its conversion report), ⧉ copy protocol, + new rules file (a copy),
    Update…, Delete… (asked first).
  - **The live view**: a run started from VS Code opens its live session in a
    tab, one per port (setting `sirr.openLiveOnStart`); every running port has
    an "open live view" row; the status bar item opens it.
- **`sirr rules copy PROTOCOL NEW [--from NAME]`** writes a new rules file of a
  protocol as a copy of one it has; **`sirr protocol copy PROTOCOL NEW`** copies
  a protocol (source, settings, every rules file) under a new name and makes
  its parser again (D-32). A name that exists is refused.
- **The browser's Monitor** opens the live session after a start (viewer version 25).
- The control API has `protocol-add`, `protocol-copy`, `protocol-delete`,
  `rules-copy` and `send-preview`.
- **Decision tables beside a rules file in VS Code.** The preview button in the editor
  title of a `*.rules.ini` (or "SIRR: Open Rules Preview to the Side") shows every field's
  rules as a decision table, in VS Code's colours: one column per condition field, one row
  per alternative of a rule, and the gaps (condition values no rule covers) as "not
  checked". It follows every save and, while you type, the unsaved text. A click on a row
  goes to the rule; the field the cursor is in is marked.
- **`sirr rules check --table`** shows the gaps as rows (`gap … not checked`); with
  `--json` each row has its line and each table its `gaps`. `--stdin` checks text from
  standard input instead of the file (an editor's unsaved text).
- **Outlines of `.hexpat`, `.ksy` and rules files** in SIRR Details and in VS Code's own
  Outline and breadcrumbs. A `.hexpat` is read by the converter's own parser (structs,
  bitfields, enums, fields with their types; what is not converted in red; a pattern with
  a syntax error keeps what comes before it). Served by `sirr report` as `/api/outline`.

## 0.21.4

- **VS Code finds SIRR on Windows without a setting.** With `sirr.python` empty the
  extension used `python` from PATH, often another Python without SIRR ("No module named
  sirr"). It now uses the Python of the SIRR Windows package
  (`%LOCALAPPDATA%\Programs\SIRR\python\python.exe`) when it is installed, and the error
  names that path and offers **Open Settings**.

## 0.21.3

- **Documentation corrections.** README, the user guide, the use cases, the
  install guides and the help texts no longer describe configs, ports in
  files, old paths or old commands. The user guide has a new
  section, **Demo in ten minutes**, in the terminal, the browser and VS Code.
- **A smoke test in a real browser.** `tests/test_viewer_browser.py` opens the
  viewer in a headless Chrome, Edge or Brave at three window sizes and fails
  when a session does not open, the page scrolls or something is cut; skipped
  when no such browser is installed.

Viewer fixes. Viewer version 24.

- **Exact large integers.** A 64-bit value above 2^53 (the demo's
  `header.timestamp_ms`) was shown rounded, copied rounded, and two such values
  could look equal, so a change went unmarked. Messages are now read with such
  integers kept as sent.
- **Keys with Caps Lock.** With Caps Lock on, no letter key worked and `N`
  went the wrong way. Letters now work either way; Shift alone makes `N` go back.
- **Monitor in VS Code.** **Save…**, **Save to…** and **✕** (remove) used the
  browser's dialogs, which a VS Code tab does not allow, so they did nothing
  there. The page now asks inside itself.
- **Together.** It is drawn again when the window changes size (clicks on its
  timeline went to the wrong time); it keeps the chosen message, the hidden runs
  and its place while a running session grows; it opens at the message selected
  in the session; `t` closes it; the status bar shows its position; full run
  names on hover.
- **Running sessions.** The **Follow** button and the live timer stopped when
  you leave the session. A chart stays drawn until its new version arrives, and
  the tree's ×N counts and **Hide unchanging** follow the growing session.
- **Keys and buttons.** `M` opens the Monitor from the recordings list; the
  Monitor has no **Reload** (it reads itself), so `R` no longer leaves it. Go to
  `#1200` in a shorter session says how many messages there are; its error text
  goes when you leave the session.
- **Fits a small window.** The keyboard-shortcuts list scrolls in a short window;
  the tree's ×N counts stay in view in a narrow detail (the hover links take no
  room); the path at the top shortens its first parts with "…" and keeps the
  session's name; the status bar drops whole key hints instead of cutting one; the
  session list and What changes need no sideways scroll (Parser, First and Last
  move into the row's tooltip when there is no room).
- **Smaller fixes.** A press on the timeline released outside it no longer turns
  into a range drag later; ticks stay on round times after a daylight-saving
  change; the status bar lists hidden unmatched messages; the Dropped count says
  in its tooltip that it counts drop events and how many datagrams they lost;
  Monitor boxes have names (tooltips, screen readers), the breadcrumbs and the
  rows of the lists open with Tab and Enter, a focused message list shows its
  focus; "1 field that never changes", "As anomalies".

## 0.21.2

- **Viewer layout at the size of an editor tab.** At about 1090×760 (VS Code's
  viewer tab) the page scrolled and the status bar ended up in the middle with
  the field panel drawn over it. The page body never scrolls now: only panels
  do. Every pane that can grow shrinks instead of overflowing, the change
  summary takes its share of what the chart leaves, a stored pane size never
  exceeds the space there is, long titles are shortened, and the chart stays
  inside its column.
- **VS Code: the SIRR Details secondary side bar.** The context of the active
  tab: for a session in the viewer **Message** (the selected message's fields,
  changed ones marked, warned ones with a warning icon) and **Rule hits** (the
  rules the session broke, field · message · count; a click shows only that
  rule's messages in the viewer, another click shows all again); for a rules
  file or a `.ksy` an **Outline** (sections and keys, or `seq` ids and types;
  a click goes to the line). On a VS Code without a secondary side bar the same
  views appear as an activity bar container.
- **Rule hits in the viewer.** `GET /api/rule-hits` lists a session's rule
  warnings by field and message with their counts and messages; a rule chosen
  (from VS Code) keeps only its messages in the list, on the timeline and for
  `N`, with a chip among the kinds to clear it.

## 0.21.1

- **VS Code: Protocols is the first view** in the SIRR activity bar
  (Protocols, Monitor, Send, Recordings).

## 0.21.0

The VS Code extension (D-31 in [docs/DECISIONS.md](docs/DECISIONS.md)),
`dist/sirr-0.21.0.vsix`, built with `python tools/build_vsix.py` and
installed offline with `code --install-extension` (see
[docs/VSCODE-INSTALL.md](docs/VSCODE-INSTALL.md)).

- **SIRR in the activity bar.** Monitor (what listens with Stop and Save…,
  the saved runs with Start, Stop, lines and "+ add a line", Recent), Send
  (saved sends, "+ send to a host and port…", running sends with Stop),
  Recordings and Protocols (schema, converter report, rules files). The
  status bar item says what listens; the Output channel "SIRR" shows the
  command line of every button pressed.
- **The viewer in an editor tab.** A running port or a recorded session
  opens in the viewer inside VS Code (Together and charts included).
- **Drag and drop.** A protocol dragged onto a running port restarts it with
  the protocol added; onto a saved run adds a line; onto Monitor or Send
  starts a run or a send with it.
- **Rules in the editor.** A rules file opened from Protocols is checked at
  every save (`sirr rules check`) into the Problems view; a `.hexpat` shows
  the converter's unsupported lines there.
- **The extension starts `sirr report --serve`** with the Python of the
  `sirr.python` setting (and `sirr.dataFolder` as the data folder), ends it
  with VS Code, and refuses a SIRR whose first two version numbers differ.
- **Viewer:** a counted send disappears from "Sending now" when it ends
  (`/api/sends`).
- Plain JavaScript, no Node: the `.vsix` is built with the standard library.

## 0.20.0

The live viewer (D-30 in [docs/DECISIONS.md](docs/DECISIONS.md)).

- **Running sessions in the viewer.** A session that `sirr run` is recording
  shows up with ● and grows while you watch: Follow keeps the newest message
  selected, Pause keeps your place and counts the new ones; charts, What
  changes and Together follow the growing session. The top bar always says
  what listens ("● lab: 5005, 5006 · ad hoc: 5009").
- **Monitor and Send in the viewer** (M in the top bar): what listens now with
  Stop and Save…; the saved runs with Start, Stop, their lines and "+ add a
  line"; Recent; "+ listen on a port…"; a Send form with every option of `sirr
  send`, "Start sending", "Stop sending" and "Save to…"; the protocols. Every
  action shows the `sirr` command it stands for.
- **The viewer's server starts and stops runs.** `sirr report` answers POST
  `/api/start`, `/api/stop`, `/api/saved-add`, `/api/saved-remove`,
  `/api/send` and `/api/send-stop`, and GET `/api/running`, `/api/protocols`,
  `/api/saved`, on 127.0.0.1 only and with the run's token on every request.
  A start spawns its own `sirr run` process, so it outlives the server.
  `sirr report --serve` prints one JSON line with the address and the token
  and serves until its standard input closes, for a program that starts it.
- **Package layout** (D-29): `sirr/run/` and `sirr/send/`; no change in
  behaviour or files.

## 0.19.0

The model changes before SIRR goes to users with a UI (D-19 to D-29 in
[docs/DECISIONS.md](docs/DECISIONS.md)). A data folder of 0.18 or before
needs `sirr migrate` once (`--dry-run` shows the changes; nothing is lost).

- **A protocol is its format and its rules; the command gives the port.**
  Configs are gone: `sirr run meter --port 5005`, `sirr run meter status --port
  5005` (a shared port), `sirr run meter --port 5005,5006` (two devices),
  `sirr send meter --port 6000 --host 203.0.113.7`; `--rules NAME` selects another
  rules file of the protocol (`protocols/meter/NAME.rules.ini`). Without
  `--port` nothing starts: the command, the ports the protocol was recorded on
  and its saved runs are printed. Recordings are named `meter@5005`. The
  settings of all protocols are in `settings.ini`; a protocol changes some in
  `protocols/meter/meter.ini` (`sirr protocol edit`). `protocol add` makes no
  config and needs no port; `config copy` and `config edit` print the command
  to use instead (one release).
- **Saved runs and saved sends.** `--save NAME` adds a command's arguments as
  a line to `saved/NAME.run` or `saved/NAME.send`; `sirr run --saved NAME`
  and `sirr send --saved NAME` start every line (`--show` prints them as
  commands); `sirr saved`, `sirr saved add NAME ARGS...`, `sirr saved remove
  NAME [LINE]`. A saved file holds command lines, never keys. The `--save` of
  `sirr send` that kept every sent message as files is now `--keep`.
- **`sirr status` and `sirr stop`.** Each run registers itself in
  `.running/`; `sirr status` lists what listens; `sirr stop --port N`,
  `--saved NAME` or `--all` ends a run that another terminal started, as
  Ctrl+C does, on Windows, macOS and Linux (a stop request file, no signals).
  `session.json` records the command and the saved file and line.
- **A port without a protocol.** `sirr run --port N` records every datagram
  in `port-N-unmatched` and shows it as bytes, to see what arrives before the
  format is known. SIRR does not guess a protocol.
- **SIRR writes only into its data folder.** `sirr export` writes into
  `exports/` with a name made from the session and never replaces a file (no
  FILE argument, no standard output); `sirr open exports|recordings|protocols`
  shows a folder in the file manager. Configs given as paths and the path
  keys are gone; old recordings stay where they are and still open.

## 0.18.0

- **`sirr send` sends steady values, as a device does.** Each field keeps its
  value from the message before while the rules accept it: counters
  (`never_decreases`) count up by one, numbers with `min`/`max` move by small
  steps now and then, enums, booleans, texts and array sizes change rarely,
  and each case of the conditional rules lasts 20 messages. The terminal now
  highlights only what really changes (with the demo rules, 3 fields per
  message instead of 21). `--wild` gives the old random values.

## 0.17.0

- **Messages of another type get their own recording.** With one config on a
  port where the device sends several message types (`sirr run meter`), and an
  ID check in the protocol, the messages of other types are now recorded in
  the port's unmatched session `port-<N>-unmatched`, as on a shared port.
  meter's recording holds only meter's messages, numbered #1, #2, #3... (in 0.16.0
  they got every other number). The terminal shows the unmatched session as a
  second config (`2`): the latest such datagram as bytes, `0x44 0x4d ...`,
  those that changed since the one before in color.
- **Broken messages stay with their protocol.** A datagram that passes a
  protocol's ID check and fails later is that protocol's decoding error, also
  on a shared port (it went to the unmatched session before).
- **A second demo.** A new data folder also gets `demo_with_rule` (port
  5001): the demo format with its rules filled in, conditional rules
  included. Try `sirr run demo_with_rule` with `sirr send demo_with_rule
  --invalid 10`, and `sirr rules check demo_with_rule --table`. An existing
  data folder is not changed.

## 0.16.1

- `sirr send`: `never_decreases` on an 8-byte field (u8, s8, for example a
  timestamp in milliseconds) could send a value smaller than the one before,
  so the monitor warned about messages that should follow the rules. Large
  numbers were kept as floating point and rounded; they are exact now.

## 0.16.0

- **Other message types on the port.** When a device sends several message
  types to one port and only one is monitored (`sirr run meter`), a protocol with
  an ID check (`std::assert(field == value, ...)` in its pattern) now tells
  them apart. A datagram that fails an ID check is a message of another type:
  it is recorded and counted (`Unmatched` in the header), but it is not an
  error and is never shown on the screen, so the screen no longer flickers
  between two message types. `NO DATA` then means "no message of this
  protocol". A message that passes the ID check and fails later is still a
  decoding error and is shown. Without an ID check nothing changes, and
  `sirr run` says so at start.
- **Viewer.** An **Unmatched** button beside Warnings, Errors and Dropped,
  switched off at first; an unmatched message names the ID check it failed.
- Sessions recorded by 0.16.0 can hold unmatched messages, which older
  viewers do not show properly.

## 0.15.1

- Everything of 0.15.0, together with the fix of 0.13.1 (a faster start on a
  shared port), which 0.15.0 did not have.

## 0.15.0

- **`sirr protocol update FILE`** replaces the schema and parser of a protocol
  with a changed `.ksy` or `.hexpat` (the old schema is kept in `backups/`).
  Configurations, rules and recordings stay. It lists the fields added and
  removed and checks the rules of every configuration of the protocol against
  the new schema. `sirr protocol add` now refuses a protocol that exists
  already and names `update`, so nothing is replaced by mistake.
- **`sirr protocol delete NAME`** lists the protocol, its configurations and
  their rules files, asks `y/N`, and moves them to `SIRR-Data\.trash\`.
  Recordings are not touched.
- **Terminal.** The screen is refreshed 25 times a second by default (was 4).
  Configurations made before keep the value written in them
  (`refresh_rate_hz` in `sirr config edit NAME`).

## 0.14.0

- **Conditional rules.** A rule can apply only to some messages: a `when`
  key holds a condition, and a label after `#` in the section name lets one
  field have several rules (`[status.flag #ok]`, `when = status.state ==
  OK`). Conditions compare fields with fixed values (`==`, `!=`, `<`, `<=`,
  `>`, `>=`, `in (A, B)`, `not in (A, B)`), joined with `and`, `or`, `not` and
  brackets. Every rule whose condition holds is checked; when none applies,
  the field is not checked in that message; a rule whose condition names a
  missing field is skipped. Warnings name the condition. Rules files without
  `when` work as before.
- **`sirr rules check`** checks the conditions against the schema and, per
  field, finds rules that contradict each other (error), rules that narrow or
  repeat another, value combinations no rule covers (notes) and conditions
  that can never be true (warning); only errors fail the check. `--table
  [FIELD]` shows each field's rules as a decision table, `--json` as JSON.
- **`sirr send`** works out each message as a whole when there are
  conditional rules, so a condition may name a later field, and takes every
  case of every condition in turn. It never sends a message that should follow
  the rules but would get a warning: a case no message can have is named at
  start, and when no message can follow the rules `send` stops and says which
  rules do not fit together. Rules on array sizes and on fields with a `valid`
  key in the schema are now followed too.
- **Viewer.** A field with conditional rules gets no limit lines on its chart;
  the summary lists its rules with their conditions, and only the warnings the
  monitor recorded are red.

## 0.13.1

- **Faster start on a shared port.** `sirr run a b` with configs on the same
  port waited before `Listening`: the check before start read each schema
  (.ksy) again for every sample message, 30 times per protocol. It now reads it
  once, and schemas are read with libyaml when it is installed. The check itself
  is unchanged.

## 0.13.0

- **Terminal keys.** `s` saves: it ends the session, keeps it and starts the
  next one (what `r` did); the screen stays live and says what the saved
  session holds, and `a` shows its anomalies. `r` now resets: it asks
  `Discard this session (N messages)? y/N`, and `y` moves the session to the
  trash and starts the next one. With several configs both act on all of them.
- **Shared port: no guessing.** A datagram that two protocols both read to its
  end, with no ID check to decide, now goes to neither: it is kept in
  `port-<N>-unmatched` as `Ambiguous`, naming the protocols. Before, the first
  protocol of the command got it, so messages could be mixed. The check before
  start now uses small, medium and large samples, and two protocols without an
  ID check whose sizes can be equal give a note.
- **Viewer.** Buttons stand out from the panels, and pressed or selected ones
  are filled. The field panel's bar (field, As anomalies, Chart only) wraps
  instead of running over itself; "Hide unchanging" is readable when pressed.
  The chosen field in the tree is marked like the selected message. The top bar
  keeps all its buttons on a narrow window; the tree's legend breaks between
  labels only.

## 0.12.3

- ImHex patterns: `$` (the current offset) converts to `_io.pos` outside
  bitfields, so a message filled to a fixed size can be described:
  `padding[1000 - $];` after fields whose size depends on counts (or
  `u8 fill[1000 - $];`). Samples (`sirr send`) are filled to that size, and
  `sirr protocol add` recognizes it as `size: 1000 bytes`.

## 0.12.2

- A datagram must be read to its last byte: if the schema ends before it, the
  message is now a decoding error `BytesLeft` (`4 bytes left: the schema ends at
  byte 12 of 16`) with the fields read shown, also with a single config. Before,
  those bytes were ignored, so the datagrams of another protocol on the same port
  could look like correct messages, and a schema that missed the last part of
  its messages went unnoticed (and its messages were unmatched on a shared
  port). Sessions recorded before keep their old reading.
- `sirr run` names the configs of the data folder that use the same port but are
  not started: `Note: x also uses port 5005; its datagrams will be read as y. To
  separate them: sirr run y x`.

## 0.12.1

- Viewer: the top bar is plainer. SIRR is larger, and the bar holds only the
  path and the buttons; the session's state, message count, date and time zone,
  and parser are in the status bar at the bottom (the config is in the path).

## 0.12.0

- **Several message types on one port.** Configs that use the same port can run
  together: `sirr run meter status`. SIRR opens the port one time and selects the
  protocol of each datagram: only a protocol that reads the datagram without an
  error and to its last byte can get it; a protocol with an ID check wins over
  one without; if several are left, the first in the command gets it and the
  message has an `ambiguous` warning. Datagrams that no protocol reads are kept
  in the extra session `port-<N>-unmatched`, with the reason of each protocol;
  the viewer shows their bytes. Before it starts, SIRR checks sample messages of
  each protocol and refuses protocols that it cannot tell apart. Each protocol
  keeps its own config, rules, sessions and counters. (Before, two configs on
  one port could not run together.)
- Design decisions are recorded in docs/DECISIONS.md.

- **ID checks from ImHex patterns.** `std::assert(field == value, "text");`
  after a field in a struct now converts to `valid: value` on that field (an
  integer, a character, a string for a `char` array of the same length, or
  `Enum::Entry`). Before, any `std::assert` made the conversion incomplete.
  Other forms are still reported as unsupported. `sirr send` makes messages
  with the checked value.
- `sirr protocol add` tells how the protocol's messages are recognized: its ID
  checks and its size (`Recognized by ID: kind = 2; size: 7 bytes`, or
  `no ID check; size: variable, checked for each datagram`).

## 0.11.2

- Viewer: What changes is now a tab of the field panel, so it can be resized
  with the panel's splitter and follows the wide, medium and narrow layouts.
  After a click on a field, the What changes tab (or `w`) goes back to the list
  as it was (filter, order, grouping, range, scroll); `w` again returns to the
  chart.
- Viewer: a plain mouse drag on the timeline chooses a range for What changes;
  "Choose a range" and the Shift key are gone (choosing a range with the mouse
  did not work on Windows).

## 0.11.1

- The viewer's message list stayed empty when scrolled with the mouse past the
  first screen (since 0.6.0); the rows appeared only after a click. It is drawn
  again while it scrolls.

## 0.11.0

- The viewer's **What changes** (`w`): every field by how often it changed, most
  (or least) first, with its first and last change and when it changed; for a
  range of the timeline too (Choose a range, or Shift + drag). Click one to chart it.
- The viewer's **Together** (`t`): the session with the sessions of the other
  configs that recorded at the same time, on one timeline (click a name to hide or
  show it) and in one list; a message opens beside the messages the others received
  at that moment, each with its fields.
- The detail's tree shows how often each field changed in the session (×N), and
  **Hide unchanging** hides the fields that never change.

## 0.10.0

- `sirr rules edit` opens the rules file in the program the system opens `.ini`
  files with, and checks it every time it is saved, in the terminal, until
  Enter is pressed. With `VISUAL` or `EDITOR` set, that editor is used and the
  file is checked when it closes, as before.
- `sirr config edit NAME` opens a configuration the same way: every save is
  checked (a wrong port, an unknown key).
- `sirr run meter status weather` monitors several configs in one terminal: a
  line shows them all, `1`–`9` choose the one shown, `r` starts new sessions
  for all of them at the same moment, `q` stops them all. They start together
  or not at all (two configs on one port are refused before starting).
- Charts of large sessions come several times faster: the work follows the
  changes, not the messages. A chart asked for again comes at once, and choosing
  another field stops the one still being computed.
- The viewer's dark theme is a dark navy with a gold
  accent; the selected row is a lighter navy (never mistaken for a warning),
  chart data and the chosen field are blue, decoding errors are bold.
- The viewer's message detail lists the other configs that were recording at
  that moment, with their nearest message (**Same moment in**); a click opens it.
- `q` asks `Keep this session (N messages, T)? [Y/n]`; `n` moves it to
  `.trash/` in its config folder, which retention empties first. Ctrl+C and
  runs without a terminal keep the session without asking. A session in which
  nothing was received is removed when it ends.
- `sirr --help` is colored on a terminal, like the help of each command on
  Python 3.14 (`NO_COLOR` switches colors off; a file or pipe gets plain text).
- The source is easier to work on: the command line is one module per group of
  commands, and the viewer is kept in parts put together when it is served
  (the page is the same).
- A test that started the Kaitai compiler by its bare name failed on Windows,
  where the compiler is a `.bat`; it now calls it as the program does.

## 0.9.0

- No file needs a path any more. A configuration names its protocol
  (`protocol = alpha`); its rules are `rules/<name>.rules.ini` and its sessions
  go to `recordings/`. A new version of a protocol, even one whose `meta/id`
  renames the generated parser, leaves every configuration of it working.
  Configurations made before 0.9.0 are rewritten this way on first use.
- `sirr config copy NAME NEW [--port P]` makes another configuration of the same
  protocol, for another device or a test scenario, with its own rules (a copy
  of NAME's), port and recordings.
- `sirr rules edit` starts a missing rules file from the protocol's template.

## 0.8.1

- The viewer showed wrong lengths and statuses after reloading a session that
  was still recording.
- Rules compare 64-bit integers exactly (`min`, `max`, `never_decreases`
  beyond 2^53).
- Every session of a run keeps the parser that decoded it, even when the
  protocol is updated while `sirr run` is running.
- `session.json` counts messages whose warnings could not be written
  (`anomalies_failed`); at a session switch every counter belongs to the right
  session.
- The viewer shows a field's previous value after any number of decoding
  errors (before: within 199 messages).

## 0.8.0

- Config and rules files are named `configs/<name>.config.ini` and
  `rules/<name>.rules.ini`; a 0.7.0 data folder is renamed automatically on
  first use.
- `sirr run` needs a config name; without one it lists the configs.
- `review` and `export` with a config name let you choose one of its sessions;
  `report NAME` opens its session list.
- Config and rules files saved by Notepad with a BOM are read; the rules
  template is plain ASCII (two tests failed on Windows because of it).
- The offline bundle supports Python 3.11 to 3.14 and says how to choose one.
- A new rule, `never_decreases = true`: a warning when a timestamp or a counter
  goes back compared with the previous message.
- `sirr send NAME` sends messages generated from the protocol's `.ksy`, for every
  protocol, following the config's rules. `--invalid N` breaks one rule in every
  Nth message (a warning), `--truncate N` cuts every Nth one (a decode error);
  `--set` wins over both; `--save` picks its own folder. `sirr send demo` works.
- `sirr replay NAME` sends one of NAME's sessions again, byte for byte and with
  its recorded timing; a running `sirr run NAME` records it with today's parser
  and rules.
- The viewer has a new look (dark and light themes) and keeps every function.
  `f` opens a field list you type into; switching Warnings, Errors or Dropped
  off hides those messages from the list, the timeline and `n` / `N`; **As
  anomalies** (`d`) and **Chart only** replace "Data change" and "Hide changes";
  a changed field shows its previous value. Keys work everywhere except while
  typing in a text box.

## 0.7.0

**A new name: SIRR** (Send, Inspect, Record, Replay). The command is `sirr`, the
Python package `sirr`, the data folder `SIRR-Data`; "UDP Binary Monitor" and
`udp-monitor` are gone.

**One command for everything.** Every action is a subcommand of `sirr`:

| Before | Now |
| --- | --- |
| `udp-monitor --config a.ini` | `sirr run a` (or `run path\to\a.ini`; without a name, a choice) |
| `hexpat2ksy convert` + edit + `hexpat2ksy activate` + write a config | `sirr protocol add a.hexpat --port 5005` |
| — | `sirr protocol list` |
| write `rules.ini` from scratch | a template listing every field; `sirr rules edit a`, `rules check a` |
| `python scripts/udp_test_sender.py --hexpat a.hexpat` | `sirr send a` |
| `udp-monitor report [DIR]` | `sirr report [a \| DIR]` |
| `udp-monitor review DIR` | `sirr review a \| DIR` |
| — | `sirr export a --csv … \| --jsonl …` |
| — | `sirr --self-test` |

`--config` and the `hexpat2ksy` console command are gone; there is no
compatibility layer. Developers can still run the converter with
`python -m hexpat2ksy`.

**A data folder.** Protocols, configurations, rules and recordings live in
`%USERPROFILE%\SIRR-Data` (`~/SIRR-Data`, or `SIRR_DATA`),
created with a demo protocol on first use.

**Adding protocols.**
- A `.ksy` or a `.hexpat` (converted in the background). The Kaitai compiler
  checks the schema before anything is replaced; the old schema is backed up;
  configuration and rules are created only when missing.
- An incomplete conversion leaves a draft and names the unsupported lines; a
  draft with `TODO` markers is refused.

**Rules.** The template lists every field with its type and range or enum
values, switched off. `rules check` reports unknown fields (with the closest
name), impossible limits, unknown enum values and type mismatches, with line
numbers.

**Recording format 2.** Every datagram is stored as received (`NNNN.raw`); the
decoded fields are stored only as changes (`NNNN.changes.jsonl`) and rebuilt
when missing; each session keeps a copy of its parser. A recorded session
takes about 20 times less disk space than in format 1. Sessions of
earlier versions cannot be opened (they still count for the size limit).

**Viewer.**
- Served by `sirr report` on 127.0.0.1 with a per-run token; no folder
  dialogs; field lists and charts are computed by the program (under a second
  instead of minutes for long sessions).
- Go to a message number or a time; anomaly kinds with counts; a field filter;
  find a field in a message; copy a field's value or path; copy bytes as a hex
  stream, hex dump, C array or escaped string; `?` for shortcuts; round times on
  the timeline; the time zone shown; "≥" durations for interrupted sessions.

**Windows user package.** `sirr-<version>-windows-x64.zip` brings its own
Python, Kaitai compiler and Java; `install.cmd` installs it for the current user
without administrator rights and puts `sirr` on the PATH.

**Fixes.**
- `send` limited array sizes read from a member structure (`header.count`) only
  to the field's full range.
- `review` printed every warning of a message on one line; now five and a count.

## 0.6.0

- Several protocols side by side: activate schemas under a name, each with its
  own parser and configuration.
- Resizable panes and width-based layouts in the viewer.

## 0.5.0

- Sessions, one folder per run, with size-limited retention.
- `r` ends a session without losing messages and lists its anomalies; `review`
  does the same for recorded sessions.
- The recording viewer: timeline, message list, decoded messages, field charts,
  the field list and every change of a field.

## 0.4.0 and earlier

- Live terminal monitor with change highlighting and tree navigation.
- Kaitai decoding with partial results for malformed messages.
- Recording of every datagram, expected-value rules.
- ImHex pattern conversion and test messages from patterns.
- Offline installation bundle.
