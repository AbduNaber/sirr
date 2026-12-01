"""Build a bundle for installing the monitor on an offline Linux, WSL or Windows machine.

Usage:
    python scripts/build_offline_bundle.py [--output dist] [--ref HEAD] [--no-java] [--no-compiler]

Needs network access on the build machine only. Creates
``<output>/sirr-offline-<version>/`` and a .zip of it containing:

- ``project/``: the committed files of HEAD, or of ``--ref`` (``git archive``).
  Ignored files, such as the active schema, drafts and recordings, are never
  included.
- ``wheels/``: the project and all runtime and test dependencies as pure
  Python wheels, plus pip; PyYAML, which has compiled parts, for Python 3.11
  to 3.14 on Windows and Linux (x86-64).
- ``tools/``: the Kaitai Struct compiler and Temurin Java runtimes for Linux
  and Windows on x86-64, verified against the publishers' SHA-256 checksums.
- ``install-linux.sh``, ``install-windows.cmd``/``.ps1`` and ``README-OFFLINE.md``.
- ``LICENSE``, ``THIRD-PARTY-NOTICES.md`` and ``licenses/``: SIRR's license and those
  of the bundled programs.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
import zipfile
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging" / "offline"
KAITAI_VERSION = "0.11"
KAITAI_RELEASE = f"https://api.github.com/repos/kaitai-io/kaitai_struct_compiler/releases/tags/{KAITAI_VERSION}"
JAVA_FEATURE_VERSION = 21
JAVA_ASSETS = (
    "https://api.adoptium.net/v3/assets/latest/{version}/hotspot"
    "?architecture=x64&image_type=jre&os={os}&vendor=eclipse"
)
MINIMUM_PYTHON = "3.11"
# Test dependency only needed on Windows; pip evaluates platform markers for the build machine.
EXTRA_REQUIREMENTS = ("colorama", "pip")
# Dependencies without pure Python wheels, bundled for these Pythons and platforms.
COMPILED_PACKAGES = ("pyyaml",)
# At the top of every package (THIRD-PARTY-NOTICES.md lists what each package contains).
LICENSE_FILES = ("LICENSE", "THIRD-PARTY-NOTICES.md")
COMPILED_PYTHONS = ("3.11", "3.12", "3.13", "3.14")
COMPILED_PLATFORMS = ("win_amd64", "manylinux_2_17_x86_64")


def _is_compiled(requirement: str) -> bool:
    """True for a requirement or wheel file name of a package in COMPILED_PACKAGES."""
    name = re.split(r"[<>=!~;\[ -]", requirement, maxsplit=1)[0]
    return name.lower().replace("_", "-") in COMPILED_PACKAGES


def _version() -> str:
    text = (ROOT / "src" / "sirr" / "__init__.py").read_text()
    match = re.search(r'__version__ = "([^"]+)"', text)
    assert match, "version not found"
    return match.group(1)


def _requirements() -> list[str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    return [*project["dependencies"], *project["optional-dependencies"]["dev"], *EXTRA_REQUIREMENTS]


def _fetch_json(url: str) -> object:
    request = urllib.request.Request(url, headers={"User-Agent": "sirr-bundle"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def _download(url: str, target: Path, sha256: str) -> None:
    print(f"  downloading {target.name}")
    request = urllib.request.Request(url, headers={"User-Agent": "sirr-bundle"})
    digest = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=300) as response, target.open("wb") as file:
        while chunk := response.read(1 << 20):
            digest.update(chunk)
            file.write(chunk)
    if digest.hexdigest() != sha256.lower():
        target.unlink()
        raise SystemExit(f"checksum mismatch for {url}")


def _run(*command: str) -> None:
    subprocess.run(command, check=True)


def _export_project(destination: Path, ref: str) -> None:
    archive = subprocess.run(
        ["git", "-C", str(ROOT), "archive", "--format=tar", ref],
        check=True, capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(destination, filter="data")


def _collect_wheels(destination: Path, project: Path) -> None:
    destination.mkdir()
    # Built from a copy of the exported project, so that the wheel matches project/
    # exactly while build artifacts stay out of it.
    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "project"
        shutil.copytree(project, source)
        _run(sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps", "--wheel-dir",
             str(destination), str(source))
    pure = [r for r in _requirements() if not _is_compiled(r)]
    _run(sys.executable, "-m", "pip", "download", "--quiet", "--dest", str(destination),
         "--only-binary=:all:", "--python-version", MINIMUM_PYTHON, "--implementation", "py",
         "--abi", "none", "--platform", "any", *pure)
    # Packages with compiled parts: one wheel per Python version and platform, pip on
    # the target machine picks the one that fits.
    for requirement in (r for r in _requirements() if _is_compiled(r)):
        for version in COMPILED_PYTHONS:
            for platform in COMPILED_PLATFORMS:
                _run(sys.executable, "-m", "pip", "download", "--quiet", "--dest", str(destination),
                     "--no-deps", "--only-binary=:all:", "--python-version", version,
                     "--implementation", "cp", "--platform", platform, requirement)
    impure = [path.name for path in destination.iterdir()
              if not path.name.endswith("-none-any.whl") and not _is_compiled(path.name)]
    if impure:
        raise SystemExit(f"platform-specific packages cannot be bundled: {impure}")


def _download_tools(destination: Path, java: bool) -> None:
    destination.mkdir()
    release = _fetch_json(KAITAI_RELEASE)
    asset = next(  # type: ignore[union-attr]
        a for a in release["assets"]  # type: ignore[index]
        if a["name"] == f"kaitai-struct-compiler-{KAITAI_VERSION}.zip"
    )
    _download(asset["browser_download_url"], destination / asset["name"],
              asset["digest"].removeprefix("sha256:"))
    if java:
        for os_name in ("linux", "windows"):
            url = JAVA_ASSETS.format(version=JAVA_FEATURE_VERSION, os=os_name)
            package = _fetch_json(url)[0]["binary"]["package"]  # type: ignore[index]
            _download(package["link"], destination / package["name"], package["checksum"])


def _copy_installers(bundle: Path) -> None:
    for source in PACKAGING.iterdir():
        target = bundle / source.name
        if source.suffix == ".cmd":
            # Command Prompt expects Windows line endings.
            target.write_bytes(source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        else:
            shutil.copyfile(source, target)
        if source.suffix == ".sh":
            target.chmod(0o755)


def _copy_licenses(bundle: Path, project: Path) -> None:
    """SIRR's license, the third-party notices and the third-party license texts, at the
    top of a package: it contains other programs, which keep their own licenses."""
    for name in LICENSE_FILES:
        shutil.copyfile(project / name, bundle / name)
    shutil.copytree(project / "packaging" / "licenses", bundle / "licenses")


def _archive_path(bundle: Path) -> Path:
    # Not with_suffix(): the version's last dot would be taken for a suffix.
    return bundle.parent / f"{bundle.name}.zip"


def _zip(bundle: Path) -> Path:
    archive = _archive_path(bundle)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for path in sorted(bundle.rglob("*")):
            # from_file keeps the Unix permissions, so install-linux.sh stays executable.
            info = zipfile.ZipInfo.from_file(path, f"{bundle.name}/{path.relative_to(bundle).as_posix()}")
            if path.is_dir():
                zip_file.writestr(info, b"")
            else:
                info.compress_type = zipfile.ZIP_DEFLATED
                zip_file.writestr(info, path.read_bytes())
    return archive


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build an offline installation bundle.")
    parser.add_argument("--output", type=Path, default=ROOT / "dist", help="output directory")
    parser.add_argument("--ref", default="HEAD", help="git commit to bundle (default: %(default)s)")
    parser.add_argument("--no-java", action="store_true", help="do not bundle Java runtimes")
    parser.add_argument("--no-compiler", action="store_true",
                        help="do not bundle the Kaitai Struct compiler (implies --no-java)")
    args = parser.parse_args(argv)

    bundle = args.output / f"sirr-offline-{_version()}"
    if bundle.exists() or _archive_path(bundle).exists():
        raise SystemExit(f"{bundle} or its .zip already exists; remove it first")
    status = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain"],
                            check=True, capture_output=True, text=True).stdout
    if status.strip() and args.ref == "HEAD":
        print("warning: uncommitted changes are not included; the bundle contains HEAD only")

    bundle.mkdir(parents=True)
    print(f"Exporting the project ({args.ref})...")
    _export_project(bundle / "project", args.ref)
    print("Collecting wheels...")
    _collect_wheels(bundle / "wheels", bundle / "project")
    if not args.no_compiler:
        print("Downloading tools...")
        _download_tools(bundle / "tools", java=not args.no_java)
    _copy_installers(bundle)
    _copy_licenses(bundle, bundle / "project")
    archive = _zip(bundle)

    print(f"\nBundle:  {bundle}")
    print(f"Archive: {archive} ({archive.stat().st_size / 1e6:.0f} MB)")
    for path in sorted((bundle / "wheels").iterdir()):
        print(f"  wheels/{path.name}")
    if (bundle / "tools").exists():
        for path in sorted((bundle / "tools").iterdir()):
            print(f"  tools/{path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
