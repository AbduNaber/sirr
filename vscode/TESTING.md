# Testing the extension by hand

Automated: `tests/test_vscode_extension.py` checks that `package.json` is valid JSON,
that every contributed command is registered, and that every `.js` file parses; with
macOS's JavaScriptCore it also runs the pure functions (the outlines, the rules preview's
`renderPreview`, `fieldAtLine`, `parseTables`). `tests/test_outline.py` checks the outlines
SIRR serves (`/api/outline`) and `tests/test_conditional_rules.py` the tables' gaps and
`rules check --stdin`.

**The rules preview without VS Code.** `vscode/src/preview.js` keeps the page in
`previewHtml(nonce, cspSource)`. To look at it in a browser: run `preview.js` in jsc (or Node)
with a stub `require` and print `previewHtml("N", "self")`; in the page, before its script,
add a `<script nonce="N">` that defines `acquireVsCodeApi` (`postMessage`, `getState`,
`setState`) and some `--vscode-*` colour variables (light and dark); after it, post
`{type: "update", model: {answer, title, command, unsaved, current}}` where `answer` is the
output of `sirr rules check demo_with_rule --table --json`. Check at about 1000×700: the
field list, a table per field, gap rows in the warning colour, a click on a row posting
`{type: "reveal", line}`.
`tests/test_viewer_browser.py` opens the viewer page in a headless Chromium (Chrome, Edge,
Brave or Chromium; skipped when none is installed). It checks that a recorded session opens at 1000×650,
1090×760 and 1400×900 (with and without `&chart=`), that the recordings list, Monitor and a
running session show, and that the page does not scroll and nothing is under the status bar.
The forms (src/forms.js: the Send panel and the dialogs) are pure functions;
`TestForms` runs them in JavaScriptCore (command lines against `sirr.report.control`, every
field of the form present, escaping). In VS Code, check by hand only what is specific
to the webview frame (the checklist below). The rest is by hand in an Extension Development Host.

## The forms harness

`vscode/test-harness/` draws each form outside VS Code, with VS Code's Light+ and Dark+
colors and a stub `acquireVsCodeApi` that answers as the extension does:

    python -m http.server -b 127.0.0.1 -d vscode 8775

then open http://127.0.0.1:8775/test-harness/ (`?form=Send%20panel&theme=dark` picks one;
`&sending=1` shows the send form while it sends, `&frame=1` the frame alone, for a screenshot).
Check each form at about 1000×700 in both themes: nothing cut or overlapping, the command
line follows every edit, "+ Fix a field" and × change the rows, the preview table scrolls
inside its box. The harness is not packaged in the `.vsix`.

## The session tab

`media/session.js` is the page of a session tab; its pure functions run in JavaScriptCore
(`test_the_session_tab_pure_functions`). To see the page with real data outside VS Code:

    python vscode/test-harness/serve_session.py <data folder>/recordings

then open http://127.0.0.1:8776/test-harness/session.html (`?path=meter@5005/<session>`,
`&theme=dark`). The script serves `vscode/` and passes `/api/*` on to a `sirr report`
server; `session.html` plays the extension's part with `fetch()`. A session being recorded
grows in the page. Check: the rows say what changed; n/N, a, ↑↓, PgUp/PgDn, Home/End, Esc;
a click on a Rule hit filters; a click on a message of a live session pauses and "↓ N new"
resumes; when the run stops, LIVE goes and the page says "ended" to the extension.

The Field view the same way: `test-harness/field.html?path=<session>&field=status.mode`
(`&field=&view=wc` for What changes). Check a number field (a band, rule limits as dashed
lines), an enum (one lane per value), a structure (one lane per field inside), the change
list (a click posts `selectN`; "Load older changes" adds the ones before), the chart (a click
posts `selectTs`), and Changes as anomalies. `tests/test_viewer_browser.py` also runs
`media/session.js` and `media/field.js` in a headless Chromium with the extension's part played
by the test (a rule's messages and a chart's changes in pages); what it cannot see is VS Code
itself: check by hand in VS Code that a click on a Rule hit, a CodeLens "N warnings" and Changes
as anomalies on a long live session show every message (at most the latest 1,000,000: then the
tab and the panel say "the latest 1,000,000 of N"), and that the Field panel's list of a
running session keeps its older rows when the chart is asked again (at most 50,000).
`&field=&watch=samples&view=watch` opens the Watch list of `samples`; a field
clicked there comes back with ← Watch (the harness answers "choose" as the extension does).
`&sel=N` selects message N (0-based) as the session tab would, and in the page's
console `harnessSelect(n)` selects another (-1: none); a click on the chart or a change selects
too. Check the line at the message, the value in the header (`fault (3) · #21`, `— · #N` when
the message lacks the field, none for a structure or a [*] path) and the marked change.
No parameter is needed for the look: check in both themes What changes (First/Last with times, the
row of the fields never changed, Group [*] On/Off), the Watch list, the chart of a number field
(value axis, rule pills), of a state field (lane names in the gutter) and of a structure, the
hover box, a transition chip, Shift+click on a second change (both rows, the range on the chart,
the line below the list) and the edge between the chart and the list. The server refuses a chart
with 409 when the same page is loaded again (its `seq` starts at 1 again for the same `client`):
restart serve_session.py, or change the field inside the page (`window.postMessage({type: "show",
path, field, view: "chart", reload: true}, "*")`).

Rules files, in VS Code: open a rules file of a protocol with a recording.
Hover a field (its type and values from `/api/schema`); type `[` or `when = ` and a field
and `== ` (completion of paths and enum values); write `[status.mod]` and save: the squiggle
is under `status.mod` and Ctrl+. offers "Change to 'status.mode'"; above each rule a
CodeLens counts its warnings in the protocol's latest session, a click opens that session
showing only them. SIRR Details has no Outline: VS Code's Outline and breadcrumbs have it.

Together: `test-harness/together.html?together=<session>` (`&live=1` while the
sessions are recorded). Check the lanes, the merged list, a column per session at the
chosen moment, a name hiding its session, and (live) the list following the latest message.

Tabs that wait. `media/look.js` is loaded before `session.js` and
`together.js` (the harness pages load it too). The tests check the rules of a look in
JavaScriptCore, a simulation of tabs hidden and shown quickly, and the session tab and
Together in a headless Chromium with the real server; the extension's part (the
`visible` messages) is played by the test. Check by hand in VS Code, with live sessions:

- [ ] A live view follows the new messages as a flow (about 12 looks a second).
- [ ] Open a second editor tab in front of the live view and wait a minute: the live view
      does not look (with the server's requests seen in a tool such as `lsof -i` or a
      proxy, or simply: the CPU of `sirr report` goes down). Bring the live view to the
      front: it shows the messages it missed at once, the count is the session's count,
      nothing is listed twice.
- [ ] Two live views side by side (two editor groups): both look.
- [ ] Switch quickly between 9 live views (Ctrl+Tab): no error, each tab ends with all
      messages of its session.
- [ ] Together (live) behind another tab: it does not look; in front again: at once. Its
      columns show the latest message of each session.
- [ ] The Field panel of a live session, panel hidden (Ctrl+J) and shown again: the chart
      is asked again at once.
- [ ] A long live session with a small disk limit (`max_total_size_mb`), so that the
      oldest data files are removed: the tab's count stays the session's count, the rows
      and the selected message match (Show bytes).
- [ ] A paused tab at a removal (a small `max_file_size_mb` and
      `max_total_size_mb`, e.g. 1 and 4, and `sirr send` at a few hundred messages a
      second, so that a data file is removed every few seconds): click a message in the
      middle of the list (the tab stops following). At the next removal the same message
      stays selected (the same fields in the message panel; its number in the title is
      smaller), the rows on the screen do not move (their numbers are smaller), the bar's
      count is the session's, and nothing is read again (no "reading" pause, the CPU of
      `sirr report` does not jump). Select a message of the oldest data file (Home, then a
      few rows down): when that file is removed, a note says in plain words that the message
      was removed and the first message left is selected.
- [ ] The same with a rule chosen (Rule hits) and with Changes as anomalies on in the Field panel: the
      rule's messages and the marks follow the removal (n/N stop at the same messages), the
      Field panel's list of changes keeps its rows (numbers moved down), and "Load older
      changes" still works.
