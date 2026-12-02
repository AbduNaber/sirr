# Keys

One table for the keys of SIRR's tools: the terminal monitor (`sirr run`, and `sirr review`),
the session tab and the Together tab of the VS Code extension, and the browser viewer
(`sirr report`). Decision: D-38 point 7 in [DECISIONS.md](DECISIONS.md).

**The rule.** The same key does the same thing in every tool. A tool that does not have an
action leaves its key free: it does not use the key for something else. The arrows, `PgUp`
`PgDn` and `Home` `End` move in the main list of the screen: in the terminal's live view and
anomaly view that is the field tree, in VS Code and the browser viewer the message list (in
Together the merged list). That is one meaning: "move in the main list".

✓: the tool has the key. —: the key is free there. A note says where a key works only in a
part of the tool. A key with Shift (`N`, `Shift+Tab`, `Shift+F8`, `Shift+←`) is in the row of
the key without Shift: Shift goes the other way, or further.

| Key | Meaning | Terminal monitor | VS Code session tab | VS Code Together | Browser viewer |
| --- | --- | --- | --- | --- | --- |
| `↑` `↓` | one row up / down in the main list | ✓ | ✓ | ✓ | ✓ (also in its Together) |
| `k` `j` | as `↑` `↓` | ✓ | — | — | — |
| `PgUp` `PgDn` | a page up / down in the main list | ✓ | ✓ | ✓ | ✓ (also in its Together) |
| `Home` `End` | the first / the last row of the main list; live, `End` follows again | ✓ | ✓ | ✓ | ✓ (also in its Together) |
| `Tab` `Shift+Tab` | the next / the previous array or structure in the field tree | ✓ | — | — | — (the focus moves, as on every page) |
| `Space` `Enter` | open or close the array under the cursor | ✓ | — | — | — (`Enter` presses a focused button or row) |
| `e` `c` | expand / collapse all | ✓ | ✓ | ✓ (one fold state for all columns) | ✓ |
| `.` `,` | the next / the previous changed (highlighted) field of the message shown | ✓ (live view and anomaly view) | — | — | — |
| `n` `N` | the next / the previous anomaly | ✓ (anomaly view and `sirr review`; free in the live view) | ✓ | ✓ | ✓ |
| `F8` `Shift+F8` | the next / the previous anomaly (VS Code's key for the next problem) | — | ✓ | — | — |
| `]` `[` | the next / the previous change of the selected field | — | ✓ | — | — |
| `←` `→` `Shift+←` `Shift+→` | one second earlier / later by receive time; with Shift one minute | — | ✓ | — | — (on a focused panel border: moves the border) |
| `Backspace` | back to where the last jump started | — | ✓ | — | — |
| `a` | the anomalies on / off | ✓ (opens and closes the anomaly view of the session saved last) | ✓ (All ↔ Anomalies) | — | ✓ (All ↔ Anomalies) |
| `g` | go to: a message number, a time of day, `+5` / `-5` messages, `+10s` / `-10s`; under the empty input the list of events around the selected message (changes of enum and boolean fields, every message with warnings, gaps in reception, drops); near its first or last row the list gets more events | — | ✓ | ✓ (a time, `+5` / `-5` rows, `+10s` / `-10s`; no number, no events) | ✓ (a number or a time) |
| `f` | choose a field to chart | — | ✓ | — | ✓ |
| `d` | the changes of the field as anomalies on / off | — | ✓ | — | ✓ |
| `w` | What changes | — | ✓ | — | ✓ |
| `t` | Together | — | ✓ | — | ✓ (in its Together: leaves it) |
| `p` | the bytes of the selected message | — | ✓ | ✓ (the selected row's message) | ✓ |
| `/` | find a field | — | — | — | ✓ |
| `?` | the list of the keys (in VS Code a guide over the tab; `?` or `Esc` closes it) | — | ✓ | ✓ | ✓ |
| `m` | the Monitor screen | — | — | — | ✓ |
| `Esc` | close what is open (a rule filter, a list, Together, Monitor); leave a text box | — | ✓ (the comparison of two messages, then the rule filter) | — | ✓ |
| `s` | new session: end the session, keep it, start the next one (the whole port) | ✓ (live view) | ✓ (live view; also the "…" menu: New session) | — | — |
| `r` | reset: after a question, end the session, move it to the trash, start the next one (the whole port) | ✓ (live view; the question: `y`) | ✓ (live view; a modal question; also the "…" menu: Reset…) | — | — (the Reload button stays) |
| `y` | yes to the question asked | ✓ | — | — | — |
| `o` | open the session in the browser viewer | ✓ (anomaly view) | — | — | — |
| `q` `Q` | quit; in the anomaly view: back to the live view | ✓ | — | — | — |
| `1`–`9` | show the Nth run of a `sirr run a b c` | ✓ | — | — | — |
| `0` | show the next run (after the last, the first): every run, also after the ninth | ✓ | — | — | — |

Not in the table:

- `Ctrl+C` ends the terminal monitor (a signal, not a key of the monitor).
- The keys of a text box or a pick list (`Enter`, `Esc`, `↑` `↓` in a list of choices, the
  Go to box, find a field) are those of the box. VS Code's own keys (with Ctrl, Cmd or Alt)
  stay VS Code's; the session tab and Together use no key with Ctrl, Cmd or Alt, except `]`
  `[` typed with AltGr or Option on keyboard layouts that need it (many European layouts).
- In VS Code the actions of the session tab are also `SIRR:` commands in the Command Palette,
  where their keys can be changed (Keyboard Shortcuts).

`tests/test_keys_table.py` reads the key maps of the tools and checks them against this table:
every key a tool has is in a row with that tool marked ✓, every key of a ✓ row is one the tool
has, and no key is in two rows.
