# SIRR — offline installation

This bundle installs SIRR without network access on Linux, WSL or Windows (x86-64).

| Content | Purpose |
| --- | --- |
| `project/` | The application: source, demo schemas, scripts, tests, documentation |
| `wheels/` | The application and all its Python dependencies (pure Python, plus PyYAML for Python 3.11–3.14 on Linux and Windows) |
| `tools/` | Kaitai Struct compiler and Java runtimes for Linux and Windows (only if bundled) |
| `install-linux.sh` | Installer for Linux and WSL |
| `install-windows.cmd`, `install-windows.ps1` | Installer for Windows |

The bundle contains only files committed to the project repository. Your protocols, rules and recordings are not part of it: they live in the data folder (see below) and are never included.

This bundle is for developing the program on an offline machine (source, tests, scripts). To only *use* the program on Windows, the user package `sirr-<version>-windows-x64.zip` is simpler: it needs no Python.

## Requirements on the target machine

- Python 3.11 to 3.14 (64-bit). On Linux/WSL `python3`; on Windows the `py` launcher or `python`. The installer uses the newest Python it finds; if that is newer than 3.14 it stops and says how to choose another: `install-windows.cmd -Test -Python C:\path\to\python.exe` (`py -0p` lists the installed ones), or `PYTHON=/usr/bin/python3.12 bash install-linux.sh` on Linux.
  The `python3-venv` package is not needed.
- About 400 MB of disk space.
- Nothing else: the Kaitai compiler and Java come with the bundle.

## Installation on WSL or Linux

Copy the archive from the USB drive into the Linux file system (installing under `/mnt/c/...` works, but is much slower):

```sh
cp /mnt/d/sirr-offline-*.zip ~/      # adjust the USB drive letter
cd ~
python3 -m zipfile -e sirr-offline-*.zip .
bash sirr-offline-*/install-linux.sh --test
```

This installs into `~/sirr` (another directory can be given as an argument; it must not exist yet) and runs the test suite. Start the monitor:

```sh
source ~/sirr/.venv/bin/activate
cd ~/sirr
sirr run demo --port 5000
```

## Installation on Windows

Extract the archive (Explorer: *Extract All*), then in the extracted folder run, from Command Prompt or PowerShell:

```bat
install-windows.cmd -Test
```

This installs into `%USERPROFILE%\sirr` (choose another directory with `-Target D:\sirr`; an earlier installation of this script there is removed first, any other existing folder is refused) and runs the test suite. Start the monitor in Command Prompt:

```bat
"%USERPROFILE%\sirr\.venv\Scripts\activate.bat"
cd /d "%USERPROFILE%\sirr"
sirr run demo --port 5000
```

or in PowerShell:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
& "$env:USERPROFILE\sirr\.venv\Scripts\Activate.ps1"
cd "$env:USERPROFILE\sirr"
sirr run demo --port 5000
```

Use Windows Terminal or a current Windows 10/11 console for the full-screen monitor. If the full-screen display misbehaves, redirect the output (`sirr run demo --port 5000 > status.log`); the monitor then writes plain status lines instead.

## The data folder

All commands work on one data folder, created with two demo protocols on first use: `~/SIRR-Data` on Linux/WSL, `%USERPROFILE%\SIRR-Data` on Windows (or the folder named by `SIRR_DATA`). It holds `protocols/` (each protocol with its rules), `settings.ini`, `recordings/`, `exports/` and `saved/`, and is separate from the installation directory. A data folder of 0.18 or before (with `configs/` and `rules/`) is moved to this layout once by `sirr migrate` (`sirr migrate --dry-run` shows the changes first); until then every command stops and says so.

## Trying it without a protocol of your own

`sirr run demo_with_rule --port 5000` listens on UDP port 5000 (the command gives the port). In a second terminal (activate the environment and change to the installation directory first), send demo messages, every tenth one breaking a rule:

```sh
sirr send demo_with_rule --port 5000 --invalid 10
```

`docs/USER-GUIDE.md` has a demo in ten minutes that uses every part.

## Using your protocol

With the environment activated:

```sh
sirr protocol add alpha.hexpat                 # or alpha.ksy; converts, compiles, creates protocols/alpha/ with the rules template alpha.rules.ini
sirr rules edit alpha                          # optional: switch on expected-value rules
sirr run alpha --port 5005                     # the command gives the port
```

A `.hexpat` is converted to `.ksy` in the background; if it cannot be converted completely, the command lists the unsupported lines and leaves a draft in `protocols/alpha/draft/` to complete and add. To try the result without a device: `sirr send alpha --port 5005 --invalid 10 --truncate 25`. Recordings: `sirr report alpha`. See `docs/USER-GUIDE.md` in the installation directory for everything else.

## Receiving datagrams from other machines

- **Windows firewall.** On the first start, Windows asks whether `python.exe` may communicate on networks; allow it for the network the datagrams come from. Without that, datagrams from other machines are blocked.
- **WSL 2.** By default WSL 2 sits behind a NAT: datagrams sent from other machines to the Windows host do not reach a monitor running inside WSL (Windows port forwarding with `netsh interface portproxy` only supports TCP). Either run the Windows installation for that case, or, on Windows 11 22H2 or newer, enable mirrored networking by adding the following to `%USERPROFILE%\.wslconfig`, then running `wsl --shutdown`:

  ```ini
  [wsl2]
  networkingMode=mirrored
  ```

  Mirrored networking also puts WSL behind the Hyper-V firewall, which blocks inbound datagrams by default. Allow the monitor's port (here 5005) in an administrator PowerShell:

  ```powershell
  New-NetFirewallHyperVRule -Name Sirr -DisplayName "SIRR" -Direction Inbound -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -Protocol UDP -LocalPorts 5005
  ```

  Check with the synthetic sender from another machine (`python scripts/udp_test_sender.py --host <monitor address>`). Datagrams sent from within the same WSL instance always arrive.

## Updating and removing

An installation directory is never overwritten: install the new bundle into a new directory and delete the old one. Before deleting it, close VS Code and stop what still runs from it (runs, sends and replays that VS Code started keep running after it closes): `sirr status` lists the runs, `sirr stop --all` stops them. Protocols, rules, settings and recordings are in the data folder, so nothing has to be copied over.

From versions before 0.7: those kept everything in the installation directory. Add your schemas again with `sirr protocol add schemas/<name>.ksy` (this creates the protocol and a rules template; copy your old rules into `protocols/<name>/<name>.rules.ini`; the port is given by `sirr run <name> --port N`). Sessions recorded before 0.7 cannot be read by 0.7 (export them with the old version first if needed).

To remove an installation, delete its directory; delete the data folder too if its recordings are no longer needed.