- [ ] A following tab at a removal keeps following (the newest row is the session's count).
- [ ] Together of two live sessions at their disk limit: both lanes and the list go on,
      the columns show the latest messages.
- [ ] Minimize VS Code and restore it; put another window over it: the tabs go on.
- [ ] Close VS Code while live views are open: `sirr report --serve` ends at once (no
      process left).

Drawing in the webview. The counts of the chips, the Anomalies filter and the
timeline count on from what the page counted before (`tallyOn`, `visibleOn` in
`media/session.js`, `timelineOn` in `media/look.js`); `test_what_counts_on_equals_a_count_of_everything_again`
compares them in JavaScriptCore with a count of everything again after random appends,
resets, filters, rules and Changes as anomalies marks. An answer is drawn in the next animation
frame (several answers in one frame: one drawing); the rows that did not change stay; a list
longer than 400,000 rows is scaled (`listGeometry`: a browser cannot make an element higher
than about 16 million px). `test_the_page_time_of_a_look_does_not_grow_with_the_session`
(headless Chromium, the real server, marked `performance`, about a minute) holds the budget:
the page time of a look at 1,000,000 messages within a factor of 3 of the time at 20,000
(floor 3 ms). Check by hand in VS Code, with `sirr.logLookTimes` on:

- [ ] The SIRR output channel gets a line `look times <run>: …` about every 5 s for each live
      view that is shown (Together: `look times Together · <name>: …`); none for a hidden tab;
      switching the setting off stops them at once (`# look times off`).
- [ ] A live session of more than 1,000,000 messages: the list follows the latest message
      (the last row is the session's count), and dragging the scroll bar reaches the first
      and the last message.
- [ ] With the Field panel open and Changes as anomalies on, the session tab still follows as a flow.

## One word for one thing (D-38)

`test_one_word_for_one_thing` checks the date form (`dateText`, `sessionDate`), the tab
titles (`sessionTitle`) and the status bar text (`listeningText`) in JavaScriptCore, and
that the old words are gone from the labels. Check by hand in VS Code:

- [ ] Start `demo` on a port from VS Code: the tab is "demo@5001 · live"; stop the run: the
      title becomes "demo@5001 · Nov 24 14:29" (the session's start; with the year when it is
      not this year).
- [ ] Two protocols on one port (`sirr run demo status --port 5001`): open the live view of
      each from its row under Ports: two tabs, "demo@5001 · live" and "status@5001 · live".
- [ ] The rows under Ports and the status bar's pick list name each run `protocol@port`; the
      pick list's stop item is "Stop udp/5001" (the whole port); a run not started from a
      saved run says "not saved" (row, pick list, status bar `SIRR ● not saved: 5001`, the
      Session view's "start" row, the session tab's bar).
- [ ] Recordings shows dates as "Nov 24 14:29"; the Session view's started and
      ended rows too (the exact time in the tooltip).
- [ ] Nowhere in the UI: "ad hoc", "live tab", "viewer" for a session tab (a session's menu
      says "Open"; only "Open in the browser" names the browser viewer), "Delete" for a protocol.
- [ ] The Field panel's button is "Changes as anomalies" and the command is "SIRR: Changes
      as anomalies (d)".

## One selected field and the jump keys (D-38)

`test_the_jump_keys_pure_functions` checks in JavaScriptCore the time jumps (`timeTarget`),
the places of Backspace (`placesPush`, `placesBack`, `placesShift`), the next and the
previous change from a kept page of `/api/chart-changes` (`changeNear`) and what `g` takes
(`parseGoTo` in the page, `goToValid` in the input box). `test_the_jump_keys_and_the_selected_field_in_the_sources`
checks the key handler, that every jump keeps its place, and the commands. In headless
Chromium with the real server (tests/test_viewer_browser.py),
`test_the_vscode_session_tab_jumps_to_the_changes_of_the_selected_field` presses the keys
on an ended session (changes in pages of 5) and `test_the_vscode_session_tab_jumps_while_live`
on a live one. Check by hand
in VS Code, on an ended session and on a live one:

- [ ] Click a field in the message panel: its row is marked. Press `]`: the next message in
      which it changed is selected; `[`: the previous one. At the end: "No later change of …"
      ("No earlier change of …") in the tab. Before any field is selected: "Select a field
      first (click it in the message panel)."
- [ ] On a keyboard layout that types [ and ] with AltGr or Option (many European layouts: AltGr+9 / AltGr+8 on Windows, Option on macOS) `]` and `[` work;
      Ctrl+] does not jump.
- [ ] `→` / `←`: one second later / earlier (the times in the list); `Shift+→` / `Shift+←`:
      one minute. With the Anomalies filter on, they stay in the filter. At the end of the
      session: "No message 1 s later." In a live view that follows, `←` stops following.
- [ ] After `]`, `→`, `g`, `n`, Home, End or a click on the timeline, Backspace goes back to
      where that jump started; again: the jump before; with no place left nothing happens.
      A click on a row or ↑ ↓ is not a jump.
- [ ] `g` then `+5`, `-5`, `+10s`, `-1.5s`: from the selected message; `#12` and `09:12:14` as before
      (one row "Go to …"); `abc` gives the row "Write #1200, 09:12:14, +5, -5, +10s or -10s", and
      Enter does nothing.
- [ ] The events in Go to: `g` with an empty input lists the events in
      message order, "#N · time · text": the changes of enum and boolean fields (never of a
      number field), every message with warnings ("⚠ field: text", "+N" when it has more),
      "no datagram for 14.8 s" after a pause longer than the NO DATA time (5 s for an ended
      session), "N datagrams dropped". The list opens around the selected message, and the event
      at or before it is active. Enter on an event selects its message, and Backspace goes back.
      Text such as `mode` filters the events of the list. A session with many warnings (more
      than 200): hold the Down arrow key; near the last row more events come, and the active row
      stays in its place; the same with the Up arrow key at the top. "Show later events…" and
      "Show earlier events…" with the mouse load more. A session with none: "No events in this
      session". In a live view: at the end, "Show later events…" adds the new events.
- [ ] `d` with a selected field that SIRR Field does not chart: SIRR Field charts it and
      Changes as anomalies turns on for it; with no field selected: the "choose a field first" message.
- [ ] `f`: the pick list opens with the selected field active ("selected").
- [ ] With SIRR Field showing a chart of the tab, a click on another field in the message panel
      charts that field; with SIRR Field closed or showing What changes, it does not. While
      Changes as anomalies is on, the chart stays. Charting a field in SIRR Field (a row of What
      changes, `f`) moves the mark in the message panel.
- [ ] `SIRR: Next change (])` and `SIRR: Previous change ([)` (the words of the
      field menu) are in the Command Palette while a session tab is active.

## One table of keys (D-38)

`docs/KEYS.md` is the one table of the keys of the terminal monitor, the session tab, Together
and the browser viewer. `tests/test_keys_table.py` reads the key handlers (`media/session.js`,
`media/together.js`, the viewer's `input.js` and `together.js`, the terminal's `keys.py`) and
checks them against it: a key of a tool is in a row with the tool marked, and no key has two
meanings. `test_together_keys_pure_functions` checks in JavaScriptCore the next and the
previous anomaly of Together (`anomalyRow`) and what its `g` takes (`parseTogetherGoTo`,
`goToRow` in the page, `togetherGoToValid` in the input box). Check by hand in VS Code, on a
recorded Together and on a live one:

- [ ] `PgDn` / `PgUp`: a page of rows down / up, at most to the last / the first row; the
      columns follow the moment chosen. Live, `PgUp` stops following; `End` follows again.
- [ ] `n`: the next row with ⚠, ✗ or ≠; `N` (Shift+n): the previous one. At the end: "No
      anomaly after this message." in the status bar. A hidden session's rows are skipped.
- [ ] `g`: an input box "Go to a moment of Together · …"; `09:12:14` selects the first row at
      or after that time; `+5` / `-5` five rows on / back; `+10s` / `-1.5s` by receive time;
      `#12` and `abc` are refused. A time after the last row: "No message … in Together."
- [ ] Keys without a meaning in Together (`a`, `]`, `←`, Backspace) do nothing there.
- [ ] (`test_together_field_context_and_the_tree`, `test_together_tree_keys_buttons_and_bytes_in_the_sources`):
      the columns show their fields as a tree, as the session tab's MESSAGE panel (the first level
      open). A click on `status` folds it in every column that has it; a column without it is not
      changed. The buttons above the columns (the session tab's icons, light and dark theme):
      Expand all (e) opens every node of every column, Collapse all (c) closes them; `e` and `c` do
      the same. Live: the fold stays while the columns are drawn again, also for the next messages,
      and a column scrolled down stays where it is.
- [ ] `p` in Together: the Bytes view of SIRR Details comes forward with the selected
      row's message (its session, its number in the caption); the keys stay with Together. ↑ ↓ and a
      click on a row: the view follows. Show bytes (p) in the menu of a row, a header or a field: that
      message is selected first, then shown. Another Together or a session tab active: it follows
      that one; a text editor active: "Open a session tab…". Live and following: it follows the
      newest row. The hover label of the view names the byte's field there too.
- [ ] Terminal (`sirr run demo --port 5005` with `sirr send demo --port 5005 --invalid 10`):
      `.` / `,` jump between the highlighted fields of the live view; `n` does nothing there.
      `s`, then `a`: the anomaly view; `n` / `N` step through the anomalies, `.` moves to a
      changed field; `a` again (or `q`) goes back to the live view. The footer names `./,`
      and `a`.
- [ ] Browser viewer (`sirr report demo`): `r` does nothing; the Reload button reloads; `?`
      lists no `R`.

## The live tab (D-38)

The pure functions are checked in JavaScriptCore (`test_the_bar_of_a_live_tab_pure_functions`:
the rate, the time since the last datagram, NO DATA, the texts; `test_a_changed_field_stays_lit_for_four_draws`
against the terminal's `HighlightTracker`; `test_closing_a_live_tab_asks_only_when_it_should`:
when the question comes, its text, the text of "Stop every run"), and the bar in a headless
Chromium with the real server (`test_the_bar_of_a_vscode_live_tab` in tests/test_viewer_browser.py:
rate, source, NO DATA and back, the light going, no rate after the end). The modal questions can
only be checked by hand. Start `sirr run demo --port 5001` from VS Code and send with
`sirr send demo --port 5001 --rate 20`:

- [ ] The bar of the live tab: "● LIVE demo@5001 … 1,234 messages 20.0 msg/s last < 1 s ago
      from 127.0.0.1:PORT". The rate is the one of the terminal monitor (`sirr run` in a
      terminal shows "Rate 20.0 msg/s").
