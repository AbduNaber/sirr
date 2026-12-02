<p align="center"><img src="vscode/media/logo.png" width="160" alt="SIRR logo"></p>

# SIRR

**S**end, **I**nspect, **R**ecord, **R**eplay: a local tool that decodes UDP datagrams from a binary format you describe, shows them live, records every one and lets you look back at them later.

```sh
sirr protocol add telemetry.hexpat     # 1. describe the format once
sirr run telemetry --port 5005         # 2. watch live, record every datagram
sirr report telemetry                  # 3. look back in the browser
```

## 1. Overview

- **What:** SIRR shows what an external source (a device or a program) sends over UDP while it sends it, and records every datagram it receives.
- **How:** you describe the message format once, as an ImHex pattern (`.hexpat`) or a Kaitai Struct schema (`.ksy`). SIRR generates the parser; you write no code for a protocol.
- **Where:** on one computer, with no remote server and no database. The viewer is served on 127.0.0.1 only. It runs on Windows, Linux and macOS.

**Figure 1 · How the parts connect**

```mermaid
flowchart LR
  F["[1] .hexpat / .ksy"] -->|"sirr protocol add"| P["[2] Protocol<br/>parser + rules"]
  D["[3] External source<br/>device or program"] -->|"UDP datagrams to port N"| R["[4] Terminal monitor<br/>decodes and checks each datagram<br/>sirr run NAME --port N"]
  T["[5] sirr send<br/>test messages from the<br/>protocol's schema and rules"] -.->|"UDP"| R
  P -->|"parser + rules"| R
  R --> S[("[6] Sessions<br/>(recordings)")]
  S --> V["[7] sirr report server<br/>browser viewer, VS Code"]
  S --> E["[8] sirr export<br/>CSV / JSONL"]
  S -.-> Y["[9] sirr replay"]
  Y -.->|"UDP"| R
```

Solid line: normal use, with data from the external source. Dashed line: test traffic that SIRR makes, when there is no external source.

1. `[1]→[2]` `sirr protocol add` turns a format file into a **protocol**: a parser and a rules file.
2. `[3]→[4]` An external source (a device, or a program on this or another computer) sends UDP datagrams to port N. `sirr run NAME --port N` receives them and decodes each one with the parser of protocol NAME `[2]`; the command gives the protocol of the port, no file does. The terminal monitor shows the latest value of every field, marks the changes and warns when a value breaks a rule.
3. `[4]→[6]` Every datagram is also written to disk, in a **session**.
4. `[6]→[7]` The report server (`sirr report`, or the one the VS Code extension starts) reads the session files: sessions that ended, and live the sessions that are being recorded. It also starts and stops `sirr run`, `sirr send` and `sirr replay` for the viewer and VS Code.
5. `[6]→[8]` `sirr export` writes a session to a file.
6. `[5]→[4]` `sirr send` makes test messages from the protocol's schema and rules and sends them to the port, when there is no external source.
7. `[6]→[9]→[4]` `sirr replay` sends the datagrams of a recorded session again to the port, with their recorded timing.

## 2. What it does

| | What you get |
|---|---|
| **Send** `[5]` | Test messages when there is no external source (`sirr send`). SIRR makes them up from the protocol's schema and gives every field a value that its rules allow. `--invalid N` makes every Nth message break one rule, to see the warnings. |
| **Inspect** `[4]` `[7]` | Each message decoded into its fields, live: the latest message, the fields that changed, warnings for values the rules do not expect, and decoding errors. Recorded sessions open with a timeline of problems, the changes of each field with their times, and field charts. `sirr export` (also in VS Code) writes a session as CSV or JSONL. |
| **Record** `[6]` | Every datagram as received, in sessions per protocol and port. A session can be decoded again later with the parser it was recorded with. |
| **Replay** `[9]` | A recorded session sent again, datagram by datagram, with its original timing (`sirr replay`). |
| **Shared ports** | Several protocols on one UDP port; each datagram goes to the protocol that reads it (§7.1). |

## 3. Concepts

