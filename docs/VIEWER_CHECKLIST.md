# Viewer checklist

pytest checks `viewer.html`'s structure (version line, nothing loaded from the
internet, it only asks the program that served it), runs its page-independent code
(field diff, hex dump, field paths, structure lanes, byte copies, which keys count
as typing, previous values) with macOS's JavaScriptCore or
Node where one exists (tests/test_viewer.py), and checks every answer of
`sirr report` against the recordings (tests/test_report.py). The screens and
the browsers are not covered: check these by hand in Chrome and in Edge, on Windows,
after changing the viewer.

Preparation: switch on a few rules with `sirr rules edit demo` (a `min` / `max`
for a numeric field, `expected` for an enum), then record two sessions with
`sirr run demo --port 5000` and the test sender
(`sirr send demo --port 5000 --invalid 10 --truncate 25`), ending the first with `s`; kill the program while recording a
third (Task Manager, or `kill -9`), and start a fourth that is still running.

1. `sirr report demo` opens the viewer at the latest session without any folder
   dialog and prints an address on 127.0.0.1 with a token; the same address without
   the token is refused; Ctrl+C stops it. Windows asks no firewall question.
2. The breadcrumb's first item (the recording directory) lists the runs (`demo@5000`); a run lists its
   sessions with start, duration, counts, size, state (ended properly / not shut down
   properly / still recording) and parser. The breadcrumb leads back up.
3. In a session: the timeline shows warnings (amber), errors (red) and drops (purple);
   clicking it selects the nearest message and scrolls the list there.
4. `↑` `↓` `PgUp` `PgDn` `Home` `End` move the selection; `n` / `N` jump between
   anomalies (a short note when there is none); **Anomalies** (`a`) keeps the selection
   when it is an anomaly. The status bar shows the selected message and the list's size.
5. The detail of a warning shows the warning box and the warned field; changed fields
   are highlighted with their previous value ("was …"); only branches with a change or a warning start open (the first
   message: all, arrays longer than 16 elements closed); Expand all / Collapse all work.
   The payload starts closed.
6. The detail of a decoding error shows the fields read before it stopped and marks the
   byte where it stopped in the hex dump (or says it stopped after the last byte).
7. The killed session opens with all messages, including those after its index.
8. With the program running, Reload shows the new messages of the running session.
9. A session recorded by an older version (format 1) shows a message instead of the
   session.
10. In anomaly mode (`a`), `o` opens the viewer for the ended session.
11. The dark and the light theme (system setting, and ◐ in the top bar, kept after Reload)
    are both readable, the timeline and the charts included.
12. The browser's developer tools show no errors and no network requests other than
    to the address `sirr report` printed.
13. Charts (with the rules of the preparation): choosing a numeric field (`f`) draws a band with the rule lines;
    an enum gives one lane per value, red where a value was warned about. Hover
    shows a slice's values, a click selects the message at that time, and the
    selected message is marked on the chart.
14. Charting a large session (several data files) shows the loading indicator while the
    program reads and keeps the page responsive; a 30-minute session takes about a second.
15. A field present in only part of the session (a conditional field, or an array
    element that comes and goes) is charted only where it exists.
16. `f` (or **Field**) opens the field list: fields and structures (bold, with their size);
    typing narrows it to paths containing every word, the arrow keys move, Enter chooses,
    Esc or a click outside closes it. A path with an array shows an element list
    (`[*]`, `[0]`, …).
17. A structure shows one lane per changed field, a summary table (click a field to
    choose it) and the change list (click a change to select that message); a field
    shows its change strip, most frequent changes and first / last value; a counter
    (`header.sequence`) warns that it changes in almost every message.
18. **As anomalies** (`d`): the chosen field's changes are marked on the timeline (teal) and
    in the list, **Anomalies** keeps them and `n` / `N` stop at them; the Changes button
    beside the kinds, choosing another field or ✕ switches it off and updates the list.
19. Layout: at 1920×1080 and on a 2K or 4K screen the three panes stand side by side;
    narrowing the window moves the change panel below the detail (below 1400 px) and
    then the message list above both (below 1000 px). Dragging each divider resizes its
    pane without selecting text, double-click restores it, and the sizes and **Chart
    only** (the chart then fills the panel) are kept after Reload and in a new tab.
20. Buttons stand out from the panels; pressed or selected ones (All, What changes /
    Field, Hide unchanging, As anomalies) are filled. The field bar wraps to a second
    line in a narrow panel, never over the chart. The chosen field in the tree is marked
    like the selected message. At 800 px the top bar keeps all its buttons.
21. The top bar shows only SIRR (large), the path and the buttons. The status bar shows
    the session's state, the count, the date and the time zone and the parser on one line,
    also at 1280 px (the key hints give way first); the list shows times of day; the
    timeline labels round times between its ends.
22. Go to `#1200`, `1200` and a time of the session select that message, centered in the
    list; an invalid entry says what to type. On opening, the selected anomaly is centered.
23. Switching Warnings, Errors or Dropped off hides those messages from the list, from
    **Anomalies**, from `n` / `N` and from the timeline, and the status bar names them; an
    opened message still shows its warnings or error. Go to a hidden message switches its
    kind back on with a note. The counts match the session.
24. "find a field" (`/`) marks matches and opens their branches; Enter goes
    from one to the next and marks the current one. "copy value" and "copy path" appear on hover and copy.
25. In the payload, each copy button copies all bytes, and only the selected ones after
    selecting part of the hex dump (C array and dumps keep the selection's offsets); `p`
    opens and closes it.
26. `?` shows the shortcuts, Esc closes them; `g` and `/` focus their boxes, `e` / `c`
    expand and collapse. After clicking a button, a kind or an element list, the keys
    still work; while typing in a text box they do not, and Esc leaves the box.
27. **What changes** (`w`) opens as a tab of the field panel (same splitter, same
    place in wide, medium and narrow windows) and lists the fields by how often
    they changed, most first (Least first reverses it); fields that never change
    are hidden unless "Unchanging" is ticked; "Group [*]" puts an array's elements
    in one row. Click a row: the Field tab opens with its chart; the What changes
    tab (or `w`) brings the list back as it was (filter, order, scroll), and `w`
    again goes back to the chart. A plain drag on the timeline counts only that
    range, marked on the timeline, and opens What changes; a click still chooses a
    message; "Whole session" undoes the range.
28. In the detail's tree, each field shows how often it changed in the session
    (×N); "Hide unchanging" (on at first, kept after Reload) hides the fields that
    never change, but never a warned or chosen one, and says how many it hid.
29. With sessions of two or three runs recorded at the same time (`sirr run a b c`):
    **Together** (`t`) shows a lane per session and all their messages in one list;
    a click on a name hides that session's messages and shows them again; choosing a
    message (list, timeline, `↑` `↓`) shows it beside the others' messages of that
    moment, with their fields; hiding the chosen message's session keeps the moment;
    "Open in its session" opens that message; `Esc` goes back. A session alone
    says that no other run recorded meanwhile.