- [ ] Stop the send: after 5 s (`no_data_timeout_seconds`) "● LIVE" becomes "NO DATA 5 s" in
      the warning colour and counts on ("NO DATA 12 s"); the rate goes to 0.0 msg/s. Send again:
      "● LIVE" comes back.
- [ ] A field that changed stays marked in the message panel for about 800 ms (four draws)
      after its last change, also when it changed in a message between two draws; when the
      send stops the marks go. Click an older message (paused) or open an ended session: the
      marks are what changed from the message before, as before.
- [ ] When the run ends (■), the bar shows no rate, no time and no source.
- [ ] The message panel updated in place (D-55): following, click a branch of the tree
      (`samples`) a few times quickly: each click opens or closes it. Select a value that does
      not change (`device_name`) with the mouse: it stays selected while the values around it
      change. Scroll the panel so that a branch is its first row: it stays at the top while the
      warning lines above it come and go. (Checked in Chromium by
      `test_the_message_panel_of_a_vscode_live_tab_is_updated_in_place` and in JavaScriptCore by
      tests/test_vscode_live_panel.py.)
- [ ] The warnings one line (D-55): following a session with warnings, the line under the
      message's time says "⚠ N warnings ▸" and the first warning (cut with … in a narrow panel),
      in the warning colour, or "No warnings" pale; the tree below it does not move from message
      to message at the top of the panel. Click the line: the list of the warnings opens below it
      (⌄), and stays open for the next messages; click again: it closes. Tab to the line: Enter
      and Space do the same. A right-click on the line shows no menu. Click older messages, a
      message with no warnings among them: open or closed stays as it was. (Checked in Chromium by
      `test_the_warnings_of_a_vscode_live_tab_are_one_line`.)
- [ ] Close the live tab while the run records: a modal question in the window centre
      "demo@5001 still records (1,779 messages). Stop recording?" with **Stop recording** and
      **Keep recording**; no third Cancel button. Esc and Keep recording keep it (the port
      still listens in Monitor); Stop recording stops udp/5001 as ■ does (Output:
      `sirr stop --port 5001`). With demo and status on one port, the detail names both runs.
- [ ] No question: when the run has ended before the tab is closed; when the same run is open
      in a live Together tab (`sirr.liveTabs` = together, or Together (live) of a saved run);
      when VS Code's window closes with the live tab open; with `sirr.askOnCloseLive` off.
- [ ] Monitor → Stop every run (title): a modal "Stop every run? demo@5001, status@5001,
      demo@5014" with **Stop every run**; Cancel keeps them. With nothing listening: "nothing
      listens on this computer". A single ■ on a port stops it without a question.

## Recordings and the trash (D-38; Recent is gone, D-46)

The row texts and the question are checked in JavaScriptCore
(`test_the_rows_of_recordings_and_the_trash_question`), the menu's when clauses and the
command in the sources (`test_move_to_trash_of_a_session_in_the_sources`), the command and the
control action in tests/test_session_delete.py. By hand, with a few sessions of demo@5001 (one
of them with warnings: `sirr send demo_with_rule --port 5001 --invalid 3`):

- [ ] Recordings: a session's row is "Nov 24 14:58" with "12 min · 100,000 msg · 3 ⚠ 0 ✗";
      the tooltip is the folder (demo@5001/20261124-145800) and the size. The session recorded
      now shows "recording" and no duration; a session of last year has the year.
- [ ] Right-click an ended session → Move to trash…: a modal "Move the session “demo@5001 ·
      Nov 24 14:58” to the trash?", detail "runs: sirr session delete demo@5001/20261124-145800
      --yes", button **Move to trash**; Cancel keeps it. After the move the row is gone, the
      Output channel shows the command and the folder is in SIRR-Data/.trash/
      (TIME-demo@5001-20261124-145800/recordings/demo@5001/20261124-145800).
- [ ] With the session's tab open (and a Together tab with it), the question adds "Its open
      tab closes."; after the move both tabs are closed.
- [ ] The session recorded now has no Move to trash… in its menu (Open, Together, Replay…,
      Export…, Open in browser stay). In a terminal, `sirr session delete
      demo@5001/<that session> --yes` says "is recorded now (demo@5001, process N); stop the
      run first (sirr stop --port 5001)" and exits with 1.

## Monitor and the menus of the trees (D-38)

The places are checked in the manifest (`test_each_place_has_one_inline_button_and_its_menu`:
for each context value its one button and its menu items in order; `test_the_menus_of_the_trees_in_the_manifest`:
"Open in the browser" only on a recording, Remove and trash items end in "…", the Command
Palette, Build protocol in Explorer), the tree of Ports in JavaScriptCore (`test_one_list_of_ports`:
0, 1 and 2 saved runs, "not saved", a shared port, a line that listens on some of its ports) and
the commands in the sources (a test of the sources in `tests/test_vscode_extension.py`).
By hand, with a saved run `lab` (`demo --port 5001`, `meter --port 5005`) and later a second one
`bench`:

- [ ] Monitor has no "Running" section, no "open live view" row and no "nothing listens" row; the
      first row is always "Ports". With one saved run: "Ports  lab" and its lines directly below;
      with two: "Ports" with a group `lab` and a group `bench`. Each saved run ends with "+ add a
      line (or drop a protocol)"; a click opens "Add a line to lab".
- [ ] An idle line is a ○ port row (`udp/5001`, "demo"); ▶ (the one button) starts it; it becomes ●
      "demo · listening". A click on the ● row opens its live view; a click on a ○ row opens nothing.
- [ ] `sirr run demo status --port 5014` in a terminal (or a drop of demo and status on empty space in Monitor): a group "not saved" with one row `udp/5014` "demo, status · listening".
- [ ] Every row has at most one button, ▶ or ■ (hover a row). Right-click each and compare with the
      table in vscode/README.md: a ● line (Open the live view · Stop · Open in a terminal… · Remove
      this line…), a ○ line (Start · Remove this line…), a saved run running (Stop · Together (live) ·
      Add a line… · Remove…) and stopped (Start · Add a line… · Remove…), a run that is not saved
      (Open the live view · Save as a saved run… · Open in a terminal… · Stop).
- [ ] Open in a terminal… on a ● line asks "Run udp/5001 in a terminal?", stops the port and runs
      `sirr run demo --port 5001` in a terminal.
- [ ] Recordings: a session's menu is Open · Together · Replay… · Export… · Open in the browser ·
      Move to trash…; the session recorded now has the same menu without Move to trash…; no button
      on a session.
- [ ] Protocols: no button on a protocol and no "+ new rules file (a copy)" row (the schema and rules
      rows stay). Menu: Listen on a port with this protocol… (the port input of a drop on Monitor),
      Send with this protocol… (the host:port input of a drop on Send, then the send form), New rules
      file (a copy)…, Copy this protocol…, Update from a file…, Move to trash….
