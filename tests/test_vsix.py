"""``tools/build_vsix.py`` (docs/DECISIONS.md, D-31 rule 3): the ``.vsix`` built with Python.

The package is a zip with ``extension.vsixmanifest``, ``[Content_Types].xml`` and
``extension/``; its version, and the version in ``extension/package.json``, are SIRR's."""
from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from sirr import __version__

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))

import build_vsix  # noqa: E402

VSX = "{http://schemas.microsoft.com/developer/vsx-schema/2011}"


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """A copy of ``vscode/`` (so the repository's ``package.json`` is left alone) and
    the ``.vsix`` built from it into a temporary folder."""
    root = tmp_path_factory.mktemp("vsix")
    source = root / "vscode"
    shutil.copytree(REPO / "vscode", source)
    shutil.copyfile(REPO / "LICENSE", root / "LICENSE")  # beside vscode/, as in the repository
    (source / "TESTING.md").write_text("dev notes\n", encoding="utf-8")
    (source / ".vscodeignore").write_text("\n", encoding="utf-8")
    return source, build_vsix.build_vsix(root / "dist", source)


def test_file_name_is_sirr_dash_version(built: tuple[Path, Path]) -> None:
    _, vsix = built
    assert vsix.name == f"sirr-{__version__}.vsix"
    assert vsix.is_file()


def test_zip_has_the_three_parts_and_nothing_else_at_the_top(built: tuple[Path, Path]) -> None:
    _, vsix = built
    with zipfile.ZipFile(vsix) as zip_file:
        names = zip_file.namelist()
    assert "extension.vsixmanifest" in names
    assert "[Content_Types].xml" in names
    assert "extension/package.json" in names
    assert "extension/extension.js" in names
    outside = [name for name in names if not name.startswith("extension/")]
    assert sorted(outside) == ["[Content_Types].xml", "extension.vsixmanifest"]


def test_development_files_stay_out(built: tuple[Path, Path]) -> None:
    _, vsix = built
    with zipfile.ZipFile(vsix) as zip_file:
        names = zip_file.namelist()
    assert "extension/TESTING.md" not in names
    assert not any(name.startswith("extension/test-harness/") for name in names)
    assert "extension/src/forms.js" in names
    assert not any("/." in name for name in names)
    assert "extension/README.md" in names
    assert "extension/CHANGELOG.md" in names
    assert "extension/media/sirr.svg" in names
    assert "extension/media/logo.png" in names and "extension/media/logo.svg" in names  # the logo (the extension's icon)
    assert any(name.startswith("extension/src/") for name in names)


def test_languages_and_icons_are_packed(built: tuple[Path, Path]) -> None:
    """The grammars, the language configurations and SIRR's own icons, and every
    file the manifest's languages and grammars name, are in the package."""
    _, vsix = built
    with zipfile.ZipFile(vsix) as zip_file:
        names = set(zip_file.namelist())
    for folder, suffix in (("syntaxes", ".json"), ("media/icons", ".svg")):
        files = sorted((REPO / "vscode" / folder).glob(f"*{suffix}"))
        assert files
        for path in files:
            assert f"extension/{folder}/{path.name}" in names
    assert "extension/src/icons.js" in names
    manifest = json.loads((REPO / "vscode" / "package.json").read_text(encoding="utf-8"))["contributes"]
    named = [row["configuration"] for row in manifest["languages"]] + [row["path"] for row in manifest["grammars"]]
    named += [path for row in manifest["languages"] for path in row["icon"].values()]
    for path in named:
        assert "extension/" + path.removeprefix("./") in names, path
    # the old tab icons are gone
    assert "extension/media/live.svg" not in names and "extension/media/session.svg" not in names


