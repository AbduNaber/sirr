# Design decisions

This file is the record of the design decisions of SIRR. Decisions are
numbered D-xx; open questions are numbered Q-xx and are at the end of the
file. Each record gives the problem, the decision, the reasons, the
alternatives that were not selected and, where there are any, the points that
are still open.

Status values:

- **Accepted**: the decision is valid. The record tells if the code exists.
- **Replaced**: a later record replaces it. The record tells which one.

Add a new record for a new decision. Do not change the text of an old
decision; add a new record that replaces it.

---

## D-01 Raw datagrams are the source of truth

- **Status:** Accepted, done.
- **Problem:** JSONL records were 18 to 26 times larger than the payload. A
  large session was slow to open.
- **Decision:** SIRR records each datagram as raw bytes with an index
  (recording format 2). Decoded values and change files are derived from them.
- **Reason:** raw bytes are small, and they let a new parser or new rules read
  an old session again.
- **Alternatives:** compact JSONL; JSONL with a table of field names; gzip
  (excluded by the requirements).

## D-02 Users write rules, never paths

- **Status:** Accepted, done.
- **Problem:** configs held paths to the parser, the rules and the
  recordings. Users had to keep these paths correct.
- **Decision:** names connect the files. A config names its protocol
  (`[decoder] protocol = NAME`); `rules/<config>.rules.ini` belongs to
  `configs/<config>.config.ini`. Commands make all other files. The only file
  that a user writes is the rules file. *(Changed by D-20: there are no
  configs; the rules file is `protocols/<p>/<p>.rules.ini`.)*
- **Reason:** a newcomer must not fight the tool.
- **Alternatives:** paths in the config (old behavior); one file for config
  and rules (rejected: the rules template lists every field, thousands of
  lines for a large protocol).

## D-03 Keep or remove a session at `q`

- **Status:** Accepted, done.
- **Decision:** `q` asks "Keep this session (N messages, T)? [Y/n]". `n` moved
  the session to the run's trash, `recordings/<run>/.trash`; retention
  removed the trash first. SIRR removes a session with 0 messages
  automatically. Ctrl+C, a hang-up or no terminal always keep the session.
  *(Changed by D-39: the session now goes to the one trash, the data
  folder's `.trash`.)*
- **Reason:** short test runs filled the session list.

## D-04 Charts follow the changes

- **Status:** Accepted, done.
- **Decision:** a chart counts the runs of equal values from the change files.
  It does not decode each message. The viewer stops an old chart request when
  a new one starts. A cache keeps 16 results for ended sessions.
- **Reason:** a structure chart of 90,000 messages took 4.9 s; now 0.75 s.

## D-05 Together: a name hides or shows its session

- **Status:** Accepted, done.
- **Decision:** a click on a session's name on the Together timeline hides or
  shows its messages. There are no check boxes.
- **Reason:** one way to do one thing.

---

## D-06 Several message types on one port: a shared port

- **Status:** Accepted, done (0.12.0).
- **Problem:** a device can send several message types to one UDP port. Each
  type has its own protocol. Two configs could not use the same port: the
  operating system gives each datagram to one socket only.
- **Decision:** configs can share a port. `sirr run meter status weather`
  opens a shared port one time. For each datagram, SIRR selects the protocol
  (D-07). Each protocol keeps its own config, rules, sessions and counters.
  There is no new command, file or setting. *(Changed by D-20: there are no
  configs; the command is `sirr run meter status weather --port 5005`.)*
- **Reason:** What changes, charts, rules and counters stay correct for each
  type. A user still writes only rules (D-02).
- **Alternatives:**
  - *One combined schema with a switch on the type.* It works, but What
    changes then compares messages of different types, the counters add all
    types together, and each rule needs a `when` condition.
  - *A `[dispatch]` section in the config* (type at byte N, value → protocol).
    It adds a setting that a user must write and keep correct.
  - *A "device" command* that groups protocols. It adds a new concept. "Device"
    stays only the name of the equipment that sends.

## D-07 How SIRR selects the protocol of a datagram

- **Status:** Accepted, done (0.12.0).
- **Decision:** SIRR decodes the datagram with each protocol on the port.
  1. A protocol is a **candidate** only if the decode has no error and reads
     the datagram to its last byte (no bytes left). Array counts and other
     length fields are read from the datagram itself, so this check works for
     variable sizes too.
  2. If one candidate has an ID check (D-09) and the others have none, the
     candidate with the ID check wins.
  3. One candidate: it gets the datagram.
  4. More than one candidate: the first protocol in the command gets it. SIRR
     counts the datagram as **ambiguous** and shows a warning. *(Replaced by
     D-12: an ambiguous datagram now goes to no protocol.)*
  5. No candidate: SIRR records the datagram raw, in an **unmatched** session
     for the port, and counts it. *(Changed by D-17: a datagram that passes the
     ID checks of one protocol and fails later is that protocol's decoding
     error.)*
- **Reason:** no datagram is lost, and each choice has a clear reason.
- **Note:** SIRR keeps the decode result of the selected protocol. It does not
  decode the datagram again.

## D-08 Check before start: refuse, do not guess

- **Status:** Accepted, done (0.12.0).
- **Decision:** before SIRR opens a shared port, it makes sample messages of
  each protocol (from its `.ksy`, as `sirr send` does) and gives them to the
  selection of D-07. If a sample of one protocol goes to another protocol, or
  is ambiguous, SIRR does not start. It names the two protocols and tells what
  to do (add an ID check, or use different ports).
- **Reason:** a wrong selection mixes two message types without a visible
  error. A clear stop at start is better.

## D-09 An ID check: any field with a fixed value

- **Status:** Accepted, done (0.12.0).
- **Decision:** any field whose value is always the same can identify a
  message type. Its name and its position do not matter: the decoder reads the
  fields before it first. In a `.hexpat` the check is
  `std::assert(field == value, "text");`. The converter writes it to the
  `.ksy` as `valid` on that field. An ID check is optional: a protocol without
  one is selected by D-07 rules 1 and 4.
- **Reason:** the format file is the correct place for a fact about the
  format, and ImHex itself also checks the assert.
- **Before this decision:** the converter reported every `std::assert` as
  unsupported, so the conversion was incomplete and `sirr protocol add`
  refused it.
- **Alternatives:** a setting in the rules file (`identifies = 0x01`). Rules
  make warnings; to select a protocol is a different job.

## D-10 (number not used)

This number was not assigned.

## D-11 A datagram must be read to its last byte

- **Status:** Accepted, done (0.12.2).
- **Problem:** with one config, a parser that stopped before the end of a
  datagram counted the datagram as decoded and ignored the bytes left. This
  had two results on Windows: `sirr run y` showed the datagrams of another
  protocol on the same port as y messages, and y's own datagrams, which leave
  bytes that its schema does not describe, looked correct alone but were
  unmatched on a shared port (D-07).
- **Decision:** everywhere, not only on a shared port, a decode that ends before
  the last byte is a decoding error `BytesLeft` ("N bytes left: the schema ends
  at byte M of L"), with the fields read as the partial message. `sirr run` also
  names the configs of the data folder on the same port that it does not start.
  *(This note is replaced by D-20: no file knows the port of a protocol.)*
- **Reason:** bytes that the schema does not describe are a technical error, not
  a detail to hide; one rule for one config and for a shared port.
- **Sessions before 0.12.2** keep their old reading: `session.json` has no
  `whole_datagram`, and readers then ignore bytes left as before.
- **Alternatives:** a warning instead of an error (the message would still
  count as decoded, and a wrong protocol would still look correct); bytes left
  allowed on a shared port (a short schema could take the messages of others).

## D-12 Ambiguous datagrams go to no protocol

- **Status:** Accepted, done (0.13.0). Replaces rule 4 of D-07.
- **Problem:** on Windows, messages of two protocols without an ID check got
  mixed: when both read a datagram to its end, the first protocol of the command
  got it with only a warning. The check before start used samples with at most
  3 array elements, so it missed overlaps of larger messages.
- **Decision:** SIRR does not guess. An ambiguous datagram goes to the port's
  unmatched session as an error of kind `Ambiguous`, which names the protocols.
  The check before start uses samples with up to 3, 20 and 200 array elements.
  Two protocols without an ID check whose sizes can be equal (the same fixed
  size, or one variable) give a note at start.
- **Reason:** a wrong protocol gives wrong values, wrong warnings and wrong
  charts; a datagram kept apart is visible and can be examined.
- **Alternatives:** keep the first protocol with a warning (the old rule);
  refuse to start whenever sizes can overlap (too strict without ID checks).

## D-13 Terminal keys: `s` saves, `r` resets

- **Status:** Accepted, done (0.13.0).
- **Decision:** `s` ends the session, keeps it and starts the next one (the old
  `r`); the screen stays live with a one-line summary, and `a` shows the
  anomalies of the session saved last. `r` asks `Discard this session? y/N`; `y`
  moves the session to the trash and starts the next one.
- **Reason:** a user needs a quick way to drop a test run. Tools such as
  Wireshark ask before a restart throws away captured data, so `r` asks, and the
  session goes to the trash (recoverable) instead of being deleted.
- **Alternatives:** `r` without a question; a permanent delete; `s` opening the
  anomaly screen at once (it interrupts the live view while the device sends).

## D-14 Conditional rules: labelled sections with `when`

- **Status:** Accepted, done.
- **Problem:** the expected value of a field often depends on other fields
  (a flag is set only while a mode is active). `rules.ini` had one rule per
  field (configparser refuses duplicate sections) and no conditions.
- **Decision:** a section may carry a label after `#`, `[status.flag #valid]`,
  so one field can have several rules; the rule ID is `status.flag#valid`. A
  key `when` holds a condition; a rule without `when` works exactly as before.
  - Grammar: comparisons joined with `and`, `or`, `not` and brackets;
    operators `== != < <= > >=`, `in (A, B)`, `not in (A, B)`. The left side is
    a field path, the right side only fixed values (enum names or numbers,
    numbers, `true`/`false`). No arithmetic, no field compared with another
    field (`@field` may come later), no exclusive bounds. `[*]` in a condition
    is the same array element as in the section path. A value may continue on
    an indented line.
  - No `otherwise`: a user writes the other case (`not in`, `!=`). Every rule
    whose condition holds is checked; order has no effect. When no rule
    applies, the field is not checked in that message (no warning).
  - A condition that names a field the message does not have skips the rule
    silently.
  - `never_decreases` with `when` compares with the last message in which the
    condition held.
  - A warning names the condition: `... (when status.state == OK)`.
  - A decision table is not a way to write rules; `sirr rules check --table`
    generates it from the rules to review them.
- **Reason:** sections stay plain INI that Notepad users can edit; each case is
  readable on its own; the table gives the overview without a second format.
- **Alternatives:** a decision table as the file format; free expressions with
  arithmetic and field comparisons (rejected: hard to check, hard to generate
  values for in `send`); an `otherwise` key (order-dependent).
- **Open:** comparing a field with another field (`@field`).

## D-15 One engine evaluates rules

- **Status:** Accepted, done.
- **Decision:** only the Python core decodes messages and evaluates rules.
  `rules check`, `send` and every front end (the viewer, the VS Code
  extension) use the core's compiled conditions or show its output; none
  evaluates a rule itself. The viewer draws no limit lines for a field with
  conditional rules and marks red only the warnings the monitor recorded.
  Conditions are parsed and compiled once at load into Python closures
  (measured on the development Mac: about 0.4 µs per evaluation, against about
  2 µs walking the syntax tree each time), so the user interface never waits.
- **Reason:** two implementations of the same rules would disagree sooner or
  later; a chart or a table that differs from the monitor's warnings would be
  worse than none.
- **Alternatives:** evaluating conditions in the viewer's JavaScript (a second
  engine); walking the syntax tree for every message (five times slower).

## D-16 `protocol add`, `update` and `delete`

- **Status:** Accepted, done.
- **Decision:** `sirr protocol add` refuses a protocol that is installed
  already and names `sirr protocol update`, which replaces its schema and
  parser (as `add` did before), lists the fields added and removed and checks
  the rules of every configuration of the protocol. `sirr protocol delete NAME`
  lists what goes and asks `y/N` (`--yes` without a terminal); then it moves
  the protocol folder, the configurations of the protocol and their rules
  files to `<data folder>/.trash/<time>-<name>/`. Recordings are never
  touched. *(Changed by D-20: there are no configurations; `update` checks the
  rules files of the protocol, and `delete` moves the protocol folder with its
  rules.)*
- **Reason:** adding by mistake must not replace a protocol; a protocol whose
  fields changed often breaks rules, and saying so at once saves a failed
  start. A configuration without its protocol cannot run, so it goes with it;
  the trash keeps a wrong delete recoverable, as with `r` (D-13).
- **Alternatives:** `add` replacing silently (the old behavior); `delete`
  refusing a protocol that still has configurations.

## D-17 Messages of another type on a protocol's port

- **Status:** Accepted, done (first form in 0.16.0, current form after it).
- **Problem:** a device sends several message types to one port and only one
  of them is monitored (`sirr run meter`). Every message of another type was a
  decoding error: counted, shown in place of the latest message (the screen
  flickered between two types) and listed with the errors in the viewer.
- **Decision:**
  1. A config alone on its port whose protocol has an ID check (D-09) is
     treated as a port with one config (since D-42: with or without an ID
     check): SIRR selects the datagrams (D-07) and records those of other
     types in the port's unmatched session, `port-<N>-unmatched`, the same as
     on a shared port. The protocol's session holds only its own messages, so
     they are numbered among themselves, and the unmatched session numbers its
     datagrams among themselves.
  2. The order of the selection, on every port that is selected:
     1. a protocol with an ID check that reads the datagram whole (D-07);
     2. a protocol whose ID checks the datagram passes, but that fails later:
        the datagram is a broken message of that protocol, a decoding error,
        shown and counted (this changes D-07 rule 5);
     3. a protocol without an ID check that reads it whole;
     4. none, or two or more at the first level that has any: the unmatched
        session (ambiguous: D-12).
  3. (Replaced by D-42 point 1.) Without an ID check, a config alone on its
     port is not selected: every datagram it cannot read stays its decoding
     error, and `sirr run` notes at start that messages of other types on the
     port count as errors.
  4. The terminal shows the unmatched session as a second config (`2`): the
     latest datagram as bytes (`0x44 0x4d ...`), those that differ from the
     datagram before it in color.
  5. With ID checks, `NO DATA` means "no message of this protocol".
- **First form (0.16.0):** messages of another type stayed in the protocol's
  own session, with status 3 (*unmatched*) and an Unmatched button in the
  viewer. Their numbers mixed with the protocol's (its messages got every other
  number), so the next version moved them to the port's unmatched session.
  Sessions recorded by 0.16.0 still read as before.