- [ ] Update from a file… with a .ksy that has an error: "… was not built: 1 problem; the installed
      protocol is unchanged", Show Problems shows it on its line. With a good file while demo listens:
      "built demo. udp/5001 still decodes with the old parser until restarted" and Restart udp/5001.
- [ ] Explorer: right-click a .ksy or .hexpat → SIRR: Build protocol builds it (the editor title button
      stays).
- [ ] Send: a line of a saved send has ▶ only; its menu is Send · Open in a send form · Remove this
      line…; a saved send file: ▶, menu Send · Remove….
- [ ] Every Remove… and Move to trash… asks first in a modal question that names the thing.
- [ ] The Command Palette has no "SIRR: Start" or "SIRR: Stop" that does nothing; "SIRR: Open the
      live view" opens the pick list of what listens.

## The menus in the tabs (D-38)

The menus are checked in the manifest (`test_the_menu_of_each_place_in_a_tab`: each place's items
in order, at most 8; `test_the_menus_in_the_tabs_in_the_manifest`: the titles with their keys, the
Command Palette), the contexts in the sources and in JavaScriptCore
(`test_the_menus_in_the_tabs_in_the_sources`, `test_the_contexts_of_the_menus_in_the_pages`,
`test_the_copy_texts_and_the_replay_range`, `test_a_new_rule_section_and_the_section_of_a_rule_hit`)
and in Chromium (`test_the_menus_of_the_vscode_session_tab`: the context JSON of a row, a field and a
rule hit, a right-click selects, no menu on the timeline and the chips). What VS Code shows can only
be checked by hand. With a recorded demo session (with rules, so that it has rule hits) and a live one:

- [ ] Right-click a row of the list: the row is selected (as a click) and the menu is Show bytes (p) ·
      Open in Together (t) · Replay from this message… · Copy row · Copy message as JSON, with no Cut,
      Copy or Paste. On the live tab, no Replay from this message….
- [ ] Replay from this message… on row #42 opens the Replay input with `#42-#LAST`; the replay runs
      as from Replay… in Recordings. Open in Together (t) opens Together at the row's time.
- [ ] Copy row pastes `#42	09:12:14.250	⚠ samples[1].value: …` (tab separated). Copy message as JSON
      pastes the decoded fields, indented; a 64-bit value is exact.
- [ ] Right-click a field in the message panel: it is marked (the tab's selected field) and the menu
      is Chart this field (f) · Changes as anomalies (d) · Next change (]) · Previous change ([) · Add a
      rule for this field… · Copy value · Copy path. Each does what its key does, for that field. The
      field has ∿ only (no ⧉).
- [ ] Add a rule for this field… on `samples[1].value`: the session's rules file (the protocol's file
      under the data folder's protocols/, not a copy) opens with `[samples[*].value]` at its end (or
      `[samples[*].value #2]` when the file has that section), the cursor on the line below, nothing
      else written. Saving checks it (Problems).
- [ ] Right-click a rule in the Rule hits view (SIRR Details): the one item Open the rule in the rules file
      opens the file at that rule's section (a conditional rule: the section with its `when`).
- [ ] SIRR Field: right-click a point of the chart: Copy #N = value pastes `#N	time	field = value`
      for the message a click there goes to. Right-click a row of What changes: Changes as anomalies (d)
      · Copy path.
- [ ] Together: right-click a row: it is selected and the menu is Open in its session tab · Show bytes (p)
      · Copy row · Copy message as JSON; Open in its session tab opens the message as ↗ does.
- [ ] Together with the session tabs closed: Copy message as JSON on a row pastes the
      fields of that message (before, nothing happened).