def test_manifest_version_and_identity_are_sirrs(built: tuple[Path, Path]) -> None:
    _, vsix = built
    with zipfile.ZipFile(vsix) as zip_file:
        root = ElementTree.fromstring(zip_file.read("extension.vsixmanifest"))
    identity = root.find(f"{VSX}Metadata/{VSX}Identity")
    assert identity is not None
    assert identity.get("Id") == "sirr"
    assert identity.get("Publisher") == "sirr"
    assert identity.get("Version") == __version__
    engine = root.find(f"{VSX}Metadata/{VSX}Properties/{VSX}Property[@Id='Microsoft.VisualStudio.Code.Engine']")
    assert engine is not None
    assert engine.get("Value") == json.loads((REPO / "vscode" / "package.json").read_text(encoding="utf-8"))["engines"]["vscode"]
    assert root.find(f"{VSX}Installation/{VSX}InstallationTarget").get("Id") == "Microsoft.VisualStudio.Code"
    assets = {asset.get("Type"): asset.get("Path") for asset in root.iter(f"{VSX}Asset")}
    assert assets["Microsoft.VisualStudio.Code.Manifest"] == "extension/package.json"
    assert assets["Microsoft.VisualStudio.Services.Content.Details"] == "extension/README.md"
    assert assets["Microsoft.VisualStudio.Services.Content.Changelog"] == "extension/CHANGELOG.md"
    # the extension's icon is the logo's PNG (VS Code takes a PNG there); the views keep the monochrome sirr.svg
    assert assets["Microsoft.VisualStudio.Services.Icons.Default"] == "extension/media/logo.png"
    icon = root.find(f"{VSX}Metadata/{VSX}Icon")
    assert icon is not None and icon.text == "extension/media/logo.png"


def test_packed_package_json_has_sirrs_version(built: tuple[Path, Path]) -> None:
    source, vsix = built
    with zipfile.ZipFile(vsix) as zip_file:
        packed = json.loads(zip_file.read("extension/package.json"))
    assert packed["version"] == __version__
    # The source copy was updated too, and only in that one value.
    assert json.loads((source / "package.json").read_text(encoding="utf-8"))["version"] == __version__


def test_content_types_cover_every_extension_in_the_zip(built: tuple[Path, Path]) -> None:
    _, vsix = built
    with zipfile.ZipFile(vsix) as zip_file:
        names = zip_file.namelist()
        root = ElementTree.fromstring(zip_file.read("[Content_Types].xml"))
    declared = {default.get("Extension") for default in root}
    used = {Path(name).suffix.lower() for name in names if Path(name).suffix and name != "[Content_Types].xml"}
    assert used <= declared
    assert ".json" in declared and ".vsixmanifest" in declared


def test_set_package_version_changes_only_the_version(tmp_path: Path) -> None:
    package_json = tmp_path / "package.json"
    package_json.write_text('{\n  "name": "sirr",\n  "version": "0.1.0",\n  "engines": { "vscode": "^1.90.0" }\n}\n', encoding="utf-8")
    assert build_vsix.set_package_version(package_json, "9.8.7") is True
    assert package_json.read_text(encoding="utf-8") == '{\n  "name": "sirr",\n  "version": "9.8.7",\n  "engines": { "vscode": "^1.90.0" }\n}\n'
    assert build_vsix.set_package_version(package_json, "9.8.7") is False


def test_read_version_agrees_with_the_package() -> None:
    assert build_vsix.read_version() == __version__


def test_the_engine_is_the_lowest_vscode_with_every_feature() -> None:
    """D-42 point 3: the requirement is the lowest VS Code with every feature, not one computer's
    version (0.28.0 and 0.28.1 asked for ^1.140.0,
    which older VS Code versions refused). The newest API
    the extension needs is the secondary side bar (1.106), which extension.js checks too."""
    engine = json.loads((REPO / "vscode" / "package.json").read_text(encoding="utf-8"))["engines"]["vscode"]
    assert engine == "^1.106.0"
    extension = (REPO / "vscode" / "extension.js").read_text(encoding="utf-8")
    assert "const SECONDARY_SIDEBAR_SINCE = [1, 106];" in extension


def test_the_repository_license_is_packed(built: tuple[Path, Path]) -> None:
    """The extension carries SIRR's license (GPL-3.0-or-later) and names it in its manifest."""
    _, vsix = built
    with zipfile.ZipFile(vsix) as zip_file:
        assert zip_file.read("extension/LICENSE") == (REPO / "LICENSE").read_bytes()
        manifest = zip_file.read("extension.vsixmanifest").decode("utf-8")
        package = json.loads(zip_file.read("extension/package.json"))
    assert "<License>extension/LICENSE</License>" in manifest
    assert package["license"] == "GPL-3.0-or-later"
