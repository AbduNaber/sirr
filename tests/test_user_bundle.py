"""The Windows user package: the parts scripts/build_user_bundle.py makes without downloading."""

from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
import zipfile
from pathlib import Path

import pytest

from conftest import PROJECT_ROOT, subprocess_env

sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
import build_offline_bundle  # noqa: E402
import build_user_bundle  # noqa: E402

# pip's Windows console launcher, which the package copies; some Linux distributions remove
# it from their pip.
LAUNCHER = Path(__import__("pip").__file__).parent / "_vendor" / "distlib" / "t64.exe"
needs_launcher = pytest.mark.skipif(not LAUNCHER.exists(), reason="this pip has no t64.exe")

DEFAULT_PTH = "python314.zip\r\n.\r\n\r\n# Uncomment to run site.main() automatically\r\n#import site\r\n"


def test_python_searches_the_package_folder(tmp_path: Path) -> None:
    archive = tmp_path / "embed.zip"
    with zipfile.ZipFile(archive, "w") as zip_file:
        zip_file.writestr("python314._pth", DEFAULT_PTH)
        zip_file.writestr("python.exe", b"MZ")
    app = tmp_path / "app"
    build_user_bundle.install_python(app, archive)
    text = (app / "python" / "python314._pth").read_bytes()
    assert text == b"python314.zip\r\n.\r\n..\\lib\r\n\r\n# Uncomment to run site.main() automatically\r\n#import site\r\n"
    assert (app / "python" / "python.exe").read_bytes() == b"MZ"


@needs_launcher
def test_launcher_and_documents(tmp_path: Path) -> None:
    app = tmp_path / "bundle" / "app"
    app.mkdir(parents=True)
    build_user_bundle.install_launcher(app)
    assert (app / "launcher" / "t64.exe").read_bytes()[:2] == b"MZ"
    with zipfile.ZipFile(app / "launcher" / "launcher.zip") as zip_file:
        assert zip_file.namelist() == ["__main__.py"]
    project = tmp_path / "project"
    (project / "docs").mkdir(parents=True)
    (project / "docs" / "USER-GUIDE.md").write_text("# Guide\n")
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md", "packaging/licenses/kaitai-struct-compiler-GPL-3.0.txt"):
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(f"{name}\n")
    (app / "tools" / "kaitai-struct-compiler").mkdir(parents=True)
    build_user_bundle.add_documents(tmp_path / "bundle", project)
    bundle = tmp_path / "bundle"
    assert (bundle / "LICENSE").read_text() == "LICENSE\n"
    assert (bundle / "THIRD-PARTY-NOTICES.md").read_text() == "THIRD-PARTY-NOTICES.md\n"
    assert (bundle / "licenses" / "kaitai-struct-compiler-GPL-3.0.txt").exists()
    assert (app / "tools" / "kaitai-struct-compiler" / "LICENSE").read_text() == \
        "packaging/licenses/kaitai-struct-compiler-GPL-3.0.txt\n"
    assert b"\r\n" in (bundle / "install.cmd").read_bytes()
    assert (bundle / "USER-GUIDE.md").read_text() == "# Guide\n"
    assert not (bundle / "CHANGELOG.md").exists()
    assert (bundle / "VERSION").read_text().strip() == build_offline_bundle._version()


@needs_launcher
@pytest.mark.skipif(sys.platform == "win32", reason="uses a symbolic link to the interpreter")
def test_launcher_puts_the_package_tools_on_path(tmp_path: Path) -> None:
    root = tmp_path / "SIRR"
    (root / "python").mkdir(parents=True)
    os.symlink(sys.executable, root / "python" / "python")
    compiler_bin = root / "tools" / "kaitai-struct-compiler" / "bin"
    compiler_bin.mkdir(parents=True)
    compiler = compiler_bin / "kaitai-struct-compiler"
    compiler.write_text("#!/bin/sh\necho \"java home: $JAVA_HOME\" >&2\nexit 3\n")
    compiler.chmod(0o755)
    (root / "tools" / "jre" / "bin").mkdir(parents=True)
    build_user_bundle.install_launcher(root)
    env = subprocess_env()
    env["PATH"] = "/usr/bin:/bin"
    # The link points to the base interpreter, outside this virtual environment.
    env["PYTHONPATH"] += os.pathsep + sysconfig.get_paths()["purelib"]
    result = subprocess.run([str(root / "python" / "python"), str(root / "launcher" / "launcher.zip"),
                             "--self-test"], capture_output=True, text=True, env=env, timeout=120,
                            check=False)
    line = next(line for line in result.stdout.splitlines() if "compiler" in line)
    assert "FAIL" in line and str(compiler) in line
    assert f"java home: {root / 'tools' / 'jre'}" in line


def test_offline_bundle_knows_compiled_packages() -> None:
    assert build_offline_bundle._is_compiled("PyYAML>=6.0")
    assert build_offline_bundle._is_compiled("pyyaml-6.0.3-cp314-cp314-win_amd64.whl")
    assert not build_offline_bundle._is_compiled("rich>=13.7")


def test_the_offline_bundle_carries_the_licenses(tmp_path: Path) -> None:
    """Every package has SIRR's license, the notices and the bundled programs' license texts."""
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    build_offline_bundle._copy_licenses(bundle, PROJECT_ROOT)
    assert (bundle / "LICENSE").read_text(encoding="utf-8").lstrip().startswith("GNU GENERAL PUBLIC LICENSE")
    assert "Kaitai Struct compiler" in (bundle / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    assert "GNU GENERAL PUBLIC LICENSE" in (
        bundle / "licenses" / "kaitai-struct-compiler-GPL-3.0.txt").read_text(encoding="utf-8")