- [ ] Right-click the header of a column (name, #N, time, ↗): the same menu as its row.
- [ ] Right-click a field of a column: Open in its session tab · Show bytes (p) · Copy value ·
      Copy path, no Cut / Copy / Paste. Open in its session tab opens that message with the field selected
      (also when the tab was not open). Copy value pastes the value as the column shows it (`run (2)`),
      Copy path the path (`samples[2].v`). A structure or an array row has the same menu with its path.
- [ ] The same on a live Together that follows: right-click a field while the columns
      are drawn again: the menu acts on the field right-clicked.
- [ ] Right-click an alert or "no message yet at this moment" in a column: the menu of
      the page (Copy), not SIRR's.
- [ ] No menu at all on the timeline and on the chips of the session tab, Together and SIRR Field.
- [ ] A rules file with `[samples[*].value]` and `[samples[*].value #temperature]`: the CodeLens above
      each shows the warnings of the latest session (not "no warnings"); the Outline and the rules
      preview name the field `samples[*].value`; completion after `ma` in it offers `max`.
- [ ] The Command Palette has none of the menu-only items (Replay from this message…, Copy row, Copy
      message as JSON, Chart this field, Add a rule…, Copy value, Copy path, Open the rule…, Copy #N
      = value, Open in its session tab); `SIRR: Show bytes (p)`, `SIRR: Open in Together (t)`,
      `SIRR: Changes as anomalies (d)` and the change jumps are there with a session tab active.

## Session actions and the bytes (D-38)

The manifest is checked by `test_the_title_icons_of_a_session_tab` (the title buttons of an ended
and of a live tab, in order), `test_the_session_actions_in_the_manifest` (when clauses, codicons, the
Command Palette) and `test_the_bytes_view_in_sirr_details` (Bytes only in the secondary side bar);
the sources by `test_the_session_actions_and_the_bytes_in_the_sources` (⌗ gone, one function for
Replay, Export and Together, `preserveFocus: true` for the bytes document, no ↯); the pure functions
in JavaScriptCore by `test_the_session_rows_the_signs_and_the_session_of_an_action` and
`test_the_hex_dump_of_the_bytes_view`; the page in Chromium by
`test_the_vscode_session_tab_sends_its_bytes_only_while_they_are_wanted`. By hand, on VS Code 1.106
or later, with a recorded demo session (with rules) and a live one of a saved run:

- [ ] The title bar of the recorded tab has Open in Together (t), Replay…, Export…, Show bytes (p);
      the live tab also Stop and Open in a terminal…. Together, a text editor and SIRR Field have
      none of them. When the live run ends, Stop and Open in a terminal… go.
- [ ] Replay… from the title button, from `SIRR: Replay…` in the palette and from a session of
      Recordings: the same input box (`#1-#LAST`) and the same question when the port does not
      listen. Export… the same three ways: the same pick list.
- [ ] Together from the title button of the live tab of a saved run: Together (live) of that saved
      run (as its menu in Monitor); of a live tab that is not saved, and of a recorded tab:
      Together of the session. The same from Recordings on a session recorded now.
- [ ] Stop on the live tab stops its port (the tab says the run ended, no question); `SIRR: Stop`
      and `SIRR: Open in a terminal…` are in the palette only while a live tab is active.
- [ ] `p` on the recorded tab: SIRR Details opens with Bytes (and Session under it), the hex dump of
      the selected message; ↑ ↓ still move in the tab (it kept the keys) and Bytes follows, also
      when an arrow key is held. The same the first time, with SIRR Details closed or showing
      another view: several keys after p, over more than a second, all still reach the tab.
      The caption has the local time, "#7 · Nov 24 11:12:05.185 · …" (also in the bytes
      document before 1.106). A message with a decoding error has its stop byte in the error
      colour (framed; `[` in the bytes document).
- [ ] Bytes on the live tab while it follows: it shows the latest message; the Output channel
      with `sirr.logLookTimes` on shows no more requests than without Bytes.
- [ ] A text editor in front (no session tab active): Bytes says "Open a session tab…". Back to
      the tab: the bytes of its selected message again.
- [ ] The message panel has ⊞ and ⊟ only (no ⌗).
- [ ] Session shows started, ended, rules file, parser, command; a click on the rules file opens
      the protocol's rules file; a click on the command copies it. No name, state, messages,
      anomalies or start row.
- [ ] The status bar item: `#N · time · W ⚠ E ✗` (and `U ≠`, `· D dropped` when there are some);
      Recordings rows use the same signs.
- [ ] On a VS Code before 1.106: `p` opens the bytes document beside the tab and the tab keeps the
      focus (↑ ↓ still move in it); SIRR Details in the activity bar has Session only.


## The Bytes view (D-38 point 12)

In JavaScriptCore: `test_the_bytes_view_copies_as_the_browser_viewer` (the five formats give the
text of the browser viewer's `copyBytesAs` for the same bytes and offsets), `test_the_bytes_view_follows_its_width`
(bytes a line from the width, offsets, the HTML of a line) and `test_the_hex_dump_of_the_bytes_view`
(caption, decode line, the bytes document); the manifest and the sources by
`test_the_bytes_view_in_the_manifest_and_the_sources` and `test_the_menu_of_each_place_in_a_tab`; the
page in Chromium by `test_the_vscode_bytes_view_follows_its_width` (180, 260, 420 and 600 px: no line
cut, no sideways scroll, a resize flows again without a message) and
`test_the_vscode_bytes_view_copies_marks_and_draws_64_kb`. By hand, on VS Code 1.106 or later, in
Light+, Dark+ and a high contrast theme:

- [ ] Bytes looks as a code block of the Markdown preview: the caption "#7 · time · N bytes · from
      …" and the decode line in the UI font above a framed box on the code block background; offset
      and ASCII muted. A message with a decoding error: the decode line in the error colour with
      "stopped at offset 0x…", the stop byte red and framed in both columns.
- [ ] Narrow the secondary side bar to its smallest: 4 bytes a line, without ASCII when it does not
      fit; the hex is never cut and nothing scrolls sideways. Widen it: 8, then 16 a line (16 needs
      about 560 px at a 12 px editor font). The offsets count up by the bytes a line.
- [ ] The mouse over a byte marks its ASCII character, and over a character its byte.
- [ ] Select some bytes (in the hex or the ASCII column, over two lines), right-click: the menu has
      the five Copy as items (no Cut, Copy, Paste); each pastes as the browser viewer's Copy as of
      the same bytes; the status bar says "Copied N bytes as …". With nothing selected: all bytes.
      The copy icon in the view's title: Hex stream of the selection, or of all.
- [ ] A message of 64 KB (a big datagram): it draws without freezing VS Code; ↑ ↓ in the tab stay
      quick; resizing the side bar stays smooth.
- [ ] On a VS Code before 1.106: the bytes document shows the same caption and decode line (no ";").

**The fields as blocks and the card.** In JavaScriptCore
`test_the_field_blocks_and_the_card_of_the_bytes_view` (the blocks and their two tones, the runs of
a line, the accent's CSS, the card's rows, the value and type asked once a message) and
`test_the_field_under_the_mouse_in_the_bytes_view`; in Chromium
`test_the_vscode_bytes_view_names_the_field_under_the_mouse` and the 64 KB test (10,000 fields). To
look at it outside VS Code: `python -m http.server -b 127.0.0.1 -d vscode 8775`, then
http://127.0.0.1:8775/test-harness/bytes.html (`?theme=dark`, `&hover=21` puts the
mouse on byte 21, `&field=device_name` selects a field; a demo message). By hand in VS Code, with a
demo session, in Light Modern, Dark Modern and a high contrast theme:

- [ ] Each top-level field is a band (the gaps between its bytes too, small rounded ends on each
      line), in the hex and the ASCII column; neighbouring fields are told apart at a glance and the
      bytes stay readable; bytes no field holds have no band. ↑ ↓ held in the tab: the bands do not
      flicker (a message of the same layout keeps them until its own come).
- [ ] The mouse over a byte: its innermost field filled in yellow with bold dark text, the rest dim,
      the byte itself framed; the card under the dump names it with its value as the message panel
      shows it, its type and `4–7 · 4 bytes`. Between two bytes the card does not flicker; away from
      the dump it shows "Put the mouse on a byte to see its field." The dump never jumps and the
      card never covers a byte (a long message scrolls inside its box).
- [ ] A bit field byte (`status`): all its fields in the card's title, each value after its name.
- [ ] Click a field in the message panel: its bytes are filled the same way, nothing dimmed; another
      field: the fill moves. With the mouse on another field it stays, dimmer.
- [ ] A decoding error: the stop byte stays red and framed, also inside a band or a filled field.
- [ ] A protocol without a position parser (added with an older SIRR, not updated): no bands; the
      card says "fields not known for this message".
- [ ] High contrast: the filled field also has the theme's border colour.

## Languages and icons (D-38)

The manifest, the grammars, the icons and the sources are checked by the tests from
`test_the_three_languages_in_the_manifest` to `test_the_hexpat_grammar_colours_a_sample` (a
small TextMate tokenizer in Python colours a sample rules file and a sample `.hexpat`);
`test_languages_and_icons_are_packed` checks the `.vsix`. The tests cannot see colours: check
them by hand, with the Dark Modern and the Light Modern colour theme each:

- [ ] A rules file (`src/sirr/demo/demo_with_rule.rules.ini` copied into a protocol): the status
      bar says "SIRR Rules"; comments, section headers (`[*]`, `#label`), keys, numbers,
      booleans, enum names and the words of `when` have colours; an unknown key is marked.
      Toggle Line Comment (Ctrl+/ or Cmd+/) writes `;`. Hover, completion, Ctrl+., CodeLens,
      Problems on save and the preview button still work.
- [ ] Change Language Mode of that rules file to INI: the preview button, the hover and the
      Problems on save still work (the file name ends in `.rules.ini`).
- [ ] A `.hexpat` (`tests/fixtures/imhex/supported_constructs.hexpat`): "ImHex Pattern";
      keywords, types, numbers, strings, comments, `#pragma` and `[[...]]` have colours; `{`,
      `(`, `[` and `"` close by themselves; Toggle Line Comment writes `//`. The Build protocol
      button is in the editor title.
- [ ] A `.ksy`: "Kaitai Struct", the same colours as the file in YAML; Tab inserts two spaces;
      folding by indentation works; Build protocol is there. Change Language Mode to YAML:
      Build protocol is still there.
- [ ] The icons in Protocols (protocol, `.ksy` or `.hexpat`, rules file), Monitor (saved run,
      a ○ idle line, a ● listening line, a run that is not saved), Recordings (a
      session being recorded, a recorded one) and Send (a send that runs, an open form that
      sends) are SIRR's coloured icons and read well in the light and the dark theme; the
      buttons are still VS Code's icons; no row uses the broadcast icon for sending.
- [ ] The tab icons: a live session tab and a live Together tab have the recording icon, which
      becomes the session icon when the run ends; a recorded session tab, the session icon; a
      send form, the sending icon; the rules preview, the rules-file icon.
- [ ] The title buttons of Monitor (Listen on a port…), Send (Send to a port…) and
      Protocols (Add a protocol…) are `+`.
- [ ] With the file icon theme Seti (VS Code's default) and with Material Icon Theme: Explorer
      and the editor tabs show SIRR's icon for `.ksy` and `.hexpat` where the theme has none
      (Material: both); Material keeps its gear for `.rules.ini`, Seti may show its own icon.


## The value filter (D-38)

The server query is checked in tests/test_value_filter.py (the matches of every kind of value equal
a pass that decodes every message; pages forwards and backwards, also across data files; the limits;
a live session at every moment of a growing copy and with its oldest data files removed, equal to a
count from the files, reading no file again; the look). The menu, the sources and the pure functions
by `test_the_value_filter_in_the_manifest_and_the_sources`, `test_the_value_filter_pure_functions`
and `test_the_value_filter_chip_text`; the page in Chromium by
`test_the_vscode_session_tab_shows_only_the_messages_with_a_value` and
`test_the_vscode_session_tab_follows_a_rule_while_live`. By hand, with a recorded demo session (with
rules) and a live one:

- [ ] Right-click a field: the menu has 8 items, Show only messages with this value third.
      On `status.mode` of a message where it is `running`: the chip reads
      `status.mode = running ✕`, the note next to it the count ("1,234 messages"), and the list
      shows only those messages; All and Anomalies are both off. The message it came from stays
      selected.
- [ ] On an array element (`samples[1].kind`): only the messages in which that element has
      that value (messages without `samples[1]` are not listed). On a 64-bit field and on a float:
      the messages with exactly that value.
- [ ] `n` / `N` move inside the list; ↑ ↓ too. Esc or a click on ✕ shows all messages again.
      Warnings or Errors off: the list stays the same. A click on a rule hit replaces the value
      filter (the chip reads `rule: …`); the value filter replaces a rule. All or Anomalies, or a
      jump to a message outside the filter (a timeline click, `]`), clears it.
- [ ] On the live tab: the list grows with the new messages that have the value (no request of
      its own each second with `sirr.logLookTimes` on: the looks carry it).

## The Send form (D-40)

- [ ] The top line is protocol → host : port at 10 /s, Save, a grey pill "not sending", ▷ Start
      sending; with the port empty the port box is marked and Start is off, its tooltip says "Give
      the port first…"; type a port and Start comes on.
- [ ] The look, in a dark, a light and a high-contrast theme: the top line, Rules and
      amount, Testing, Values, Fixed fields and the preview are panels on a slightly lighter ground
      (a border in high contrast); the titles bold in the strongest colour; inputs are darker wells
      with a clear border (white in a light theme); Start / Stop sending has the most contrast
      (light on dark, dark on light); Save and + Fix a field are quiet. While it sends the pill is
      green: SENDING · "N sent · R/s · T". No More and no chips: every setting is always in view.
- [ ] Send to a port nothing listens on (127.0.0.1): an amber line "Nothing on this computer
      listens on udp/N." with Listen on udp/N; click it: the port listens with the form's protocol,
      its live view opens, the line becomes "udp/N listens on this computer (…)".
- [ ] Set stop after 5000, every Nth breaks 10, cut short 7, Wild, seed 42, keep, another rules
      file: the runs: line has the flags and the preview follows; empty or 0 again: the flag goes.
- [ ] No label shows a CLI flag (--rate, --count, --set…); only the runs: line does.
- [ ] Fixed fields (+ Fix a field, ×) and the preview work as before; Start, Stop sending as
      before. Save puts a form that is not saved under its target, no name asked; on
      a form of a saved line it shows only when a setting changed and writes it back to the line.

## The Send tree of targets (D-43 point 3; before it, D-40)

The pure rows are checked in tests/test_send_tree.py (`TestSendTree`), the commands with a fake
control API in jsc (`TestTheTargetCommands`), the menus in the manifest. By hand, with the demo protocols
(`demo` and `demo_with_rule`, which SIRR puts in a new data folder) and a `sirr run demo demo_with_rule --port 5099` in a terminal:

1. Click "Send to a port…" and give `127.0.0.1:5099`. Expected: a row `→ 127.0.0.1:5099` with
   "drop protocols here" and no button. Give the same again: "is in the Send tree already".
2. Drag demo and demo_with_rule together from Protocols onto the target. Expected: two rows under
   it, `demo  10/s` and `demo_with_rule  10/s`, each with ○ and an inline ▶; the target has ▶.
   `saved/127-0-0-1-5099.send` has two lines. Drag demo again: "demo is under → 127.0.0.1:5099
   already", no third row.
3. Click ▶ on demo. Expected: only demo sends (● "10.0/s"); the target shows ■ and "1 of 2 sending ·
   10.0/s". Right-click the target: Stop sending · Send · Remove this target…; Send starts
   demo_with_rule only (no second demo; `sirr status`, or Output, shows two sends).
4. Click ■ on the target. Expected: both stop; the target shows ▶ again. Click ▶ on the target:
   both start at the same time.
5. Click demo. Expected: its Send tab opens, "saved send 127-0-0-1-5099, line 1", no Save button.
   Set the rate to 20: Save shows; click it. Expected: the row says `demo  20/s` (it is now the
   last row of the target) and Save goes.
6. Right-click demo, Remove from this target…. Expected: it asks; while demo sends, it says that it
   stops first. Remove: the row goes. Remove the last protocol: the target stays with "drop
   protocols here".
7. Right-click the target, Remove this target…. Expected: it asks "Remove the target →
   127.0.0.1:5099 with its 2 protocols?"; Remove stops its sends and removes the saved send file.
8. Drop a protocol on the empty space of Send (or use Send with this protocol… on Protocols).
   Expected: it asks host:port, then the protocol is under that target (found or made).
9. A saved send of an older version with lines to several ports (`sirr saved add bench send demo
   --port 5099`, then `sirr saved add bench send demo --port 5100`). Expected: a row "bench · 2
   lines" with `demo → 127.0.0.1:5099` and `demo → 127.0.0.1:5100` under it; ▶ and ■ work the same.
10. `sirr send demo --port 7000` in a terminal. Expected: "not saved" shows its command with ■.

## The sending status (D-40)

1. Open a send form for demo_with_rule → 5099 at 10 /s and set Stop after 5000. Click
   ▷ Start sending. Expected: the pill shows "SENDING · waiting for the first datagram" for
   a moment, then "SENDING · 12 sent · 10.0/s · 1 s · 4,988 left", counting each second (the time
   goes "41 s", then "1 min 00 s"); its tooltip is the command and the process.
2. Expected: a line above the preview, "last sent: #N · the messages are random: the preview shows
   examples". With a seed (Values, Seed 42) and Start again: "· seed 42: the preview shows the first
   messages of this send".
3. Expected: the form's row in the Send tree shows "10.0/s · 4,9xx left" and follows each second.
4. Click ■ Stop sending. Expected: the top line goes back to ▷ Start sending at once; within about
   1 s a note under the top line says "Sent N of 5,000 in T"; the last-sent line goes.
5. Start with Stop after 30. Expected: about 3 s later the form shows Start again and "Sent 30 in
   2 s" (or 3 s); the row goes back to ○.
6. In a terminal: `sirr send --saved bench` (a file of 2 or more lines, each with a count).
   Expected: the file's row shows "line 1 of 2 · 10.0/s", then "line 2 of 2 · …"; the line done
   shows "N sent", the line after "waiting".
7. With nothing sending, wait 5 s. Expected: the Send tree is not drawn again (a selected row
   stays selected): nothing looks at the sends when nothing sends.
8. Start a send whose host does not resolve (host "no.such.host"). Expected: the form shows the
   problem in red ("The send ended: …").

### A send form and its row agree (one matching, helpers.js sendMatches)

Saved target → 127.0.0.1:5005 with the line demo_with_rule 10/s; click the line: its form opens.
1. ▷ of the line's row. Expected: the row says "sending · 10.0/s" and, at the same moment, the
   form's top line shows the status and ■ Stop sending.
2. ■ of the row. Expected: row and form go back at once (○, ▷ Start sending); about 1 s later the
   form's note says how it ended.
3. ▷ of the target. Expected: the same as 1 for the form of each line.
4. In a terminal: `sirr send demo_with_rule --port 5005`. Expected: within about 1 s row and form
   show it (the form looks while it is open); ■ Stop sending in the form ends the terminal's send.
5. Close the form, start the line with ▷, click the line again. Expected: the form opens sending.
6. "+ send" a form that is not saved with the same words, Start sending. Expected: it shows under
   "not saved"; the saved line and its form stay ○. ▷ of the saved line does not light that form.
7. `sirr send demo_with_rule --port 5006` in a terminal. Expected: the line and its form stay ○.

## New session and Reset in a live tab (D-41 point 4)

The manifest (the tab's "…" menu, the palette, no keybinding), the reset question and the texts
in JavaScriptCore, and how the tabs follow the next sessions (`test_the_live_tabs_follow_the_next_sessions`)
are in tests/test_vscode_extension.py; the command, the request files and the control actions in
tests/test_session_requests.py. By hand, with demo on 5001 started from Monitor and
`sirr send demo --port 5001` in a terminal:

1. In the live tab "demo@5001 · live", open the "…" menu of the tab title. Expected: **New session: keep
   this one, start the next (s)** and **Reset: move this session to the trash, start the
   next (r)…**. On a tab of an ended session they are not there.
2. Click New session. Expected: Output shows `sirr session save --port 5001` and the server's line
   about the ended session (N messages) and the next one; the tab stays in its place as "demo@5001 · live" and
   counts from 0; the status bar says "Kept demo@5001 (N messages). The next session started".
   Recordings shows the kept session with its messages and the new one as "recording".
3. Click Reset…. Expected: a modal "Discard this session of demo@5001 (N messages)?", detail
   "… It goes to the trash … runs: sirr session reset --port 5001 --yes", **Move to trash**. Esc
   keeps it (nothing changes). Move to trash: the session is in SIRR-Data/.trash/, not in
   Recordings; the tab shows the next session. On Windows, check that this works also while the
   tab shows many messages a second.
4. With demo and status on one port (drop status on the running port, restart): New session in one of
   the two tabs. Expected: both tabs move to their next sessions; Recordings has a new session
   for demo@5001, status@5001 and port-5001-unmatched.
5. Command Palette, with the live tab active: "SIRR: New session: …" and "SIRR: Reset: …" work the same.
   With a recorded session tab active they are not in the palette.
6. In a terminal, while the tab is open: `sirr session save --port 5001`. Expected: the command
   prints the saved session and the next one; the tab shows that the session ended (it does not
   move: only an action from VS Code moves it).

## Start

1. Install SIRR in a Python (`pip install -e .` in the repository) and prepare a data
   folder with a protocol (`sirr protocol add schemas/demo/demo_protocol.ksy`; a new data folder
   also has the demo protocols `demo` and `demo_with_rule`).
2. `code --extensionDevelopmentPath=<repository>/vscode`
3. If that Python is not `python3`/`python`, set `sirr.python` in the host's settings;
   set `sirr.dataFolder` when the data folder is not the default.

## Checklist

- [ ] The SIRR icon appears in the activity bar; four views open: Protocols, Monitor, Send, Recordings.
- [ ] Status bar shows `SIRR · nothing listens` (or what listens) within 2 s of start.
- [ ] With a wrong `sirr.python`: an error message names the command; nothing else happens.
- [ ] With a SIRR of another minor version: the error names both versions, the server is not started.
- [ ] Protocols lists each protocol with source and parser state; rules files below it.
- [ ] The + of Monitor's title: a form (protocol or none, port, rules file,
      also save to) opens in a tab; its command line follows the fields; Start starts the run,
      closes the form and opens the live view in a tab; Ports shows `protocol@N` under "not
      saved"; the Output channel shows `sirr run NAME --port N`; the status bar shows `SIRR ● not saved: N`.
- [ ] With `sirr.openLiveOnStart` off, a start opens no tab. A saved run with two ports opens two tabs.
- [ ] A click on a port that listens (under Ports) opens the live view. The status bar item
      opens it (one run) or a pick list (several).
- [ ] Start on the same port again: the form shows the server's text (`listens already`) and stays open.
- [ ] ■ on a run under "not saved" ends the run; Recordings shows its session.
- [ ] Save as a saved run… (menu of a run under "not saved") asks in VS Code's box at the top: title "Save udp/N as a saved run", the saved runs with "N ports", a new name typed shows "NAME · new saved run", a bad name says what a name is; each item's detail is "Enter runs: sirr saved add NAME run …". Enter adds the line; Esc cancels; the live view stays in front.
- [ ] Ports: with one saved run its lines are directly under Ports; with several, a group per saved run.
- [ ] ▶ on a saved run starts its lines; ■ stops them; ▶ on a line starts that line.
- [ ] Remove this line… (menu of a line) asks "Remove the line “…” from the saved run “lab”?"; Remove… of a saved
      run asks "Remove the saved run “lab” with all its lines?" (a saved send: "the saved send “bench”").
- [ ] Add a line… (menu of a saved run) opens "Add a line to NAME"; Save and start adds the line and starts it.
- [ ] Stop every run (title) ends everything.
- [ ] Send (title) or "Send to a port…": one input box (host:port), then a target with "drop
      protocols here".
- [ ] The send form: every field is present; the command line and the preview follow each edit
      (with --invalid 3 every 3rd row says what it breaks, with --truncate 5 the 5th is cut short; --seed
      gives the same rows every time); + Fix a field lists the protocol's fields.
- [ ] ▷ Start sending: "● N sent · R/s · T" (with a count "· N left"), its ● row shows the rate; ■ Stop sending
      ends it; a counted send shows Start again and "Sent N in T" when it ends. Save puts it under its target; the form then says "saved send NAME, line N".
- [ ] A click on a protocol of a target opens the send form filled in with that line; ▶ on a target sends its protocols.
- [ ] Protocols: Add protocol (title or last row) picks a .hexpat/.ksy, then a form (file, name, Browse…);
      Add adds it. An unsupported .hexpat ends as a draft: its report opens and a warning says so.
- [ ] Copy this protocol… (menu of a protocol): "Copy protocol" form; Create makes the copy (Output: `sirr protocol copy A B`).
- [ ] New rules file (a copy)… (menu of a protocol): form with the name and "Copy of"; Create opens the new file.
- [ ] Update from a file… (menu) picks a file and updates as Build protocol does; Move to trash… asks in a modal message ("Move the protocol “meter”
      to the trash?"), then the protocol is gone (its folder is in the data folder's `.trash`).
- [ ] Recordings: folders `protocol@port` with sessions; each session row is its date ("Nov 24 14:29", the
      folder name in the tooltip); a click opens the session in a session tab inside VS Code ("meter@5005 · Nov 24 14:29");
      Open in the browser (context menu) opens it in the browser viewer.
- [ ] A click on a ● line or a run under "not saved" opens the live session in a session tab; Follow is on and new messages arrive.
- [ ] With the server ended (kill `sirr report --serve`), a click shows an error with the address and "Open in the browser".
- [ ] Drag a protocol from Protocols onto a port under "not saved": the port is stopped and started with both protocols
      (Output shows `sirr stop --port N` then `sirr run A B --port N`).
- [ ] Drag a protocol onto a saved run, one of its lines or its "Add a line…": the port input "Add a line to NAME: PROTOCOL"; onto
      empty space in Monitor: the port input "Listen with PROTOCOL".
- [ ] Drag a protocol onto empty space in Send: one input box asks host:port, then the protocol is a row under
      that target (found or made); onto a target: the protocol is added to it. Nothing is sent before ▶.
- [ ] Protocols → a rules file opens in the editor; break a value (`max = abc`), save: Problems shows the line; fix, save: cleared.
- [ ] Protocols → the `.ksy`/`.hexpat` opens (hint once); a `.hexpat` with unsupported constructs shows them in Problems;
      the report opens as a Markdown preview.
- [ ] A counted send from a terminal (`sirr send demo --port 7000 --count 50`) shows under "not saved" in Send
      and disappears when it ends (within 2 s).
- [ ] Open the exports folder (Recordings title) opens it in the file manager.
- [ ] Refresh redraws; Show the commands run opens the Output channel.
- [ ] Closing the host ends `sirr report --serve` (no leftover process).
- [ ] Session tab at 1090×760 (and the window at 1000×650, 1400×900): with the Field tab open the page never scrolls,
      the status bar stays at the bottom, "Collapse all" and the chart's right edge are visible; also Monitor and Together.
- [ ] Secondary side bar "SIRR Details": Bytes, Rule hits, Session in that order. Rule hits lists the
      rules broken in the active session tab with counts (most first; live: the counts grow); a click
      filters the session tab to that rule (chip "rule …" appears, the row gets the eye icon and "only
      these in the tab"), another click, Esc or ✕ in the tab clears. A Together tab or no tab active:
      "No session tab is active". On a VS Code before 1.106: the view is in the activity bar "SIRR Details".
- [ ] The session tab: one line of the rule hits on the right above Message, in the link colour,
      "⚠ FIELD · +N more ›" and the total of warnings (one rule: no "+N more"; none: "No rule was
      broken.", not a link). A click, or Tab to it and Enter, shows the Rule hits view; the tab keeps
      the keys. Message has the rest of the height.
- [ ] Two session tabs: the side bar follows the active one.
- [ ] A rules file in the editor: Outline shows its fields, the rules (`#label`) under each, and gaps with a warning icon;
      a click goes to the line. A `.ksy`: meta, seq, instances, types, enums. A `.hexpat`: structs, bitfields, enums
      with their fields and types; an unsupported construct is red; break the file (delete a `}`): the outline keeps
      what comes before and shows "cannot read further" at the top.
- [ ] VS Code's own Outline view and the breadcrumbs show the same symbols for the three kinds of file.
- [ ] A rules file of `demo_with_rule`: the preview button in the editor title opens "Preview demo_with_rule.rules.ini"
      beside it, with a table per field in VS Code's colours (try a light and a dark theme). Delete the `#resting` rule
      without saving: within a second the `status.active` table shows gap rows "not checked" and "unsaved text";
      undo and save: they go. Move the cursor into another section: its table is marked. Click a row: the editor goes
      to that rule's line. A file outside the data folder: a warning instead of a preview.
- [ ] On VS Code older than 1.106 (if available): the same three views in an activity bar container "SIRR Details".

## Several protocols on one port in Monitor (D-43 points 1, 2, 4 and 5)

The tree in JavaScriptCore: `test_one_list_of_ports` (a port row for each port, its protocols and
`≠ other`, a line with a protocol that does not listen and one that the line does not name),
`test_the_ports_opened_here` (the rows of "Open a port…", kept as `[{port, protocols}]`),
`test_the_restart_question_and_the_live_views_of_a_port`; the menus in `PLACES`; the listen form in
`TestForms.test_listen_form_with_several_protocols` (the command line is the one of
`sirr.report.control`); a drop of several protocols in
`test_a_drop_of_several_protocols_reaches_the_drop_handler_with_all_of_them`; `/api/start` with two
protocols in tests/test_control.py. By hand, with the protocols `meter` and `status` (ID checks) and
`demo` and `demo_with_rule` (the same format, no ID check):

- [ ] The listen form (the + of Monitor's title): the Protocols field shows "(none: show the datagrams as bytes)" and "+ add
      a protocol…". Add meter, then status: two chips with ✕, "runs: sirr run meter status --port N".
      ✕ on meter removes it. Start: one live tab "Together · udp/N · live" with both sessions.
- [ ] The same with demo and demo_with_rule: Start does not start; under the command line the form
      says "startup error: demo and demo_with_rule share port N, and SIRR cannot tell them apart: …".
- [ ] In Protocols, select meter and status (Ctrl or Shift) and drag them onto empty space in Monitor:
      the listen form opens with both. Drag one protocol: the port input only.
- [ ] Monitor shows `udp/N` "meter, status · listening" with the rows meter, status and `≠ other` under it.
      A click on `udp/N` opens (or shows again) the one Together tab of the port; a click on meter opens
      "meter@N · live"; a click on `≠ other` opens "port-N-unmatched · live". No protocol row has a
      button (hover them); a port row has ■.
- [ ] Right-click status → Remove from this port…: a modal "Restart udp/N without status?" that says
      the sessions split and the gap is not recorded; Restart: `sirr stop --port N`, then
      `sirr run meter --port N`; the tree shows meter and `≠ other`.
- [ ] Drag status (or status and weather) onto `udp/N` while it listens: "Restart udp/N with meter and
      status?"; Restart: the port listens with all of them.
- [ ] "Open a port…": the input box asks only the port; a port that listens is refused. The row
      "udp/M · no protocol yet" (○, no chevron, + and ▶) is in "not saved". + (Add a protocol…):
      a Quick Pick of the protocols, pick meter and status, Enter: they are its rows (no restart,
      nothing listens); + again offers only the others. Dragging works the same. Right-click meter →
      Remove from this port… asks and removes it. Reload the window: the row is still there. ▶:
      `sirr run status --port M`; the row becomes ● "status · listening" (no + on it).
- [ ] ■ on that port (or Stop every run, or `sirr stop --port M` in a terminal, or a run started by
      "Listen on a port with this protocol…"): the row stays in "not saved" as ○ "status" with + and
      ▶; ▶ listens again. Remove… takes the row away; Save as a saved run… on it while it listens
      moves it into the saved run. In Protocols, status says "ports M" only while a row holds it.
- [ ] "Open a port…", then ▶ with no protocol: `sirr run --port M`; `udp/M` "no protocol ·
      listening" with `≠ other` only (as before: its whole session is the unmatched one).
- [ ] One protocol on one port (`sirr send demo --port N` only): no `≠ other` under the port and no
      `port-N-unmatched` recording in Recordings. Send datagrams of another protocol to N: within
      about 10 s `≠ other` appears with "12 datagrams" (warning icon) and its recording shows in
      Recordings. Ended unmatched sessions with messages stay in Recordings. Right-click an opened row → Remove… asks, then the row goes.
- [ ] A saved run with the line `meter --port 5005,5006`: two port rows, `udp/5005` and `udp/5006`;
      ■ on one stops only that port; ▶ on the other starts only that port.

## Several rows and Delete

In JavaScriptCore (tests/test_vscode_multi_remove.py): the kinds of rows against the menus
(`test_the_kinds_agree_with_the_menus`), the plan and the one question (`removalPlan`,
`removalQuestion`), and the commands with a fake control API (Delete in Recordings with a refused
session, one row, a menu item of Send, two protocols of a port that listens). By hand, on Windows
(Ctrl+click, Delete) and on macOS (⌘+click, ⌘⌫), with the protocols `meter`, `status` and `weather`:

- [ ] Protocols: a plain click on meter opens or closes it as before. Ctrl+click (⌘+click) meter and
      status, then drag them onto Monitor: the listen form opens with both (the drag still works).
- [ ] Protocols: select meter and status, press Delete (⌘⌫): one modal "Move 2 protocols to the
      trash?" with both names and the button Move to trash. Cancel (Esc): nothing goes. Again, Move
      to trash: both go; the status bar says "SIRR: 2 moved to the trash."
- [ ] Protocols: select one protocol and press Delete: the question of Move to trash… of its menu,
      word for word. Select a rules file only and press Delete: no question; the status bar says
      "SIRR: nothing to remove: … (no remove action)."
- [ ] Recordings: Shift+click three sessions and the run folder, then Delete: "Move 3 sessions to the
      trash?"; the detail names them and says "Skipped: meter@N (no remove action)." With a session
      recorded now in the selection: it is named "(records now)" and stays. An open tab of a moved
      session closes.
- [ ] Recordings: 12 sessions selected: the detail shows 10 names and "+2 more".
- [ ] Monitor: select two lines of a saved run and its opened port row, right-click a line → Remove
      this line…: "Remove 2 lines?", and the opened port is named "(another kind of row)". Remove:
      both lines go (the later line first; the right lines go).
- [ ] Monitor: a port listening with meter, status and weather; select meter and status, press Delete:
      "Remove 2 protocols from their ports?" says "udp/N restarts without meter and status"; Remove:
      one restart, `sirr stop --port N`, then `sirr run weather --port N`.
- [ ] Send: a target with two protocols, one sending; select both protocols, Delete: "Remove 2
      protocols from their targets?" says "What sends stops first."; Remove: the send stops, both
      lines go, the target stays as "drop protocols here".
- [ ] Type in a tree's find box (Ctrl+Alt+F / ⌥⌘F) or in an input box: Delete (⌘⌫) deletes text there
      and removes no row.
- [ ] ▶ and ■ of a selected row still act on that row only.

## Ports, replays and changed rules, by hand

1. Monitor: start `sirr run demo --port 5005` in a terminal while the saved run `lab` has the line
   `demo --port 5005`. Expected: Monitor shows udp/5005 under lab, the status bar says `lab: 5005`,
   and ■ of lab stops it. Stop of a saved run with nothing listening: an information message
   "no port of the saved run … listens now: nothing was stopped."
2. Replay (a recording's menu): after the range and the "nothing listens" question, Send shows a
   row "replay demo@5005 · Mar 3 10:15 · #1–#40 → udp/5005" under "not saved", ● sending, with ■.
   ■ stops it ("the replay of … was stopped."); when it ends by itself the row goes and
   "replayed … #1–#40." shows.
3. A live session tab, then edit and save its rules file (change a limit). Expected within about a
   second: a chip "rules changed · restart the port" among the chips (before Warnings), in the
   warning colour, the same height as the others; its tooltip: "The rules file changed. This
   session keeps the rules it started with. Stop and start the port to use the new rules." (with the
   file removed: that problem first). No long text in the header line. An ended session's tab: no
   chip. In the
   rules file, a new section's CodeLens: "not checked in …: the rule is newer than this session".
4. The bar of a session not started from a saved run has no "not saved".
5. `?` in a session tab and in Together: the keys guide is a narrow list on the right (about 300px,
   full height, its own scroll, a border on its left); the live list keeps running on the left and
   ↑ ↓ n g … keep working while it is open; `?` or Esc closes it. Below 600px wide it covers the
   page. **SIRR: Show the keys** from the palette: the guide in the active
   tab; with no session tab or Together active, the same keys in a Quick Pick.
6. Add a protocol: the form's note says what happens; at the end "NAME is ready." with **Listen on a
   port…**; the message goes away by itself (with the window focused).
7. One live tab for each port (`test_a_port_that_starts_again_shows_its_new_session_in_its_live_tab`
   checks the choice). Start `demo_with_rule` on udp/5005 from Monitor (▷), send a few messages, select
   a field, ■, then ▷ again three times. Expected: one tab `demo_with_rule@5005 · live` all the time;
   after each ■ it says the run ended (title with a date, session icon), after each ▷ it is LIVE
   again on the new session (empty list that grows, no selected field, no rule hits of before);
   Bytes, Session and Rule hits in SIRR Details, SIRR Field and the status bar item show the new
   session. Put another editor tab in front of the ended tab before ▷: the tab comes forward.
   With `sirr.openLiveOnStart` off: ▷ opens nothing and changes no tab; a click on the port row
   then shows the new session in the ended tab. Start the port from a terminal (`sirr run
   demo_with_rule --port 5005`): no tab changes.
   - A port that gets no message (`demo_with_rule` on udp/5010): ■ (the page says the session ended
     without a message and SIRR keeps none), then ▷ of the same row: the same tab is LIVE again.
   - Open the ended session from Recordings (or an older one) while it is not the live tab, then
     ▷: a new live tab opens; the Recordings tab is unchanged. The same when the live tab shows an
     older session than the port's last one (a start from a terminal came between).
   - A port with no protocol (`port-5007-unmatched`) and a port with two protocols ("Together ·
     udp/5005 · live"; also `sirr.liveTabs` = together for a saved run with two ports): ■ then ▷
     shows the new sessions in the same tab.
   - Closing the live tab while it records still asks "Stop recording?" (`sirr.askOnCloseLive`).