- **Reason:** a message of another type is noise, not a fault of the device; a
  broken message of the monitored type is a fault and must stay visible. Only
  an ID check tells them apart; without one, SIRR does not guess (as in D-12).
  One rule for one config and for several: each session holds only its own
  protocol's messages.
- **Alternatives:** dropping messages of other types (they would not be
  recorded); a separate numbering in the viewer only (the recording would
  still mix them); treating every unreadable datagram as unmatched (it would
  hide broken messages).

## D-18 `sirr send` sends steady values

- **Status:** Accepted, done.
- **Problem:** `sirr send` gave every field a new random value in every message,
  and changed the case of the conditional rules with every message. Nearly
  every field changed every time, so the terminal highlighted all of it and a
  demonstration showed nothing.
- **Decision:** values are steady by default, chosen from the rules and the
  type of each field, as device and signal simulators do:
  - `never_decreases` fields count up by one;
  - numbers with `min`/`max` move by small steps (1/50 of the range) now and
    then; other numbers, enums, booleans, array sizes and texts keep their
    value and change rarely;
  - a value is kept only while the rules that apply to it accept it, otherwise
    a new one is chosen;
  - a case of the conditional rules lasts 20 messages; when steady values
    cannot make a case true, random ones are tried.
  `--wild` keeps the old behavior: every value random in every message. A
  broken message (`--invalid`) does not change the steady values.
- **Reason:** a user only edits rules; the behavior of a field is derived
  from them, so nothing new has to be written. Random values stay available to
  test a parser.
- **Alternatives:** random values by default with a `--steady` option (easy to
  forget in a demonstration); a behavior per field (wave, counter, walk) set
  by a user (more to write; can come later).

## D-19 SIRR writes only into its data folder

- **Status:** Accepted, done.
- **Problem:** some commands wrote outside the data folder: `sirr export --csv
  FILE` (and `-` for standard output), a config given as a path (its
  recordings went next to the file), and the path keys `[recording] directory`,
  `[rules] file` and `[decoder] parser_module`, which tests use. Users had to
  choose places, and files went to places that SIRR does not know.
- **Decision:**
  1. `sirr export` always writes into `<data folder>/exports/`, with a name made
     from the session (`meter@5005-<time>.csv`). It never replaces a file. There
     is no FILE argument and no standard output.
  2. `sirr open exports|recordings|protocols` opens that folder in the file
     manager (Explorer, Finder, `xdg-open`). Without a desktop it prints the
     path.
  3. Configs given as paths and the path keys go. Tests use a temporary data
     folder through `SIRR_DATA`.
  Temporary folders of the system (Kaitai compile, self-test) stay: SIRR
  removes them. The standalone converter `python -m hexpat2ksy` is Q-03.
- **Reason:** one place for everything, as D-02 is for inputs. A user who must
  find an export runs `sirr open exports`.
- **Alternatives:** FILE as an option (two ways, and files outside the data
  folder again); `--stdout` for pipes (not used).

## D-20 A protocol is its format and its rules; the command gives the port

- **Status:** Accepted, done.
- **Problem:** a config held three different things: the UDP port, twelve
  display and recording settings, and the choice of a rules file. `sirr
  protocol add` made a config with the same name, and a second device needed
  `sirr config copy NAME NEW --port P`. It was not clear what a protocol is,
  which rules are active, and why `send` could not go to another host and port
  in the same way as `run`. Each new need added to the config.
