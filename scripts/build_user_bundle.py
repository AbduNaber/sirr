"""Build the Windows user package: everything needed to run SIRR, nothing to install first.

Usage:
    python scripts/build_user_bundle.py [--output dist] [--ref HEAD]

Needs network access on the build machine only. Creates
``<output>/sirr-<version>-windows-x64/`` and a .zip of it::

    install.cmd, install.ps1   install or update for the current user (no administrator rights)
    USER-GUIDE.md, CHANGELOG.md, VERSION
    LICENSE, THIRD-PARTY-NOTICES.md, licenses/   SIRR's license and those of the parts below
    app/python/     the embeddable Python for Windows (x86-64), its search path
                    extended to app/lib
    app/lib/        the program and its dependencies, installed for that Python
    app/tools/      the Kaitai Struct compiler and a Java runtime, for `protocol add`
    app/launcher/   pip's console launcher (t64.exe) and launcher.zip, from
                    which install.ps1 makes bin/sirr.exe

Python is pinned to one release; the compiler and the Java runtime are taken
from their publishers' release information. Every download is checked against
its publisher's SHA-256 checksum.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_offline_bundle import (  # noqa: E402
    JAVA_ASSETS,
    JAVA_FEATURE_VERSION,
    KAITAI_RELEASE,
    KAITAI_VERSION,
    ROOT,
    _archive_path,
    _copy_licenses,
    _download,
    _export_project,
    _fetch_json,
    _version,
    _zip,
)

PACKAGING = ROOT / "packaging" / "user"
# The embeddable package of python.org, with the checksum python.org publishes for it
# (https://www.python.org/api/v2/downloads/release_file/?release=...).
PYTHON_VERSION = "3.14.10"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-embed-amd64.zip"
PYTHON_SHA256 = "90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159"
PYTHON_TAG = "cp" + "".join(PYTHON_VERSION.split(".")[:2])  # cp314
LIB_PATH_ENTRY = "..\\lib"


def _crlf(text: str) -> bytes:
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


def _extract_single_folder(archive: Path, destination: Path) -> None:
    """Extract a zip whose files are in one top folder, as ``destination``."""
    with tempfile.TemporaryDirectory() as temporary, zipfile.ZipFile(archive) as zip_file:
        zip_file.extractall(temporary)
        (top,) = Path(temporary).iterdir()
        shutil.move(str(top), destination)


def install_python(app: Path, archive: Path) -> None:
    """The embeddable Python in ``app/python``, searching ``app/lib`` for packages."""
    python = app / "python"
    with zipfile.ZipFile(archive) as zip_file:
        zip_file.extractall(python)
    (pth,) = python.glob("python3*._pth")
    lines = pth.read_text(encoding="utf-8").splitlines()
    if LIB_PATH_ENTRY not in lines:
        lines.insert(lines.index(".") + 1 if "." in lines else len(lines), LIB_PATH_ENTRY)
    pth.write_bytes(_crlf("\n".join(lines) + "\n"))


def install_packages(app: Path, project: Path) -> None:
    """The program and its dependencies as installed for the package's Python on Windows."""
    lib = app / "lib"
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "project"
        shutil.copytree(project, source)
        wheels = Path(temporary) / "wheels"
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps",
                        "--wheel-dir", str(wheels), str(source)], check=True)
        (wheel,) = wheels.glob("*.whl")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", str(lib),
                        "--platform", "win_amd64", "--python-version", PYTHON_VERSION,
                        "--implementation", "cp", "--abi", PYTHON_TAG, "--only-binary=:all:",
                        "--no-compile", str(wheel)], check=True)
    shutil.rmtree(lib / "bin", ignore_errors=True)  # launchers for the build machine


def install_tools(app: Path, downloads: Path) -> None:
    tools = app / "tools"
    tools.mkdir()
    release = _fetch_json(KAITAI_RELEASE)
    asset = next(a for a in release["assets"]  # type: ignore[index]
                 if a["name"] == f"kaitai-struct-compiler-{KAITAI_VERSION}.zip")
    compiler = downloads / asset["name"]
    _download(asset["browser_download_url"], compiler, asset["digest"].removeprefix("sha256:"))
    _extract_single_folder(compiler, tools / "kaitai-struct-compiler")
    url = JAVA_ASSETS.format(version=JAVA_FEATURE_VERSION, os="windows")
    package = _fetch_json(url)[0]["binary"]["package"]  # type: ignore[index]
    java = downloads / package["name"]
    _download(package["link"], java, package["checksum"])
    _extract_single_folder(java, tools / "jre")


def install_launcher(app: Path) -> None:
    import pip

    launcher = app / "launcher"
    launcher.mkdir()
    shutil.copyfile(Path(pip.__file__).parent / "_vendor" / "distlib" / "t64.exe", launcher / "t64.exe")
    with zipfile.ZipFile(launcher / "launcher.zip", "w", zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.write(PACKAGING / "launcher_main.py", "__main__.py")


def add_documents(bundle: Path, project: Path) -> None:
    shutil.copyfile(PACKAGING / "install.ps1", bundle / "install.ps1")
    (bundle / "install.cmd").write_bytes(_crlf((PACKAGING / "install.cmd").read_text()))
    for name, source in (("USER-GUIDE.md", project / "docs" / "USER-GUIDE.md"),
                         ("CHANGELOG.md", project / "CHANGELOG.md")):
        if source.exists():
            shutil.copyfile(source, bundle / name)
    (bundle / "VERSION").write_text(_version() + "\n", encoding="utf-8")
    _copy_licenses(bundle, project)
    compiler = bundle / "app" / "tools" / "kaitai-struct-compiler"
    if compiler.is_dir():  # its release archive has no license file of its own
        shutil.copyfile(bundle / "licenses" / "kaitai-struct-compiler-GPL-3.0.txt", compiler / "LICENSE")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Windows user package.")
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="output directory")
    parser.add_argument("--ref", default="HEAD", help="git commit to package (default: %(default)s)")
    args = parser.parse_args(argv)

    bundle = args.output / f"sirr-{_version()}-windows-x64"
    if bundle.exists() or _archive_path(bundle).exists():
        raise SystemExit(f"{bundle} or its .zip already exists; remove it first")
    status = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"],
                            check=True, capture_output=True, text=True).stdout
    if status.strip() and args.ref == "HEAD":
        print("warning: uncommitted changes are not included; the package contains HEAD only")

    app = bundle / "app"
    app.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as temporary:
        project, downloads = Path(temporary) / "project", Path(temporary) / "downloads"
        downloads.mkdir()
        print(f"Exporting the project ({args.ref})...")
        _export_project(project, args.ref)
        print(f"Python {PYTHON_VERSION}...")
        _download(PYTHON_URL, downloads / Path(PYTHON_URL).name, PYTHON_SHA256)
        install_python(app, downloads / Path(PYTHON_URL).name)
        print("Packages...")
        install_packages(app, project)
        print("Compiler and Java runtime...")
        install_tools(app, downloads)
        install_launcher(app)
        add_documents(bundle, project)
    archive = _zip(bundle)
    print(f"\nPackage: {bundle}")
    print(f"Archive: {archive} ({archive.stat().st_size / 1e6:.0f} MB)")
    for path in sorted((app / "lib").iterdir()):
        if path.name.endswith(".dist-info"):
            print(f"  lib/{path.name.removesuffix('.dist-info')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
