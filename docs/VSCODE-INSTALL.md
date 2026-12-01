# Installing the SIRR extension for VS Code offline

The extension comes as one file, `sirr-<version>.vsix`, built from this repository
with Python alone (`python tools/build_vsix.py`, D-31 in [DECISIONS.md](DECISIONS.md)).
It is not on the marketplace. No network access, no Node and no administrator rights
are needed on the target computer: VS Code installs the file from disk.

The extension is a thin view over SIRR. It starts `python -m sirr report --serve` with
the Python you name in a setting and shows what that server knows: the runs, the saved
runs and sends, the recordings and the protocols. SIRR must therefore be installed on the
same computer first, with the Windows user package, the offline bundle or `pip install`
(see the [README](../README.md#install)).

## Windows

1. **Install SIRR** if it is not there yet, and note which `python.exe` runs it:

   | How SIRR was installed | Its python.exe |
   | --- | --- |
   | Windows user package (`install.cmd`) | `%LOCALAPPDATA%\Programs\SIRR\python\python.exe` |
   | Offline bundle (`install-windows.cmd`) | `%USERPROFILE%\sirr\.venv\Scripts\python.exe` |
   | A venv of your own | `<venv>\Scripts\python.exe` |

   Check it in a terminal; it must print SIRR's version:

   ```
   "%LOCALAPPDATA%\Programs\SIRR\python\python.exe" -m sirr --version
   ```

2. **Copy `sirr-<version>.vsix`** to the computer (USB drive, network share), for
   example to `%USERPROFILE%\Downloads`.

3. **Install it** in a terminal (Command Prompt or PowerShell):

   ```
   code --install-extension "%USERPROFILE%\Downloads\sirr-<version>.vsix"
   ```

   Or in VS Code: *Extensions* view → `...` menu → *Install from VSIX...* → choose the file.
   To replace an earlier version, add `--force` or just install the new file; VS Code
   replaces the old one. `code --list-extensions --show-versions` shows `sirr.sirr@<version>`.

4. **Tell the extension which Python runs SIRR.** Open *File → Preferences → Settings*,
   search for `sirr`, and set:

   | Setting | Value |
   | --- | --- |
   | `sirr.python` | The full path of the `python.exe` from step 1, for example `C:\Users\you\AppData\Local\Programs\SIRR\python\python.exe`. Empty: the Python of the Windows user package when it is installed (`%LOCALAPPDATA%\Programs\SIRR\python\python.exe`), else `python` on PATH, which is often another Python without SIRR (the error then says `No module named sirr`). |
   | `sirr.dataFolder` | Leave empty for SIRR's default, `%USERPROFILE%\SIRR-Data`. Set it only when SIRR's data (protocols, rules, recordings) is elsewhere; it is the folder `SIRR_DATA` would name. |

   Or write them into `settings.json` (*Preferences: Open User Settings (JSON)*):

   ```json
   {
     "sirr.python": "C:\\Users\\you\\AppData\\Local\\Programs\\SIRR\\python\\python.exe",
     "sirr.dataFolder": ""
   }
   ```

5. **Open the SIRR view**: the SIRR icon in the activity bar on the left. The status bar
   shows `SIRR · nothing listens` once the server has started; *Listen on a port…* in the
   **Monitor** view starts a run. The views are **Protocols**, **Monitor**, **Send** and
   **Recordings**. The User Guide has a walk through them: [Demo in ten
   minutes](USER-GUIDE.md#demo-in-ten-minutes), step 7.

   On the first start Windows asks once whether `python.exe` may communicate on networks.
   Allow it for the network the datagrams come from; otherwise datagrams from other
   computers never arrive.

## macOS and Linux

The steps are the same; the paths differ.

```sh
code --install-extension ~/Downloads/sirr-<version>.vsix
code --list-extensions --show-versions | grep sirr      # sirr.sirr@<version>
```

Settings: `sirr.python` is the venv's `bin/python` (for the offline bundle
`~/sirr/.venv/bin/python`; for a development checkout `<repo>/.venv/bin/python`). Empty
means `python3` on PATH. `sirr.dataFolder` stays empty for the default `~/SIRR-Data`.

To remove the extension: `code --uninstall-extension sirr.sirr`. SIRR itself and its
data folder are not touched.

## How the extension finds SIRR

On activation the extension runs `<sirr.python> -m sirr --version` and compares the
answer with its own version (D-31 rule 4): **the first two numbers must agree**. The
extension 0.21.x works with SIRR 0.21.0, 0.21.1, ..., and with no other SIRR. When they
differ, the extension says which version to install and does nothing else; install the
matching `.vsix` or the matching SIRR, then *Developer: Reload Window*.

With a matching SIRR it starts `<sirr.python> -m sirr report --serve` once per VS Code
window, with `SIRR_DATA` set to `sirr.dataFolder` when that is not empty. The server
listens on 127.0.0.1 only, on a free port, with a token for this run only (D-30); it ends
when the window closes. Every button of the extension stands for one `sirr` command, and
that command line is written to the Output channel **SIRR** (*View → Output*, then choose
*SIRR* in the list on the right), so what you click you can also type in a terminal.

## Troubleshooting

**Status bar `SIRR · not found`; message "SIRR: cannot run ... -m sirr --version".** The
Python in `sirr.python` does not exist or has no SIRR. Run the same command in a terminal:

```
"<sirr.python>" -m sirr --version
```

If it fails, SIRR is not installed in that Python: point `sirr.python` at the Python that
has it (the table above), or install SIRR there. If `sirr.python` is empty, `python` (Windows)
or `python3` (elsewhere) on VS Code's PATH is used; a Python installed from the Microsoft
Store or a venv that is not activated is usually not that one, so give the full path.
After changing the setting, *Developer: Reload Window*.

**Status bar `SIRR · version 0.20.0`; message "SIRR 0.20.0 is installed but this extension
is 0.21.0".** The first two numbers differ. Install
the `.vsix` that came with your SIRR, or update SIRR. The `.vsix` is built from the same
commit as SIRR and carries the same version number.

**Status bar `SIRR · server failed`; message "sirr report --serve ended ... before it
listened".** Read the Output channel **SIRR**: it has the command line that was run and what the server
wrote. Common causes: the data folder in `sirr.dataFolder` does not exist or cannot be
created; a protocol in the data folder does not load (the server says which); an antivirus
program blocks `python.exe` from opening a port on 127.0.0.1. Run the printed command in a
terminal to see the full message, for example:

```
"<sirr.python>" -m sirr report --serve
```

**The views show nothing although runs are listening.** The extension and the `sirr`
command you use in the terminal must use the same data folder: the one in `sirr.dataFolder`
(or `SIRR_DATA`, or the default `SIRR-Data` in the home folder). In the terminal, `sirr`
uses `SIRR_DATA` when it is set, else the default; `sirr open recordings` opens the folder
it uses in the file manager.

**`code` is not recognised.** Open VS Code once and run *Shell Command: Install 'code'
command in PATH* (macOS), or on Windows reinstall VS Code with *Add to PATH* ticked; or use
*Install from VSIX...* in the Extensions view instead of the terminal.