- **Decision:**
  1. A protocol is what is true about a message wherever the device is: its
     format (`.hexpat` or `.ksy`, and the parser) and its rules. It does not
     know a port, a host or a lab. Its folder `protocols/<p>/` holds
     `<p>.rules.ini`, other rules files when needed (`bench.rules.ini`), and an
     optional `<p>.ini` with the settings that this protocol changes, written
     by `sirr protocol edit`.
  2. SIRR stores no port. Each command gives it:
     `sirr run meter --port 5005`; `sirr run meter status --port 5005` (a shared
     port, D-06); `sirr run meter --port 5005,5006` (one protocol on two ports);
     `sirr send meter --port 6000 --host 203.0.113.7`. `--rules bench` selects
     another rules file of the protocol.
  3. `sirr run meter` without `--port` does not start. It prints the command,
     the ports of meter's recordings and the saved runs that use meter (D-21).
  4. The settings of all protocols are in `<data folder>/settings.ini`. SIRR
     makes it with the default values.
  5. Recordings are named `<protocol>@<port>` (`meter@5005`). The unmatched
     session of a port stays `port-<N>-unmatched`.
  6. Configs go. `sirr protocol add FILE` makes no config and needs no port;
     with `--port P` it prints the run command. For one release, `config copy`
     and `config edit` print the new command.
  7. The selection on a port (D-06 to D-09, D-12, D-17) does not change. `sirr
     run` no longer names other protocols of the port (D-11): no file knows the
     port of a protocol.
- **Reason:** each question has one answer in one place: what (the protocol),
  where (the command), what is correct (the rules), how to show and record
  (`settings.ini`). The command shows the port, so SIRR cannot use a stored
  port by mistake (D-08: refuse, do not guess). A strict model can become
  easier later without breaking users; a loose model cannot become strict.
  This is important before SIRR goes to users with a UI.
- **Alternatives:**
  - *Configs as today.* The reasons above.
  - *The protocol holds everything, the port too.* A second device needs a
    second protocol.
  - *A default port in the protocol and `--port` to change it.* The
    protocol then holds a fact of the lab: a copy in another lab listens on
    the wrong port, and a UI has no place for its ports.
  - *One setup file (ports to protocols) that `sirr run meter` reads when the
    command gives no port.* Close to the old model and easy to migrate, but
    the setup file is the natural place for each new need of a device (it
    becomes the config again), and SIRR uses a stored port that the command
    did not name. Long-running servers work this way; tools that a person
    starts again and again (git, ssh, IDEs) do not.
  - *Device names (`--as unit-a`).* Not now: recordings show `meter@5006`. A
    later flag can add names without breaking anything.

## D-21 Saved runs and saved sends

- **Status:** Accepted, done.
- **Problem:** with D-20, a lab with several ports must be typed again every
  day, and a UI has no place for the ports that a user drops protocols on.
- **Decision:**
  1. `--save NAME` adds the arguments of the command as one line to a file in
     `<data folder>/saved/`: `sirr run meter status --port 5005 --save lab`
     adds `meter status --port 5005` to `lab.run`; `sirr send meter --host
     203.0.113.7 --port 6000 --rate 10 --save bench` adds a line to
     `bench.send`.
  2. `sirr run --saved lab` starts each line of `lab.run`; `sirr send --saved
     bench` sends each line of `bench.send`. With `--show`, they print the
     lines as full commands and do nothing more. `sirr saved` lists the saved
     files; `sirr saved remove lab 2` removes line 2.
  3. A saved file holds command lines, never keys. A new need is first a flag;
     then a saved line can hold it with no other change.
  4. SIRR uses a stored port only when the command names the saved file. Each
     saved line also works as a plain command. Commands and the UI write these
     files; a user does not have to (D-02).
  5. A line whose protocol does not exist stops the start and names the line.
- **Reason:** this is how git and ssh work (`git remote`, `Host` in
  `~/.ssh/config`): explicit commands are the base, and names that commands
  write are short forms. JetBrains IDEs do the same with temporary run
  configurations that a user can save.
- **Alternatives:** `sirr run @lab` (PowerShell reads `@lab` as splatting, so
  a user must type `"@lab"`); a separate verb, `sirr start lab` (two ways to
  do one thing); no sign, `sirr run lab` (not clear when a protocol has the
  same name); keys instead of command lines (the setup file of D-20 again).
- **Amendment (found while designing the VS Code UI):**
  6. `sirr send --save` of 0.18 (keep every sent message as files in
     `sent/`) is renamed `--keep`. `--save NAME` means "saved run" in `run`
     and `send` alike.
  7. `sirr saved add NAME ARGS...` adds a line without starting anything
     (`sirr saved add lab meter --port 5009`), so that a UI can save a run
     that listens already. `--save NAME` on `run` and `send` is the short
     form: start and add.
  8. One name space: `saved/NAME.run` and `saved/NAME.send` cannot share a
     name. `sirr saved` lists both kinds; `sirr saved remove NAME [LINE]`
     needs no suffix.
  9. A run that a saved line started and that was restarted with another
     set of protocols (D-22 rule 4) is ad hoc from then on; `sirr status`
     and the UI say "was lab, line 1". The saved line does not change by
     itself. To keep the new set: `sirr saved remove lab 1`, then
     `sirr saved add lab ...` (a UI does both with one Save).
  Reasons: one word for one thing (`--save`); every UI action is a command
  (D-25 rule 1); one list of saved names is simpler than two; a file changes
  only when a user asks for it.

## D-22 Running runs: status, stop and restart

- **Status:** Accepted, done.
- **Problem:** a UI must know what listens now, stop a run that a terminal
  started, and add a protocol to a port that listens. Ctrl+C cannot easily be
  sent to another process on Windows.
- **Decision:**
  1. Each `sirr run` process writes a small file in `<data folder>/.running/`
     (process id, protocols, ports, saved file and line, start time, command)
     and removes it when it ends. `sirr status` lists these files; it removes
     the files of processes that do not exist any more.
  2. `sirr stop --port 5005`, `sirr stop --saved lab` and `sirr stop --all`
     write a stop request next to that file. The process reads it at its next
     tick (0.5 s) and ends as with Ctrl+C. This works the same on Windows,
     Linux and macOS.
  3. One process for each command or saved line. A stop of one port of a
     process ends the sessions of that port; the process ends with its last
     port.
  4. To add a protocol to a port that listens, the process stops and starts
     again with the new list of protocols: a new session. A session keeps a
     fixed set of protocols. Datagrams that arrive in the short gap are not
     recorded, and the UI shows "restarted".
  5. `session.json` records the command, and the saved file and line that
     started it, so that Together and a UI can group the sessions of one
     start.
- **Reason:** Windows is the main platform, but SIRR stays multiplatform. A
  file that the process reads at its tick is the simplest way that works on all
  three.
- **Alternatives:** signals (not on Windows); a local socket for each process
  (more code, and one more port); a protocol added to a running session (a
  change of the recording format); one process for each port (a command with
  two ports would need two screens).

## D-23 A port without a protocol

- **Status:** Accepted, done.
- **Problem:** before the format is known, a user wants to see if a device
  sends to a port, from where, and how many bytes; or to find that a device
  sends to another port than expected.
- **Decision:** `sirr run --port 5005` without a protocol listens and records
  each datagram in `port-5005-unmatched`, and the terminal shows it as bytes
  (D-17, rule 4). SIRR does not try the installed protocols on unmatched
  datagrams and does not suggest one: unmatched stays unmatched.
- **Reason:** the unmatched session exists already (D-17); only the rule "at
  least one protocol" goes. A suggestion is a guess (D-08, D-12).
- **Alternatives:** a note such as "these datagrams read as status" (a guess;
  it would replace the note of D-11); a separate raw capture command.

## D-24 `sirr migrate` moves an old data folder to the new model

- **Status:** Accepted, done.
- **Decision:**
  1. When the data folder has `configs/`, each command except `sirr migrate`
     stops and says: run `sirr migrate` (`--dry-run` shows the changes).
  2. `sirr migrate` makes one saved run for each config (`saved/<config>.run`,
     with its port, and `--rules` when the config has its own rules file);
     moves `rules/<config>.rules.ini` next to its protocol (a copy keeps its
     name: `meter-b.rules.ini`); writes the settings that differ from the
     defaults to `<p>.ini` and reports two configs of one protocol whose
     settings differ; moves `configs/` and `rules/` to
     `.trash/<time>-migrate/`; and prints a report.
  3. Old recordings stay where they are and stay readable.
  4. `sirr run NAME` with the name of an old config that is not a protocol
     prints `sirr run --saved NAME`.
- **Reason:** explicit over implicit: a user sees the changes first, and
  nothing is lost.
- **Alternatives:** an automatic change at the first start (it changes files
  without asking).

## D-25 Rules for every UI

- **Status:** Accepted, for the live viewer and the VS Code extension.
- **Decision:**
  1. A UI has no model of its own. Each button runs a SIRR command, and the UI
     can show that command.
  2. A UI can remember a selection (for example the last saved run) only if
     the selection is visible before Start.
  3. The status bar always shows what listens: `SIRR ● lab: 5005, 5006`.
  4. A drop starts at once (ad hoc). Save is a separate action.
  5. With one saved run, the UI shows its ports and does not show the words
     "saved run".
- **Reason:** the command line is the base and UIs show it (D-20, D-21). Rule 3
  is the lesson of kubectl contexts and AWS profiles: a stored choice that is
  not visible sends commands to the wrong place.

## D-26 A run is built from the command; the config loader goes