| Term | Meaning |
|---|---|
| **Datagram** | One UDP packet: the unit SIRR receives, decodes and records. |
| **Protocol** | A named message format, made from one `.hexpat` or `.ksy` file. It has a parser and a rules file. |
| **Parser** | The code generated from the format file that turns bytes into named fields. Each session keeps the parser it was recorded with. |
| **Rules** | The values you expect: `expected`, `min`, `max`, `never_decreases`, and conditional rules (`when`). A value outside them gives a warning. |
| **Session** | One recording of a protocol on a port, from the start of a run (or `s` in the monitor) to its end. |
| **Data folder** | Where protocols, rules and sessions are (§8). Installing, updating and removing SIRR do not change it. |
| **Demo protocols** | `demo` and `demo_with_rule`: the same synthetic format, without and with rules. They are created on first use, so SIRR can be tried without a protocol of your own. |

## 4. Install

| To | Windows | Linux | macOS |
|---|---|---|---|
| Use SIRR | §4.1 Windows package | §4.2 From source | §4.2 From source |
| Develop SIRR, run its tests | §4.2 From source | §4.2 From source | §4.2 From source |
| Install without network | §4.1 Windows package | §4.3 Offline bundle | — |

Requirements:

| | Needs |
|---|---|
| Windows package | Nothing. It contains Python, the Kaitai Struct compiler and a Java runtime. |
| From source | Python 3.11 or newer. `sirr protocol add`, `sirr protocol update` and `sirr protocol copy` also need the [Kaitai Struct compiler](https://kaitai.io/) 0.11 and Java 21 (the version the Windows package contains and the tests use). Monitoring, recording and the viewer do not. |
| Browser viewer | Chrome or Edge. |
| VS Code extension | VS Code 1.106 or newer, and SIRR on the same computer. |

### 4.1 Windows package (no Python needed)

1. Download `sirr-<version>-windows-x64.zip` from [GitHub Releases](https://github.com/zdlys/sirr/releases), copy it to the computer and extract it. (To build it yourself: `python scripts/build_user_bundle.py`.)
2. Run `install.cmd`.
3. Open a new terminal: `sirr` works there.

It needs no administrator rights and no network. The program goes to `%LOCALAPPDATA%\Programs\SIRR`.

- **Update:** run `install.cmd` of the new package.
- **Remove:** `install.cmd -Uninstall`.

Details: [User Guide §1](docs/USER-GUIDE.md#1-installing).

### 4.2 From source

Linux and macOS:

```sh
git clone https://github.com/zdlys/sirr.git
cd sirr
python3 -m venv .venv
source .venv/bin/activate
pip install .                    # to develop: pip install -e ".[dev]"
sirr --self-test                 # checks Python, packages, data folder, decoding, compiler, a UDP port
```

Windows (PowerShell):

```powershell
git clone https://github.com/zdlys/sirr.git
cd sirr
python -m venv .venv
.venv\Scripts\Activate.ps1       # cmd.exe: .venv\Scripts\activate.bat
pip install .                    # to develop: pip install -e ".[dev]"
sirr --self-test
```

Without the Kaitai Struct compiler, the self-test reports a failure for the compiler; everything except `sirr protocol add`, `update` and `copy` still works.

The Kaitai Struct compiler 0.11, with Java 21:

- macOS: `brew install kaitai-struct-compiler`.
- Debian and Ubuntu: `kaitai-struct-compiler_0.11_all.deb` from the [compiler's releases](https://github.com/kaitai-io/kaitai_struct_compiler/releases/tag/0.11), and Java.
- Windows: extract `kaitai-struct-compiler-0.11.zip` from the [compiler's releases](https://github.com/kaitai-io/kaitai_struct_compiler/releases/tag/0.11), put its `bin` folder on `PATH`, and install Java. SIRR finds `kaitai-struct-compiler` on `PATH` or next to the Python of the virtual environment.

### 4.3 Offline bundle

On a computer with network access:

```sh
python scripts/build_offline_bundle.py   # writes dist/sirr-offline-<version>.zip
```

The zip contains the project, all Python dependencies as wheels, the Kaitai compiler, Java runtimes, and installers for Linux/WSL (`install-linux.sh`) and Windows (`install-windows.cmd`). The target needs Python 3.11 to 3.14 on x86-64. Steps: [README-OFFLINE.md](packaging/offline/README-OFFLINE.md).

## 5. Quick start

### 5.1 The demo

This uses the demo protocol (§3), so no external source and no format file are needed. Any free port works; this example uses 5000.

1. **Terminal 1, start the monitor:**
   ```sh
   sirr run demo_with_rule --port 5000
   ```
2. **Terminal 2, send test messages.** Every tenth message breaks a rule:
   ```sh
   sirr send demo_with_rule --port 5000 --invalid 10
   ```
   Terminal 1 shows the fields change, and a warning for each broken rule.
3. **Stop the sender** (Ctrl+C in terminal 2). After 5 seconds without data the monitor shows `NO DATA`.
4. **Quit the monitor** with `q`. It asks whether to keep the session: Enter keeps it, `n` moves it to the trash. The last lines name the session folder and the command that opens it. (`s` starts a new session and keeps the current one; `r` asks, then moves the current one to the trash and starts a new one.)
5. **Look back in the browser:**
   ```sh
   sirr report demo_with_rule
   ```

The [ten-minute demo](docs/USER-GUIDE.md#demo-in-ten-minutes) goes through every part.

### 5.2 Your own protocol

This is an ImHex pattern for a small telemetry message: a header with a count, then that many sensor records. It is the synthetic test pattern [tests/fixtures/imhex/telemetry_message.hexpat](tests/fixtures/imhex/telemetry_message.hexpat). Save it as `telemetry.hexpat`:

```cpp
#pragma endian big

bitfield StatusFlags {
    active : 1;
    priority : 3;
    mode : 4;
};

bitfield SensorFlags {
    valid : 1;
    quality : 2;
    reserved : 5;
};

struct Sensor {
    u16 id;
    u32 timestamp;
    float temperature;
    SensorFlags flags;
};

struct Header {
    char magic[4];
    u8 version;
    u8 sensor_count;
    StatusFlags flags;
};

struct TelemetryMessage {
    Header header;
    Sensor sensors[header.sensor_count];
};

TelemetryMessage message @ 0x00;
```

1. **Add it.** The protocol gets the name of the file (`--name` chooses another one):
   ```sh
   sirr protocol add telemetry.hexpat --port 5005
   ```
   SIRR converts the pattern to `telemetry.ksy`, generates the parser and creates the rules file `telemetry.rules.ini`. It prints the assumptions to check (here: the bit order of the bitfields and the text encoding of `magic`) and the command to start. `--port` only fills in the port of that command.
2. **Monitor port 5005:**
   ```sh
   sirr run telemetry --port 5005
   ```
3. **Without an external source,** send generated messages from a second terminal:
   ```sh
   sirr send telemetry --port 5005
   ```

When the pattern changes, `sirr protocol update telemetry.hexpat` replaces the schema and the parser and keeps the rules and the recordings. When part of a pattern cannot be converted, no parser is made: the command lists the lines and leaves a draft to complete. The supported part of the pattern language: [IMHEX_FEASIBILITY.md](docs/IMHEX_FEASIBILITY.md).

To see what arrives before you have a format, run a port without a protocol: `sirr run --port 5005` records the datagrams and shows them as bytes.

## 6. Rules

Each protocol has a rules file, `protocols/<name>/<name>.rules.ini` in the data folder. `protocol add` creates it with every field listed and commented out. You write the rules; SIRR makes and updates the schemas, parsers and recordings. A value outside a rule gives a warning; the message still counts as decoded.

An example for the telemetry protocol of §5.2:

```ini
[header.version]
expected = 1, 2

[sensors[*].temperature]
min = -40
max = 125

[sensors[*].timestamp]
never_decreases = true
```

- A section is a field path; `[*]` means every element of an array.
- Several rules on one field: give each section a label after `#`, each with its own `when`, as `[status.active #working]` and `[status.active #resting]` in the demo rules file.
- The keys are `expected`, `min`, `max`, `never_decreases` and `when` (the rule applies only while a condition holds).
- `sirr rules edit telemetry` opens the file and checks it at every save. `sirr rules check telemetry` checks it without opening it; `--table` shows the rules as tables.
- The rules file of the demo shows every key: `protocols/demo_with_rule/demo_with_rule.rules.ini`.

## 7. Commands

| Command | What it does |
|---|---|
| `sirr protocol add FILE` | Make a protocol from a `.hexpat` or `.ksy` file |
| `sirr protocol update FILE` | Replace a protocol's schema and parser with a changed file |
| `sirr protocol list` | The protocols, their parsers, rules files and recorded ports |
| `sirr rules edit NAME`, `sirr rules check NAME` | Edit or check a protocol's rules file |
| `sirr run NAME --port N` | Monitor and record protocol NAME on port N |
| `sirr run A B --port N` | Several protocols on one port (§7.1) |
| `sirr run NAME --port N,M` | One protocol on two ports |
| `sirr status` | What listens now: port, protocol, rules file, since when |
| `sirr stop --port N` | End a run that another terminal or VS Code started, as Ctrl+C would (`--saved NAME`, `--all`) |
| `sirr session save --port N` | Start new sessions on a port that listens and keep the old ones (as `s`) |
| `sirr session reset --port N` | The same, and after a question move the ended sessions to the trash (as `r`; `--yes` does not ask) |
| `sirr send NAME --port N` | Send generated messages of NAME to port N (`--rate`, `--count`, `--host`, `--invalid N`) |
| `sirr replay NAME` | Send one of NAME's sessions again, with its timing, to the port it was recorded on |
| `sirr report [NAME]` | Open the recordings in the browser viewer |
| `sirr review NAME` | The anomalies of a session, in the terminal |
| `sirr export NAME --jsonl` | Write a session as JSONL, or as CSV with `--csv --fields A,B`, into `exports/` |
| `sirr open exports` | Open a folder of the data folder (`exports`, `recordings`, `protocols`) in the file manager |
| `sirr --self-test` | Check the installation |

- `--save NAME` on `run` and `send` adds the command line to a saved run or send (`saved/NAME.run`, `saved/NAME.send`); `sirr run --saved NAME` or `sirr send --saved NAME` starts it again.
- Where a session is asked for, a protocol name lists its sessions to choose from; `NAME@PORT` (for example `telemetry@5005`) lists those of one port.
- `sirr --help` lists every command and `sirr COMMAND --help` describes one. All commands and options: [REFERENCE.md#commands](docs/REFERENCE.md#commands).

### 7.1 Several protocols on one port

`sirr run meter status --port 5005` opens the port once and gives each datagram to the protocol that decodes it without an error and to its last byte.

- A protocol with an ID check (`std::assert(field == value, ...)` in its pattern) is preferred. A datagram that passes a protocol's ID check but fails later is a decoding error of that protocol.
- A datagram that two protocols read equally well (both with an ID check, or both without) goes to none of them. It is kept with the unmatched datagrams of the port, in `recordings/port-5005-unmatched/`.
- Before the start, SIRR refuses two protocols that it cannot tell apart.
- The same selection applies to one protocol alone on its port: a datagram that it does not read to its last byte goes to `port-<N>-unmatched`.

Design: D-06 to D-12, D-17 and D-42 in [DECISIONS.md](docs/DECISIONS.md).

### 7.2 VS Code extension

The extension adds SIRR to the VS Code activity bar: what listens, saved runs, sends, recordings and protocols. Sessions open in editor tabs, field charts in the SIRR Field panel, and rules files get problems, hover and completion. Every button does what one `sirr` command does and writes that command line to the Output channel SIRR.

It is not on the marketplace. It is one file, `sirr-<version>.vsix`, on [GitHub Releases](https://github.com/zdlys/sirr/releases) next to the Windows package (to build it: `python tools/build_vsix.py`, into `dist/`, no Node needed). It installs offline:

```sh
code --install-extension sirr-<version>.vsix
```

With the Windows package installed, nothing more is needed. Otherwise set `sirr.python` to the Python that runs SIRR (empty: `python` on Windows, `python3` elsewhere). The versions of the extension and of SIRR must agree in the first two numbers.

[Install](docs/VSCODE-INSTALL.md) · [Usage](vscode/README.md)

## 8. The data folder

SIRR writes only into its data folder (and into the system's temporary folder while it compiles a schema):

- Windows: `%USERPROFILE%\SIRR-Data`
- Linux and macOS: `~/SIRR-Data`
- Another folder: set the environment variable `SIRR_DATA`.

| Path | Contents |
|---|---|
| `protocols/<name>/` | The schema (and the `.hexpat` it came from), the generated parser, the rules files |
| `recordings/<protocol>@<port>/` | The sessions of a protocol on a port; `port-<N>-unmatched/` for the datagrams no protocol reads |
| `exports/` | What `sirr export` writes |
| `saved/` | Saved runs and sends |
| `settings.ini` | Display and recording settings |

No file holds a port: the command gives it. The recording files: [RECORDING_FORMAT.md](docs/RECORDING_FORMAT.md).

## 9. Running the tests

The tests run from a clone, with the development packages (`pip install -e ".[dev]"`, §4.2). The tests that compile schemas need the Kaitai Struct compiler 0.11 and Java; the viewer tests need Chrome, Edge, Brave or Chromium; most tests of the JavaScript of the viewer and the VS Code extension need JavaScriptCore, which only macOS has (a few also run with Node). Without them, those tests are skipped.

The full run, as continuous integration runs it on Ubuntu and Windows:

```sh
pytest -n auto -m "not performance"   # every test except the timing tests, in parallel
pytest -m performance                 # the timing tests, alone
```

The timing tests measure speed against fixed budgets, so they run alone: in parallel with the other tests they compete for the processor and the disk. On a slow or busy computer they can fail without a fault in SIRR. While you work, `pytest -n auto -m "not slow and not performance"` is the quick run. More: [CONTRIBUTING.md](CONTRIBUTING.md#running-the-tests).

## 10. Limitations

- IPv4 unicast UDP only. No filter by source address.
- Datagrams that the operating system drops (a full socket receive buffer) are not counted. Drops inside SIRR are counted.
- Records still in memory are lost if the process is killed (SIGKILL) or the computer loses power. Records counted as written are on disk.
- 64-bit integers larger than 2^53 can lose precision in JSON tools that use floating-point numbers.

Details: [REFERENCE.md#limitations](docs/REFERENCE.md#limitations).

## 11. Documentation

| I want to… | Read |
|---|---|
| Learn to use it step by step | [USER-GUIDE.md](docs/USER-GUIDE.md) |
| Find a short recipe ("how do I…") | [USE-CASES.md](docs/USE-CASES.md) |
| Look up a command, setting or rule | [REFERENCE.md](docs/REFERENCE.md) |
| See the keys of the monitor, VS Code and the viewer | [KEYS.md](docs/KEYS.md) |
| Know which ImHex pattern constructs are converted | [IMHEX_FEASIBILITY.md](docs/IMHEX_FEASIBILITY.md) |
| Read recordings from my own tool | [RECORDING_FORMAT.md](docs/RECORDING_FORMAT.md) |
| Install the VS Code extension offline | [VSCODE-INSTALL.md](docs/VSCODE-INSTALL.md) |
| Understand how it is built and why | [ARCHITECTURE.md](docs/ARCHITECTURE.md), [REQUIREMENTS.md](docs/REQUIREMENTS.md), [DECISIONS.md](docs/DECISIONS.md) |
| Build, test or contribute | [CONTRIBUTING.md](CONTRIBUTING.md) |
| Prepare a release | [DISTRIBUTION_CHECKLIST.md](docs/DISTRIBUTION_CHECKLIST.md), [VIEWER_CHECKLIST.md](docs/VIEWER_CHECKLIST.md) |
| See what changed | [CHANGELOG.md](CHANGELOG.md) |
| Report a security problem | [SECURITY.md](SECURITY.md) |

## License

Copyright (c) 2026 Samet Yildiz.

SIRR is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License, version 3 or (at your option) any later version, as published by the Free Software Foundation. It comes with no warranty. See [LICENSE](LICENSE).

The release packages also contain third-party programs (Python, the Kaitai Struct compiler, a Java runtime and Python packages) under their own licenses: see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
