# Distribution checklist

What to check by hand before giving a user package
(`sirr-<version>-windows-x64.zip`) to anyone. The tests cover the parts
that can run on any computer (`tests/test_user_bundle.py`: the Python search
path, the launcher, the documents; `--self-test`); everything Windows itself
does is checked here, on a Windows 10 or 11 computer **without** Python, Java
or the Kaitai compiler installed and, ideally, without network access.

## Building

1. Bump `__version__` and commit; the package is built from `HEAD` (or `--ref`),
   never from uncommitted files.
2. `python scripts/build_user_bundle.py` on a computer with network access. It
   downloads the embeddable Python (pinned in the script, checked against the
   SHA-256 python.org publishes), the Kaitai Struct compiler and a Temurin Java
   runtime (both checked against their publishers' SHA-256), and installs the
   program and its dependencies for that Python on Windows.
3. The archive is about 70 MB; copy it to the target, for example on a USB drive.

## Installing

1. Extract the zip anywhere (not inside `Program Files`) and double-click
   `install.cmd`, or run it from a terminal.
   - No administrator prompt appears.
   - The self-test prints seven `OK` lines and "Self-test passed."
   - The program is in `%LOCALAPPDATA%\Programs\SIRR`; its `bin` folder is
     in the user's PATH (System Properties → Environment Variables).
2. In a **new** terminal (Windows Terminal, PowerShell and Command Prompt):
   - `sirr --version` prints the version.
   - `sirr` lists the commands.
   - `sirr --self-test` passes again.
3. A user name with a space or a non-ASCII letter (for example `É`) in its path:
   install and run `sirr --version`.

## Using

1. `sirr run demo --port 5000`: the full-screen monitor appears; Windows asks once
   whether Python may use the network (allow private networks only). Send
   messages from a second terminal with `sirr send demo --port 5000` and check that they are
   shown and recorded.
2. `sirr protocol add <a synthetic .hexpat> --port 5005`: converted,
   compiled (this uses the bundled Java), rules template created.
   `sirr protocol list` shows it with "ok".
3. `sirr send <name> --port 5005 --invalid 10 --truncate 25` while
   `sirr run <name> --port 5005` runs in another terminal: every 10th message has one warning and every 25th a
   decode error, exactly as `send` lists them.
4. Ctrl+C in the monitor: it stops at once, without a "Terminate batch job?"
   question, and prints the session folder.
5. `sirr rules edit <name>`: Notepad (or the program chosen for `.ini`
   files) opens the rules file; switch one rule on with a typo in its field
   name and save: the terminal names the line and the correct field. Fix it and
   save again: `OK`. Enter ends the command. `sirr protocol edit <name>`: switch on
   `refresh_rate_hz = 0` and save, the terminal reports it; put it back.
6. `sirr report <name>`: Chrome or Edge opens the viewer; the session is
   there. Ctrl+C stops it.
7. `sirr review <name>` and `sirr export <name> --jsonl` (the file goes into
   `SIRR-Data\exports\`; `sirr open exports` shows it).

## Updating and removing

1. Install a newer package over the old one with its `install.cmd`: "Updating"
   is shown; protocols, rules, saved runs and recordings in
   `%USERPROFILE%\SIRR-Data` are unchanged; `protocol list` still shows
   every protocol with "ok". (Parsers are not regenerated on update: the Kaitai
   compiler stays at 0.11 and the runtime at 0.11.x. Regenerate them with
   `sirr protocol update <name>` if that ever changes.)
2. Updating while `sirr` runs (start `sirr run demo --port 5000` first): the
   installer lists what runs and asks "Stop them now? [y/N]". `y` stops them
   (each session is closed and kept) and installs; `N` changes nothing and says
   what to do.
3. `install.cmd -Uninstall`: the program folder and the PATH entry are removed;
   the data folder is kept.