- **Status:** Accepted, done.
- **Problem:** after D-19, `AppConfig` still carried values that only a config
  file gave (`parser_module`, `recording.directory`, `rules.file`), and the
  session of a port's unmatched datagrams was made by copying a config
  (`replace(template, ...)`). With D-20 there is no config file at all, so a
  loader patched to live on would be a vestige. `session.json` recorded
  `config_name` and `config_path`, which have no meaning without configs.
- **Decision:**
  1. A run description built from the command and the data folder replaces
     `AppConfig` and `load_config`: protocol, port, bind address, rules file,
     and the settings (`settings.ini`, then `<p>.ini`). One such description
     per protocol on a port; the unmatched session of a port takes its
     settings from the first protocol named for that port in the command (the
     old rule, now written down).
  2. `session.json` drops `config_name` and `config_path`. It records
     `protocol`, `port`, `rules_file` (the file name), `command` (the full
     command line) and `saved` (file and line, D-22, when there is one). The
     name of a session folder's parent (`meter@5005`) is what readers show; the
     viewer and `review` read the new fields and fall back to `config_name` for
     old sessions.
  3. No module outside the run description reads a config file, and no test
     writes one.
- **Reason:** one source for what a run is, built where the command is read.
  A description that a command fills is also what a UI (D-25) and a saved
  line (D-21) produce; they never go through a file.
- **Alternatives:** keep `AppConfig` and fill it from the command (the names
  of its fields keep telling a story of files that are gone); keep
  `config_name` in `session.json` with the value `meter@5005` (the same word
  for two different things).

## D-27 The in-place rewrites of old configs go with `sirr migrate`

- **Status:** Accepted, done.
- **Problem:** `migrate_names` (0.7 to 0.8) and `simplify_configs` (0.8 to
  0.9) rewrote configs at the start of every command. D-24 adds `sirr
  migrate`, which removes `configs/` altogether. Three layers of migration
  would work on a folder that the third one empties.
- **Decision:** `sirr migrate` reads every config with `configparser` only:
  the port, and the protocol from `protocol = NAME` or from the protocol
  folder in a `parser_module` path; the rules file from `[rules] file` or from
  the name. It therefore takes data folders of 0.7 to 0.18 in one step. The
  two in-place rewrites, their regular expressions, `load_config_text` and
  their tests go in the same change. A data folder that still has
  `configs/` after that is only ever met by `sirr migrate`.
- **Reason:** the last release before SIRR gets a UI is the last place where
  such code can be deleted (D-25, and the rule that once SIRR ships with a
  UI its files and keys stay backward compatible, D-51 point 2).
- **Alternatives:** keep the rewrites so that `sirr migrate` sees only 0.9
  configs (more code, and two commands that change files on their own).

## D-28 A saved line is tokens without paths

- **Status:** Accepted, done; adds to D-21.
- **Decision:** a saved line is split with `shlex.split` in POSIX mode on
  every platform, and written with `shlex.join`. The words of a line are
  protocol names, ports, hosts, rules names and flags; none may hold a space
  or a path (D-19), so the quoting of Windows paths never comes up. A line
  that does not split, or that names a protocol or rules file that does not
  exist, stops the start and names the line (D-21, rule 5).
- **Reason:** one parser for the file and the terminal; a line that works as a
  command is what a user reads with `--show`.
- **Alternatives:** JSON lines (not readable as commands); `shlex` in
  non-POSIX mode on Windows (two ways to quote one file).

## D-29 Package layout

- **Status:** Accepted, done (one change of pure moves, after the work of
  D-19 to D-28).
- **Problem:** `src/sirr/` had become a shelf of unrelated modules (`app`,
  `shared`, `export`, `replay`, `selftest`, `sender`, `send_rules`), the send
  feature was spread over three packages, and two sample generators existed
  (`hexpat2ksy/sample.py` from a pattern, `protocols/ksy_sample.py` from a
  schema) although every installed protocol has a schema.
- **Decision:**
  1. `sirr/run/`: `app`, the group, `shared` and the running-process files of
     D-22. `sirr/send/`: `sender`, `send_rules`, `ksy_sample` and the saved
     sends of D-21. `export`, `replay` and `selftest` go to the package of the
     command that uses them.
  2. `sirr send` generates from a schema only. The sample generator of
     `hexpat2ksy` goes when Q-03 is decided; until then `sirr send FILE.hexpat`
     stays as it is. *(Changed by D-41: it stays, used by `sirr send` for
     .hexpat sources.)*
  3. A CLI module parses and prints; the logic that `send_main` and
     `_rules_target` held moves into `sirr/send/` and `sirr/protocols/`
     when those modules are next touched, not as a separate task.
  4. `viewer` and `report` stay two packages: the gain is small and the diff
     is not.
  5. The move changes no behaviour and no file format; the tests move with
     the code.
- **Reason:** a reader should find a feature in one place. The moves wait for
  the work of D-19 to D-28, which rewrites much of `app`, `shared` and
  `sender` anyway; moving first would mean moving twice.
- **Alternatives:** move at once (double work); never move (the shelf grows
  with D-22 and D-21).

## D-30 `sirr report` is the local control plane of every UI

- **Status:** Accepted, done.
- **Problem:** the live viewer and the VS Code extension both need to know
  what listens, to start and stop runs, to list and change saved runs, and
  to show a running session as it grows. Two UIs with two ways to do this
  would be two models (D-25 rule 1).
- **Decision:**
  1. The report server (127.0.0.1 only, the per-run token on every request,
     GET and POST alike) gets the answers every UI needs: `/api/running`
     (what listens, from `.running/`), `/api/protocols`, `/api/saved`, and
     the actions `/api/start`, `/api/stop`, `/api/saved-add`,
     `/api/saved-remove`, `/api/send` as POST. Each action calls the same
     function as the command of the same name and answers with the command
     line it stands for, which the UI shows (D-25 rule 1). A start spawns one
     `sirr run` (or `sirr send`) process, detached, so that it outlives the
     server (D-22: one process per command).
  2. A session that is running (its `.running/` file exists and its
     `session.json` has no `end`) is served live: `/api/session` says
     `running`, the index and the messages grow, and the viewer follows them
     with a short poll while it is running. The list marks running sessions.
  3. `sirr report --serve` prints one JSON line with the address and the
     token and serves without a browser, for a program that starts the
     server (the extension).
- **Reason:** one model, one place for the mechanism; the UIs are views
  (D-25). The server already has the token, the data folder and the
  readers.
- **Alternatives:** the extension running CLI commands and parsing their
  text (fragile, and no live sessions); a second server for control (two
  tokens, two ports).

## D-31 The VS Code extension: plain JavaScript, built without Node

- **Status:** Accepted, done.
- **Problem:** the extension must install from a file on Windows computers
  without internet access, and the development computers do not all have
  Node.
- **Decision:**
  1. The extension lives in `vscode/` of this repository: `package.json`,
     `extension.js` and its modules in plain JavaScript with `// @ts-check`
     and JSDoc, no bundler, no runtime dependency but the VS Code API.
  2. It starts `sirr report --serve` once, reads the address and the token,
     and uses the API of D-30 for every view and action; the viewer is shown
     in a webview that frames the server's page. Every action's command line
     goes to an Output channel "SIRR" (D-25 rule 1). The status bar item shows
     what listens (D-25 rule 3). *(The framed viewer is replaced by D-33.)*
  3. `tools/build_vsix.py` builds `dist/sirr-<version>.vsix` with Python
     alone (a `.vsix` is a zip with `extension.vsixmanifest`,
     `[Content_Types].xml` and `extension/`). Install with
     `code --install-extension sirr-<version>.vsix`; no marketplace.
  4. The extension's version is SIRR's version; it refuses to start with a
     `sirr` whose version differs in the first two numbers and says which to
     install.
- **Reason:** no toolchain to install on the target computers or on the
  development computers; the extension is a thin view over D-30, so there is
  little code to type-check.
- **Alternatives:** TypeScript with `vsce` (needs Node and npm; can come later
  if the extension grows); the extension talking to SIRR with its own
  protocol (two models).

## D-32 Copying a protocol and a rules file

- **Status:** Accepted, done.
- **Problem:** the VS Code UI has "⧉ copy protocol" and "+ new rules file (a
  copy)" in Protocols, but no command did either: a user copied folders by
  hand (and D-02 says a user writes only rules).
- **Decision:**
  1. `sirr rules copy PROTOCOL NEW [--from NAME]` writes
     `protocols/<p>/NEW.rules.ini` as a copy of `<p>.rules.ini` (or of
     `NAME.rules.ini`); it refuses a name that exists. `--rules NEW` selects
     it.
  2. `sirr protocol copy PROTOCOL NEW` copies the protocol folder: the source
     (`.hexpat` or `.ksy`), the parser, `<p>.ini` and every rules file, with
     `<p>.rules.ini` renamed `NEW.rules.ini`; the parser module is generated
     again for the new name. It refuses a name that exists. Use: a variant of
     a protocol (a malformed sender, a next revision of the protocol
     definition) without touching the original.
  3. Both are reachable from the control API (D-30) and from the UIs.
- **Reason:** one command for each thing a button does (D-25 rule 1).
- **Alternatives:** copy in the UI only (no command, against D-25); a
  `--rules` that makes a missing file (`rules check` did this; D-35 point 4
  removes it).

## D-33 The VS Code extension gets its own UI; the core is what is shared

