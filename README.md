<p align="center"><img src="vscode/media/logo.png" width="160" alt="SIRR logo"></p>

# SIRR

**S**end, **I**nspect, **R**ecord, **R**eplay — UDP datagrams, decoded from their binary format.

SIRR shows what a device sends over UDP while it sends it, records every message it receives, and lets you look back at the recordings in the browser. It learns a message format from a Kaitai Struct schema (`.ksy`) or an ImHex pattern (`.hexpat`): no code is written per protocol.

```
sirr protocol add alpha.hexpat                # teach it a format
sirr run alpha --port 5005                    # watch live, record everything
sirr report alpha                             # look back in the browser
```

- **Live:** every field of the latest message, changes highlighted, warnings for unexpected values, decoding errors shown where they occur.
- **Recorded:** every datagram as received, decodable again later with the parser it was recorded with; safe against power loss; bounded in size.
- **Looked back at:** a timeline of problems, every change of a field with its time, charts over hours of traffic, export to CSV and JSONL.
- **Local:** it runs on one computer, needs no server or database, and shows nothing to other computers.

## Install

SIRR runs on Windows, Linux and macOS. Windows is the main target.

### Windows package (no Python needed)

1. Download `sirr-<version>-windows-x64.zip` from [GitHub Releases](https://github.com/zdlys/sirr/releases) and extract it.
2. Double-click `install.cmd` (or run it in a terminal).
3. Open a new terminal: `sirr` now works there.

The package brings its own Python, Kaitai Struct compiler and Java runtime; no administrator rights and no network are needed. The program goes to `%LOCALAPPDATA%\Programs\SIRR`; your protocols, rules and recordings stay in the data folder `%USERPROFILE%\SIRR-Data`, which installing or updating never changes. To update, run the new package's `install.cmd`; to remove, `install.cmd -Uninstall`. See [docs/USER-GUIDE.md](docs/USER-GUIDE.md#1-installing).

### From source (Python 3.11 or newer)

```sh
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install .                    # or, to develop: pip install -e ".[dev]"
```

`sirr protocol add` also needs the [Kaitai Struct compiler](https://kaitai.io/) 0.11, which requires Java (macOS: `brew install kaitai-struct-compiler`); monitoring itself does not need it.

### Offline bundle (computers without internet)

`python scripts/build_offline_bundle.py` on a computer with network access writes `dist/sirr-offline-<version>.zip`: the project, all Python dependencies as wheels, the Kaitai compiler and Java runtimes, and installers for Linux/WSL and Windows. The target needs only Python 3.11 or newer. See [packaging/offline/README-OFFLINE.md](packaging/offline/README-OFFLINE.md) for the steps.

## Quick start

The first command creates the data folder with two synthetic demo protocols, so everything can be tried without a protocol of your own. The command gives the port (any free port; 5000 here). In one terminal:

```sh
sirr run demo_with_rule --port 5000
```

In a second terminal, send demo messages (every tenth one breaks a rule):

```sh
sirr send demo_with_rule --port 5000 --invalid 10
```

Stop the sender to see `NO DATA`; press `q` in the monitor to quit. Every run is recorded as a session (see [Sessions and recording](docs/REFERENCE.md#sessions-and-recording)); the last two lines name its folder and the command that opens it, and `sirr report demo_with_rule` opens it in the browser. The [User Guide](docs/USER-GUIDE.md#demo-in-ten-minutes) has a demo of ten minutes that uses every part.

`demo_with_rule` is the demo format with its rules filled in: expected values, limits, `never_decreases` and conditional rules (`when`). `sirr rules check demo_with_rule --table` shows its rules as tables. `demo` is the same format with its rules switched off: `sirr send demo --port 5000` sends random values, and `--invalid` stops with "no active rules".

## Commands at a glance

```
sirr protocol add FILE        add a .hexpat or .ksy: a protocol named after the file,
                              with its parser and a rules file
sirr rules edit NAME          write NAME's rules: what to warn about
sirr run NAME --port PORT     monitor NAME on PORT, and record every datagram
sirr send NAME --port PORT    test messages of NAME to PORT, without the device
sirr replay NAME              send one of NAME's sessions again, with its timing
sirr report [NAME]            look at the recordings in the browser
sirr export NAME              write one of NAME's sessions as JSONL or CSV
```

`sirr --help` lists every command; [docs/REFERENCE.md](docs/REFERENCE.md#commands) describes each one.

## VS Code extension

The extension puts SIRR into the VS Code activity bar: what listens, saved runs, sends, recordings and protocols, with sessions, field charts and rules files in VS Code's own UI. It comes as one `sirr-<version>.vsix` file and installs offline, without Node. See [docs/VSCODE-INSTALL.md](docs/VSCODE-INSTALL.md) to install it and [vscode/README.md](vscode/README.md) to use it.

## Documentation

| Document | For |
| --- | --- |
| [docs/USER-GUIDE.md](docs/USER-GUIDE.md) | Using the program, step by step |
| [docs/USE-CASES.md](docs/USE-CASES.md) | Short recipes: "how do I…" |
| [docs/REFERENCE.md](docs/REFERENCE.md) | Every command and part in detail: the data folder, rules, recording, the viewer, settings, performance, development |
| [docs/KEYS.md](docs/KEYS.md) | The keys of the terminal, VS Code and the viewer |
| [docs/RECORDING_FORMAT.md](docs/RECORDING_FORMAT.md) | The recording files, for tools that read them |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | How it is built and what it must do |
| [docs/DECISIONS.md](docs/DECISIONS.md) | The design decisions and their reasons |
| [docs/DISTRIBUTION_CHECKLIST.md](docs/DISTRIBUTION_CHECKLIST.md), [docs/VIEWER_CHECKLIST.md](docs/VIEWER_CHECKLIST.md) | Checks by hand before a release |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each version |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Building, testing and contributing |
| [SECURITY.md](SECURITY.md) | Reporting a security problem |
| [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) | The licenses of what the packages bundle |

## Limitations

- IPv4 unicast UDP only; one computer, no network access to the viewer.
- Datagrams dropped by the operating system (a full socket receive buffer) are not visible; the monitor's own drops are counted.
- Records waiting in memory are lost if the process is killed with SIGKILL or the machine loses power; records counted as written are on disk.
- 64-bit integers larger than 2^53 can lose precision in JSON tools that use floating-point numbers.
- Source IP filtering is not implemented.
- The tests run on macOS and Ubuntu 24.04; the Windows package is built and its parts are tested there. Running the test suite on Windows is new and may still show failures.

See [Limitations](docs/REFERENCE.md#limitations) in the reference for details.

## License

Copyright (c) 2026 Samet Yildiz.

SIRR is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License, version 3 or (at your option) any later version, as published by the Free Software Foundation. It comes with no warranty. See [LICENSE](LICENSE).

The release packages also contain third-party programs (Python, the Kaitai Struct compiler, a Java runtime and Python packages) under their own licenses; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
