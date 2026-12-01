"""Start of sirr.exe in the Windows user package.

install.ps1 appends this file (zipped as __main__.py) and the path of the
package's python.exe to a console launcher. It puts the package's Kaitai
compiler and Java runtime first on PATH, so that ``protocol add`` finds them
without anything being installed system-wide, then runs the program.
"""

import os
import sys
from pathlib import Path

root = Path(sys.executable).absolute().parent.parent  # <install>\python\python.exe
tools = root / "tools"
found = [str(path) for path in (tools / "kaitai-struct-compiler" / "bin", tools / "jre" / "bin")
         if path.is_dir()]
if found:
    os.environ["PATH"] = os.pathsep.join([*found, os.environ.get("PATH", "")])
if (tools / "jre").is_dir():
    os.environ["JAVA_HOME"] = str(tools / "jre")

from sirr.cli import main  # noqa: E402

sys.exit(main())