- **Status:** Accepted, done.
- **Problem:** 0.21 showed the browser viewer framed in a VS Code tab (D-31).
  It looked and behaved like a foreign page there (its own keys, its own
  theme), and its features followed the browser, not VS Code. A web app beside
  the extension is not certain.
- **Decision:**
  1. What SIRR shares between UIs is the core: the Python program and its
     control API (D-30). Each UI is a view of it (D-25).
  2. The VS Code extension builds its own UI for everything, the session
     viewer included: webviews written for VS Code (its theme variables, its
     keybindings and Command Palette commands), native trees, editors,
     Problems and Outline where VS Code has them.
  3. The browser viewer stays as it is and gets fixes only, until Q-04 is
     decided. No new feature is built for it first.
- **Reason:** the core is common anyway, so the UI on top of it should fit its
  host. A UI decision for users without VS Code was open (Q-04); building for
  a web app that may not come is not worth it.
- **Alternatives:** one viewer shared by the browser and VS Code, VS
  Code-native only for editor work (less code, but the viewer stays a foreign
  page in VS Code); the framed viewer of 0.21.

## D-34 The VS Code UI

- **Status:** Accepted, done (0.23.0).
- **Problem:** D-33 says the extension builds its own UI, but not how.
- **Decision:**
  1. **Where things go:** a thing is in the tab when a user needs it for the
     main job of that tab; it is in a side bar or the panel only when it is
     extra (with the side bar closed, the job can still be done).
  2. **Session tab** (a webview): timeline, filters, a message list whose rows
     show the warning, the error or the fields that changed, and a column on
     the right with Rule hits and the selected message (its changes, its
     broken rules). Live: a dot on the tab; a click on a message pauses
     following, "↓ N new" (or End) resumes. The secondary side bar shows only
     extra information about the session.
  3. **SIRR: Field**, a panel view: the chart of the chosen field, every
     change, What changes, As anomalies.
  4. Every action of the viewer is a `SIRR:` command with the keys of the
     browser viewer (a, n/N and F8, g, f, d, t, w, p), active when a session
     tab has the focus. Go to and Chart a field are quick inputs; Show bytes
     opens a read-only text document.
  5. A drop of a protocol asks only the port in an input box; the form stays
     for "+ listen on a port…". Send opens its tab with no dialog before it. A
     drop on a running port asks before the restart. Errors that need a user
     action are notifications with actions.
  6. A start opens one live tab per port; a setting can open one live
     Together tab per start instead.
  7. Only VS Code's Outline and breadcrumbs; the SIRR Details Outline goes.
  8. The webviews ask the control API through the extension (no address or
     token in the page, no cross-origin requests); they use the `--vscode-*`
     theme variables. "Open in browser" stays only in the context menu of a
     recording until Q-04 is decided.
- **Reason:** each part of the job has one place, and the UI uses what VS Code
  already has (D-33).
- **Alternatives:** an earlier design with a form for every drop, a dialog
  before Send, a SIRR Details Outline of its own, and more in the side bars.

## D-35 Live refresh, SIRR Field, the rules preview and missing rules files

- **Status:** Accepted, done (0.23.3 and 0.23.4).
- **Decision:**
  1. **Live views refresh at least 10 times a second** (the session tab and
     Together in VS Code). They look every 80 ms, counted from the start of
     the previous look, and read only what is new (`/api/index?from=N`).
  2. **SIRR Field stays in the panel:** the panel tab is named "SIRR Field"
     and comes to the front, also over Terminal or Output, when the session
     tab asks for a field (∿ Chart a field, What changes, or the keys f and
     w). The two buttons are in the session tab's bar, so the click is where
     a user reads the session (D-34 rule 3 stays).
  3. **The rules preview stays as it is** (the decision tables with their
     gaps); the rules editor also shows a line above a field with gaps
     ("⚠ 3 gaps, not checked: …"; a click opens the preview).
  4. **`--rules NAME` with no such file is an error** that lists the
     protocol's rules files; it no longer makes an empty file that checks
     "OK". A new rules file comes from `sirr rules copy` (D-32).
  5. **`sirr send --invalid` without active rules stays refused:** there is
     no rule to break. The message says so and offers `--wild`.

## D-36 Build protocol

- **Status:** Accepted, done (0.24.0).
- **Problem:** after a change to a `.hexpat` or `.ksy`, a user had to find
  Update… on the protocol and pick the file again, and Kaitai's message named
  a YAML path, not a line.
- **Decision:**
  1. A **button** "SIRR: Build protocol" on a `.hexpat` or `.ksy` in VS Code;
     no shortcut. It saves the file and runs `sirr protocol update` from it
     (`add` for a file no protocol was built from: then a quick pick offers
     add or update).
  2. **A user builds:** nothing is built or checked on save (the active
     schema never changes without the click; an incomplete conversion stays a
     draft).
  3. **The problems are shown like a compiler's, without fail:** in Problems,
     on the line of the file a user edits: Kaitai's YAML path is found in the
     `.ksy`; for a `.hexpat`, the converter keeps the pattern line of each
     converted line; the converter's own findings have theirs. A build that
     works clears them.
  4. SIRR **remembers the file** a protocol was built from (a file of its own
     in the protocol folder, never edited by a user); `sirr protocol update
     NAME` uses it. A copy of a protocol (D-32) does not take it over.
  5. A protocol that listens decodes with the old parser until its port
     restarts: the button asks.

## D-37 A request about a live session costs what is new

- **Status:** Accepted, done (0.25.0).
- **Problem:** in VS Code the live tab sometimes showed new messages in
  groups. The report server remembered nothing about a session that is
  recorded: for each request it read the files again from their start.
  Measured (macOS, the demo protocol, 50 messages a second): `/api/rows`,
  asked by each look, 42 ms at 20,000 messages and 641 ms at 300,000; with a
  warning on each message `/api/message` 378 ms and a `/api/rule-hits` answer
  of 4.7 MB at 100,000; with 9 live tabs on a session of 100,000 messages,
  0.6 looks a second for each tab (target 12.5).
- **Decision:**
  1. **One rule, not one scenario.** It cannot be known how users will use
     SIRR. The cost of a request about a session that is recorded follows the
     data that is new since the last request, not the data recorded so far.
     The size of an answer has a limit.
  2. **The report server keeps a LiveSession** for each session that is
     recorded now: it reads the index, change and anomalies files from where
     it stopped. Its memory has a limit. A session that ended is read as
     before.
  3. **A benchmark of the axes holds the rule:** session length, warnings,
     message size, live tabs open together. Its budgets are tests.
  4. **The files stay the only interface** between the recording and the
     readers; the recording, the recording format and the processes do not
     change. A UI shows only what is on the disk.
- **Exception (since 0.30.2):** while the send form of a saved line is open,
  VS Code looks at `/api/sends` every second even when nothing sends,
  because a send of that line can start elsewhere (a terminal) and the form
  must show it (`vscode/src/sendPanel.js`). It stops when the form closes.
- **Alternatives:**
  - *Only `/api/rows` counts on.* It removes the delay that was seen first;
    the same fault stays in the other requests, and each gets its own cache.
  - *`sirr run` gives live messages directly to the UI* (a socket, from
    memory). The fastest; but a UI could show a message that is not
    recorded, the run gets a new job that must never slow reception, and the
    files are still needed for older messages.
  - *Another language* for the server or the whole program. The time
    measured is the time to read again; the same design in another language
    only moves the limit. The parser is Python made from the `.ksy` at run
    time, and the target computers may have no compiler.
  - *Another UI than the VS Code extension.* The delay is in the server,
    which each UI uses.

## D-38 The VS Code UI as one product

- **Status:** Accepted, done (0.26.0).
- **Problem:** the VS Code UI had gaps, and each new feature had added rows,
  buttons and views. Choices made topic by topic had contradictions: the
  same thing with several names, the same key with two meanings, the same
  action with two behaviours.
- **Principle:** the UI follows how the work is done; parts that are not
  needed are removed. Each change says what it removes. Each thing has one
  place.
- **Decision:**
  1. **One list of ports.** Running goes. Ports always has this name.
     Several saved runs are groups by name, and the runs that are not saved
     are one more group. A line shows "listening"; the rate and NO DATA are
     in the live tab.
  2. **Closing a live tab asks** in a modal question: [Stop recording], and
     "Keep recording" as the close button (Esc keeps). It does not ask when
     the run has ended or another view of the run is open. A setting turns it
     off. "Stop every run" also asks and lists the ports; a single ■ does not
     ask.
  3. **The trees keep their shape.** Only the rows and buttons that repeat a
     menu item go: "+ new rules file (a copy)" under each protocol and the
     Copy button.
  4. **The live tab bar** shows the rate, the time since the last datagram
     and the source; at NO DATA it shows "NO DATA 12 s". A changed field
     stays lit for four draws.
  5. **The timeline stays as it is.**
  6. **Jump keys:** ] and [ go to the next and the previous change of the
     selected field; ← and → move one second, Shift+← and Shift+→ one minute;
     ⌫ goes back to where you were before the last jump; g also takes +N and
     -Ns. A list of events in g comes later. A tab has **one selected
     field**: d, ], [ and the menus act on it; f asks with it selected.
  7. **One table of keys** for the terminal monitor, VS Code and the browser
     viewer: the same key does the same thing everywhere; a tool without the
     action leaves the key free. n and N go to the next and the previous
     anomaly everywhere; the terminal's "next changed field" moves to , and
     . ; the terminal's a opens and closes the anomalies; the browser viewer
     gives up r; Together gets PgUp, PgDn, n, N and g. *(Changed by D-51
     point 3.)*
  8. **Own languages** "SIRR Rules" and "ImHex Pattern" with own grammars; a
     .ksy keeps the colours of YAML.
  9. **Session actions** are editor title icons and Command Palette
     commands; they run the same function as the menus of the trees.
  10. **Readable Recordings and Recent:** date and time, duration, messages,
      anomalies; the folder name in the tooltip. "Move to trash…" runs a new
      `sirr session delete` (into the data folder's .trash); never on a
      session that is recorded now. *(Recent is removed by D-46.)*
  11. **Right-click menus, a closed list:** a menu has 8 items at most, and
      an item comes in only when another goes (the limit is removed by D-53).
      A tree row has one inline button (▶ or ■); its menu starts with the
      click action. A menu in a tab does not repeat the click. Labels use the
      name ("Stop lab"). Each Remove or trash item ends in "…" and asks. The
      value filter "Show only where FIELD = VALUE" is the one place for a
      filter; it uses the rule chip and Esc, so one filter is on at a time.
  12. **The bytes of the selected message in SIRR Details.** p shows them
      there and they follow the selection; the bytes document stays only for
      VS Code before 1.106. The Session view keeps only what the tab bar does
      not show. The Bytes view copies the bytes in the formats of the browser
      viewer, follows its width and looks as a code block. *(Changed by
      D-42: the extension needs VS Code 1.106 or later.)*
  13. **Own coloured icons in the style of Material Icon Theme** for SIRR's
      things; buttons stay codicons; sending has its own icon; the three
      "new" buttons use +. The languages give .ksy and .hexpat their icons;
      to give one to .ksy, "Kaitai Struct" is a language with the YAML
      grammar. *(Changed by D-44.)*
  14. **One word for one thing:** a run is `protocol@port` (the live tab
      "demo@5001 · live"); `udp/PORT` only for an action on the whole port.
      "not saved" (not "ad hoc"); "Open" for a session tab, "viewer" only for
      the browser viewer; "live view"; "Changes as anomalies (d)"; Remove for
      lines and saved runs, "Move to trash…" for a protocol and a session; one
      form for a date ("Mar 3 14:29").
  15. **One behaviour for one action:** "Update from a file" follows the flow
      of Build protocol; Replay and Export are the same from a tree, a title
      icon or a menu; "Open in the browser" only on a recording (D-34 rule 8).
- **Left open here and decided later:** the empty timeline of a session with
  no anomalies (D-41 point 4, D-45 point 2); the terminal's s and r for a run
  in VS Code (D-41 point 4); the Send tab (D-40).
- **Alternatives:** for each topic, the other layouts that were weighed: a
  separate Running view beside the ports; closing a live tab without a
  question; more rows and buttons in the trees; the bytes only in a separate
  document.

## D-39 One trash

- **Status:** Accepted, done (0.27.0).
- **Problem:** a session went to one of two trashes: the terminal's r (and
  "no" after q) moved it to `recordings/<run>/.trash`, which the disk limit
  empties first; `sirr session delete` moved it to the data folder's
  `.trash`, as `sirr protocol delete` and `sirr migrate` do, which the disk
  limit did not see.
- **Decision:** one trash, the data folder's `.trash`. Every move to the
  trash goes there, in the layout of D-38's `session delete`. The disk limit
  counts the sessions of its run that are in that trash and removes them
  first, oldest first, as it did with the run's own trash. A
  `recordings/<run>/.trash` of an older version is still emptied by the disk
  limit; nothing new goes there.
- **Reason:** one place to look for a removed session, and one rule for the
  disk limit.

## D-40 The Send tab and the Send tree

- **Status:** Accepted, done (0.27.0).
- **Problem:** the Send tab showed nine settings with their CLI flags before
  Start; while it sent it said only "sending · process N"; the Send tree
  showed a running send twice ("Open" and "Sending now").
- **Decision:**
  1. **The form:** one top line, protocol → host : port at rate /s, Save
     to…, Start (off until the port is set). The other settings are behind
     "More", closed; each setting that is not its default is a chip with ✕.
     No CLI flags on the labels: the "runs:" line is the one place for the
     command. The Fixed fields box and the preview table stay.
  2. **While it sends:** what was sent, the actual rate, the time and, with a
     count, what is left, in the words of the live tab ("● 3,412 sent ·
     10.0/s · 5 min 41 s"); `sirr send` reports them and `/api/sends` gives
     them.
  3. **The tree:** one list, as Monitor (D-38 point 1): one row for each
     send, saved lines ○ or ●, the sends that are not saved below; one inline
     button, the rest in the menu, which starts with the click action.
- **Alternatives:** the sent messages shown as the list and tree of a session
  tab (not chosen); the nine settings kept visible; two rows for a running
  send.

## D-41 Saved sends, the standalone converter, users without VS Code, three UI points

- **Status:** Accepted, done; the second UI point of point 4 is taken back
  by D-45.
- **Decision:**
  1. **`sirr send --saved`:** every line of a saved send starts at the same
     time, as a saved run does. Before, line 2 started only when line 1
     ended, and never when line 1 had no count.
  2. **Q-03, the standalone converter:** no `sirr protocol convert`. `sirr
     protocol add` and Build protocol already convert into the data folder
     and leave a draft and its report when the conversion is not complete.
     `python -m hexpat2ksy` stays a developer tool for the repository's
     `schemas/` folder; user documentation and the user's package do not
     name it.
  3. **Q-04, users without VS Code:** the requirement names the user
     interfaces: the terminal monitor, the VS Code extension (1.90 or later;
     the Bytes view in the secondary side bar from 1.106), and for users
     without VS Code the browser viewer as it is in this version, with fixes
     only (D-33). See docs/REQUIREMENTS.md section 2. *(The VS Code version
     is changed by D-42 point 3: releases 0.28.0 and 0.28.1 required 1.140;
     since 0.28.2 the extension requires 1.106 or later.)*
  4. **UI points:**
     - the list of events (changes of enum and bool fields, the first
       message of each warning, gaps in reception, drops) is part of Go to
       (g), with the limits of D-37; no new view;
     - the timeline is hidden while a session has no anomalies and comes
       with the first one *(taken back by D-45 point 2)*;
     - the terminal's s (end this session, start the next) and r (discard
       after a question, into the one trash, D-39) also work in a live tab of
       VS Code, with the same keys, in the tab's "…" menu and the Command
       Palette; a background `sirr run` gets them through one CLI command
       each (D-25).
- **Note:** several ports in a saved run and Q-02 are decided in D-42.

## D-42 A protocol alone on its port, several ports, the VS Code version

- **Status:** Accepted, done.
- **Decision:**
  1. **Q-02, a protocol without an ID check alone on its port:** "reads the
     datagram to its last byte" is the weaker ID, as on a shared port (D-07
     rule 3). A protocol alone on its port is always selected: a datagram it
     does not read whole goes to the port's unmatched session,
     `port-<N>-unmatched`, with its reason (for example "meter: 3 bytes
     left"). The protocol's session holds only the datagrams it reads whole.
     With an ID check nothing changes (D-17 rule 2). This replaces D-17 rule
     3: the note of `sirr run` at start ("messages of other types count as
     errors") goes. A broken message of a protocol without an ID check is now
     in the unmatched session, not a decoding error of the protocol: only an
     ID check tells a broken message from another type.
  2. **A saved run with several ports:** kept as it is: one live view for
     each port (`sirr.liveTabs` = `perPort`, the default; Together is the
     other value).
  3. **The VS Code version** (changes D-41 point 3): the requirement is the
     lowest VS Code that has every feature of the extension, not the version
     of one computer. That is 1.106: the Bytes view in the secondary side bar
     needs the `secondarySidebar` contribution point, new in 1.106 (VS Code's
     release notes); every other API the extension uses is older (the icons
     of Quick Pick items, `QuickPickItem.iconPath`, are from about 1.81).
     `engines.vscode` is `^1.106.0` (since 0.28.2). (0.28.0 and 0.28.1 asked
     for `^1.140.0`, and older VS Code versions refused to install them;
     before 0.28.0 it was `^1.90.0`.)
  4. **No limit on the number of runs:** SIRR cannot know how many sessions
     a user opens. `sirr run` starts any number of protocols and ports.
     Before, at most 9 (the terminal's keys 1 to 9), and since point 1 every
     port adds its unmatched session to that count. The terminal keeps 1 to 9
     for the first nine runs; `0` shows the next run, so it reaches every
     run.
- **Note:** the UI for several protocols on one port is D-43.
- **Alternatives for Q-02:** as before (every datagram is the protocol's, a
  datagram of another type is its decoding error and the screen flickers);
  selection by size, for fixed-size schemas only (two rules).

## D-43 Several protocols on one port in the VS Code UI

- **Status:** Accepted, done (0.28.0).
- **Problem:** the CLI can listen with several protocols on one port and send
  several to one port; the VS Code UI could not, or only with a restart or a
  hidden way.
- **Decision:**
  1. The Listen form takes several protocols (`sirr run meter status --port
     5005`); a drag of several protocols fills them all.
  2. Monitor shows one row for each port, `udp/5005 · meter, status`, as a
     tree: under it each protocol and `≠ other` (the unmatched session). A
     click on the port opens one live tab for the port (its protocols
     together: `perPort` means one tab for each port); a click on a protocol
     opens its tab. Right-click on a protocol: Remove from this port….
  3. Send is a tree of the same shape: `+ Send to a port…` asks host:port,
     protocols are dropped under the target, each with its rate; the tree is
     kept as a saved send. ▷ on the target sends every protocol that does not
     send yet, ▷ on a protocol sends only that one; while anything sends, the
     target's button is ■ (stop all).
  4. `+ Open a port…` in Monitor makes a port row; protocols are dropped on
     it; the port listens only after ▷ (so a drop never needs a restart). ▷
     with no protocol listens and shows the datagrams as bytes (D-23). A drop
     on a port that listens asks for a restart, as before.
  5. Monitor has no ▷ or ■ on a protocol row: adding or removing a protocol
     on a port that listens needs a restart, which loses about 0.25 s of
     datagrams (measured on macOS) and splits the sessions of every protocol
     of the port.
- **Open:** buttons on a protocol row come with "add or remove a protocol
  without a restart", which is left for later.
- **Alternatives:** a Send form with several protocols (the form grows and
  there are two places for one job); protocol buttons in Monitor at once,
  with a restart.

## D-44 Own icons everywhere

- **Status:** Accepted, done. Changes D-38 point 13.
- **Decision:** SIRR uses its own icons, in the flat coloured style of its
  tree icons (Material Icon Theme), everywhere VS Code takes an icon file:
  tree rows (also the "+" rows, the messages and the Field outline), view and
  editor title buttons, menu items, Quick Pick items and their buttons. Each
  icon has a light and a dark file where one colour does not read on both
  themes. Only where VS Code takes nothing but a codicon (a status bar
  message) does a codicon stay.
- **Known cost:** SIRR's buttons look unlike the buttons of VS Code itself
  (Explorer, Git), and a product icon theme that a user picks does not change
  them.
- **Alternatives:** codicons for buttons (D-38 point 13: a product icon theme
  such as Material Product Icons changes them); a setting per kind of icon
  (two sets of icons and tests, one more setting to understand).

## D-45 The events of g and the timeline

- **Status:** Accepted, done. Point 2 reverses a part of D-41 point 4.
- **Decision:**
  1. **The warnings in the events of g:** every warned message is an event,
     not only the first of each rule, because only the first would mislead a
     user. The list is long, so it grows while a user goes down in it.
  2. **The timeline:** always shown, also when the session has no anomaly:
     it shows at least where the user is in the session. This takes back the
     second UI point of D-41 point 4.

## D-46 Monitor without Recent; icons for expand and collapse

- **Status:** Accepted, done.
- **Decision:**
  1. Monitor has no Recent group any more: Recordings lists the earlier runs,
     so Recent was a second place for the same thing. Its "Start again" goes
     with it.
  2. The session tab's "expand all" and "collapse all" buttons were the
     characters ⊞ and ⊟, which were not understood. They are SIRR's own icons
     now (D-44): arrows that go out of a line (expand all) and into it
     (collapse all), as VS Code's unfold and fold.

## D-47 One add row in Monitor

- **Status:** Accepted, done.
- **Decision:** Monitor has one add row at its top level, "Open a port…", as
  Send has "Send to a port…": the same shape in both trees. The row "Listen
  on a port… (or drop a protocol)" goes; the listen form stays, opened by the
  + of Monitor's title, a protocol's "Listen on a port with this protocol…"
  and a drop of protocols on empty space in Monitor. Inside a saved run "Add
  a line…" stays (it writes a line into the file: another job).
- **Alternatives:** the three add rows of D-43 (two of them make a listening
  port in two ways).

## D-48 Collapse all in every tree

- **Status:** Accepted, done.
- **Decision:** Protocols, Monitor, Send and Recordings each have a Collapse
  All button in their title, with SIRR's own icon (the same as collapse all
  in the session tab, D-46). Before, only Recordings had one: VS Code's own,
  which draws its codicon (D-44). The four commands are not in the Command
  Palette (four of the same title).

## D-49 Expand all beside collapse all

- **Status:** Accepted, done.
- **Decision:** each of the four trees has Expand All just before Collapse
  All in its title, with the same icon as expand all in the session tab. VS
  Code has no command that expands a whole tree, so Expand All gives every
  row a new id (the tree's generation): VS Code shows a row it does not know
  with its default state, expanded.

## D-50 The menus and the field tree of Together

- **Status:** Accepted, done.
- **Problem:** in Together, right-click did nothing, and the fields were a
  flat list.
- **Decision:** Together gets the session tab's actions that have a use when
  sessions are compared side by side, with the session tab's titles (D-38
  point 14), and no action whose key Together does not have.
  - Row and column header: Open in its session tab · Show bytes (p) · Copy
    row · Copy message as JSON.
  - Field: Open in its session tab · Show bytes (p) · Copy value · Copy path.
  - The fields are a tree with one fold state for all columns, with Expand
    all and Collapse all; `e`, `c` and `p` work as in the session tab, and
    so does the hover on the bytes.
  These menus follow the closed list of D-38 point 11.
- **Not chosen:** Chart this field (f), Changes as anomalies (d),
  Next/Previous change (] [) and Show only this value in Together's menu:
  their keys or filters are not in Together.
- **Open:** `]` `[` in Together on a selected field, to compare the sessions
  at each change.

## D-51 What end-to-end scenarios changed

- **Status:** Accepted, done.
- **Problem:** checked against end-to-end scenarios, the UI misled a user
  or stayed silent in some places.
- **Decision:**
  1. UI choices and UI checks are made on end-to-end scenarios, not topic by
     topic.
  2. Once SIRR ships with a UI, backward compatibility covers the files and
     the keys, not the layout of the screen.
  3. Keys: a key never means something else in another tool. An action need
     not have the same key (or any key) in every tool. *(Changes D-38 point
     7.)*
  4. Each object keeps its main action visible; only secondary actions go
     into the context menu.
  5. A running session keeps the rules it started with; the UI says that the
     rules file changed. New session (`s`) does not read the rules file
     again: the new rules apply when the port is stopped and started.
  6. The session action "Save" is named "New session" (the key `s` and `sirr
     session save` stay).
  7. `?` shows the keys as a list with one line for each key, beside the
     page, not over it.
  8. A form with one question is asked in the box at the top ("Save as a
     saved run…"); Add a protocol stays a form, because its file path is a
     field a user wants to see and change.
  9. A replay belongs in Send, with the sends.
  10. Rule hits: one summary line in the session tab, the full list in SIRR
      Details.
  11. The rules notice is a short chip; its tooltip has the full sentence.
  12. A port that no saved run holds keeps its row after it stops, until
      Remove… or a save.
  13. "Open a port…" still only makes a row (first the port, then its
      protocols); a port row that does not listen has a visible `+` Add a
      protocol…, and a drop still works. This keeps D-43's "listens only
      after ▷".
  14. `≠ other` and its recording show only when a datagram arrived that no
      protocol reads.
  15. One live view for each port: a start reuses the port's ended live tab;
      a tab opened from Recordings is never changed.

## D-52 The look of the VS Code pages

- **Status:** Accepted, done.
- **Rule:** the parts of a screen are separated by contrast, not by one flat
  colour, and not by many colours.
- **Decision:** a page keeps what it has (the same rows in the same order,
  every function; an important setting is never hidden behind "More") and
  gets this look: each section is a panel on a slightly lighter ground with a
  bold title in the UI font; inputs are darker wells; one state pill with a
  tint (green while it sends) and one tinted warning line with its action as
  a button; the primary button has the most contrast, the others are quiet
  with a thin border; a table has a dark header row and rows with a light
  tone in turn; medium spacing. Colours come from the theme.
- **Applied:** the send form and, through shared CSS, the dialogs (0.30.2).
  Bytes follows the same rule: two neutral tones for neighbouring fields, one
  accent (the logo's yellow) on hover.
- **Session tab:** half of this look, not all of it: the bar, the timeline,
  Rule hits and the message are panels; LIVE and Warnings above zero are
  tinted pills; buttons have 4px corners; the list keeps the editor's ground
  in a thin frame with a dark bold header row and a bold selected row, and
  has no row tones (they tire the eyes at 10 messages a second);
  All/Anomalies keeps the button colour; Errors and Dropped stay plain.
- **Later records:** SIRR Field and Together: D-54. The browser viewer stays
  as it is (D-33).
- **Rejected:** colour bands, coloured chips and coloured table headers (too
  many colours); a form rebuilt in new groups (the existing form is kept and
  only its look is updated); six colours for the fields of Bytes;
  the full look in the session tab.

## D-53 Finding a field in the session tab

- **Status:** Accepted, done.
- **Problem:** with a large structure, What changes needs the path typed in
  its filter box; with no message (a new session, or after `r`) the message
  panel has no tree, so there is nothing to right-click. Example:
  `station.shelf.boxes[*].box_status` with about 40 items.
- **Decision:**
  1. **The protocol structure with no message:** when the message panel shows
     no message, it shows the protocol's structure from its schema
     (`/api/schema`): each field with its type instead of a value, an array as
     one branch `name[*]`. Several protocols on a shared port: one branch for
     each protocol. A `port-N-unmatched` session has no structure.
  2. **A search box, always,** at the top of the message panel: the words of
     the box (case does not matter, `_` and a space are the same) must all be
     in a row's path, and one of them in the row's own name. The rows that
     agree are marked, the branches that hold one open, "3 / 40" with ↑ ↓
     (Enter, Shift+Enter) goes from one to the next, which is marked more
     strongly and scrolled into view. The tree is not hidden. The text stays
     from message to message, and also on the structure. Esc empties it.
  3. **What changes here** on the right-click menu of a field or a structure
     (in a message and in the structure): SIRR Field opens What changes with
     the path in its filter box. A path with `[*]` turns Group [*] on. In the
     filter, `[*]` agrees with every index and `[N]` with the item N and with
     its grouped row.
  4. **Watch on a `[*]` path** means all the items.
  5. **A grouped `[*]` row of What changes opens** (▸) on the items that
     changed only, the most changed first, and one row "N never changed" for
     the others. A click on an item: its chart, as before.
  6. **The 8-item limit of D-38 point 11 is removed:** the field menu of the
     session tab has 9 items with What changes here. Menus still start with
     the click action and do not repeat it.
  7. **Watch** is a menu item of its own, beside Chart this field and What
     changes here, because its job is different. It uses SIRR Field, no new
     panel: on one field it opens the field's chart; on a structure or a
     `[*]` path it opens the list of the fields in it that changed, and a
     click on one opens its chart; ← on the chart goes back to that list as
     it was left. The list shows to which structure each field belongs, so a
     user goes in from there; it shows no value of the selected message.
  8. **The chart follows the selected message:** the chart of SIRR Field has
     a vertical line at the message selected in the session tab, which moves
     as the selection moves; its header shows the field's value at that
     message ("fault (3) · #612"); in the list of changes the change at that
     message, or the last one before it, is marked.
- **Rejected:** a "Found" box above the tree (the same values in two places,
  close to what Watch does); hiding the rows that do not agree.

## D-54 The look of SIRR Field, and the time between two messages

- **Status:** Accepted, done (0.33.0).
- **Decision:** SIRR Field gets the look of D-52 in the session tab's
  measure:
  - **Top bar:** a panel; the field picker a box with `∿`; the value at the
    selected message a pill; Chart / What changes (and Watch) a quiet
    segment, not the button colour; "Changes as anomalies" a pill (accent
    while on).
  - **What changes:** the same table and order (most changed first). On top
    a panel: the find box, `Group [*]` as an On/Off segment, the count of
    decoded messages as a pill, the long help in the tooltip of an `i`. The
    table in a framed panel with a dark bold sticky head; the change count
    next to a full-width bar; First and Last as `#N` in front and the time
    pale after it (the message number stands out); the fields that never
    changed in one row "N fields never changed" that opens. The Watch list
    gets the same table style.
  - **Chart:** the same kinds of chart. The summary as pills (colour only
    for the rule and the warnings); the chart in a panel with a value axis at
    the left, a time axis below, light grid lines and the name of the
    "changes" strip; on hover a dashed line and a small box at the pointer;
    on a state field the value names in their own column. The list of
    changes a panel with a dark bold head; the transitions as chips; a click
    on a chip shows only those changes. The list starts at 360 px and its
    edge is dragged (240 to 600 px, kept).
  - **The time between two messages:** a click on a change selects its
    message (as before); Shift+click on another change (in the list or on the
    chart) keeps the one before as a mark. Both stay coloured: the selected
    one dark, the mark pale. The chart shows both lines and the range between
    them with its time; below the list "#A → #B · time · N messages · M
    changes between", with ✕. The mark stays until ✕ or a plain click in the
    panel; when the selection moves in the session tab, the time is to the
    new one.
- **Together:** the list at the left is a panel as the session tab's message
  list (dark bold head, the selected row in the selection colour and bold, a
  dot of the session's colour before its name); each session column is a
  card as the session tab's message panel, with space between the cards and
  no lines; the session colour only as a dot in the card head; the head: the
  name bold, `#N`, the time in a pill, "0.4 s before" pale, ↗ at the right;
  an error or warning a tinted line in the card. Each column keeps its field
  tree (fold, Expand all / Collapse all) and every menu.
- **Rules preview:** the page reads as before (the same order, lines and
  text). A small pill starts the status line (green "OK", or red with the
  problem count); each table is in a thin frame with a dark bold head row, no
  lines between rows, a highlight on the row under the pointer; a gap row
  stays yellow; the field chips get slightly round corners; the chip and the
  table of the field in the editor keep the blue edge.
- **Not chosen:** What changes by structure (the order "most changed first"
  is lost, and Watch already lists by structure); the rules preview as cards
  (the table form is easier to read), or with the fields as a list at the
  left.
- **Open:** the time strip of each field in What changes, and zoom on the
  chart; both need a change to the query.

## D-55 The live message panel is updated in place

- **Status:** Accepted, done (0.33.0).
- **Problem:** with a long structure, looking at one field of the latest
  message is hard while the tab follows a live session; a user had to select
  an older message to stop it. **Cause (checked in a live session at 10
  messages a second):** following, the message panel is drawn again from the
  start for each new message (at most every 200 ms, `innerHTML`); a row moved
  between 601, 639 and 676 px in 5 s as the warning lines above it came and
  went, and 4 of 8 presses on the tree lost their row before the button was
  released (a lost click: a node does not open or close). A value cannot be
  selected with the mouse either.
- **Decision:** the panel is not drawn again: its rows stay, only the text of
  the values that changed changes (lit as before); rows come and go only
  where the tree changed (an array longer or shorter, a node opened or
  closed); the row at the top of the panel keeps its place when lines above
  it change. Clicks are not lost; a value can be selected; the values stay
  live and following goes on.
- **The warning lines:** at the top of the panel the rows below the warning
  lines still moved when their number changed (the panel cannot scroll above
  its top). The warnings of the message are one line, always there: "⚠ 2
  warnings ▸" (the first warning's text after it, cut to the width), "No
  warnings" pale when there are none. A click opens the list below the line
  and closes it again; it stays open or closed for the next messages.
- **Not chosen:** holding the panel while the pointer is on it (the value
  freezes); a fixed space as high as the most warning lines seen.
- **Open:** pinning fields on top of the panel.

---

# Open questions

Questions that are not decided yet, and questions that a decision answered. A
decision moves the answer to a record above.

## Q-01 Fragmented datagrams

- **Status:** Open. Only the facts are known.
- **Facts:**
  - *IP fragmentation* (a datagram larger than about 1472 bytes on Ethernet):
    the operating system joins the fragments and gives SIRR one full datagram.
    SIRR reads up to 65,535 bytes, so this works. If one fragment is lost, the
    operating system drops the full datagram and SIRR does not see it.
  - *Fragmentation by the device* (the device splits a message into several
    datagrams with its own part numbers): SIRR records each part as a
    separate datagram. It does not join them.
- **To find out:** does the device split messages itself?

## Q-02 A protocol without an ID check, alone on a port with other message types

- **Status:** Answered (D-42 point 1).
- **Facts:** since D-11 (0.12.2) a datagram must be read to its last byte.
  With `sirr run meter` alone and no ID check in meter, every datagram meter
  cannot read (another message type, or a broken meter message) was a
  decoding error of meter, shown with the fields read: the screen flickered
  between meter and the other type. Before 0.12.2 such datagrams looked like
  meter messages (bytes left were ignored), so there was no flicker, but the
  values shown were wrong. With an ID check (D-17) the other types go to
  `port-<N>-unmatched`.
- **Option discussed:** without an ID check, use "read to its last byte" as a
  weaker ID, as a shared port already does for protocols without one:
  datagrams meter does not read whole go to `port-<N>-unmatched`, broken
  meter messages too (each with its reason). No flicker, and one rule for one
  config and for several; but broken meter messages no longer count as
  meter's errors. This changes D-17 rule 3.
- **Note:** with D-20 there are no configs: read "a protocol alone on its
  port" (`sirr run meter --port 5005`). The question is the same.

## Q-03 The standalone converter

- **Status:** Answered (D-41 point 2).
- **Facts:** `sirr protocol add` converts a `.hexpat` with the internal module
  `hexpat2ksy`. `python -m hexpat2ksy` also works alone and writes where a
  user tells it, outside the data folder (D-19).
- **Option:** a `sirr protocol convert` command that writes a draft into the
  data folder, and no standalone use.

## Q-04 The UI for users without VS Code

- **Status:** Answered (D-41 point 3).
- **Facts:** some users will use SIRR without VS Code. They have the terminal
  and the browser viewer of `sirr report`. D-33 freezes the browser viewer
  (fixes only) until this question is answered.
- **To decide:** what those users get: the browser viewer as it is, a web app
  developed further, a desktop app, or the terminal only.

## Points left for later

These are not decided. Each one is named in its record.

- Comparing a field with another field in a rule condition, `@field` (D-14).
- A behaviour per field for `sirr send` (wave, counter, walk) (D-18).
- Device names such as `--as unit-a` (D-20).
- Adding or removing a protocol on a listening port without a restart, and
  then ▷ and ■ on a protocol row in Monitor (D-43).
- `]` and `[` in Together on a selected field (D-50).
- The time strip of each field in What changes, and zoom on the chart (D-54).
- Pinning fields on top of the live message panel (D-55).
