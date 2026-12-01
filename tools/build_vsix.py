"""Build the VS Code extension package ``dist/sirr-<version>.vsix`` with Python alone.

Usage:
    python tools/build_vsix.py [--out DIR]

No Node, no ``vsce`` (docs/DECISIONS.md, D-31 rule 3). A ``.vsix`` is a zip file with
three parts, laid out as ``vsce`` lays them out:

    extension.vsixmanifest      XML: identity, display name, engine, assets
    [Content_Types].xml         the content type of every file extension in the zip
    extension/                  the extension itself: package.json, extension.js, src/,
                                media/, README.md, CHANGELOG.md, LICENSE (the repository's)

``<version>`` is ``sirr.__version__`` from ``src/sirr/__init__.py``; the script writes
it into ``vscode/package.json`` before packing, so the extension's version is SIRR's
(D-31 rule 4). Development files (``TESTING.md``, ``test-harness/``, hidden files, ``__pycache__``) stay out.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

REPO = Path(__file__).resolve().parent.parent
VSCODE = REPO / "vscode"
INIT = REPO / "src" / "sirr" / "__init__.py"
DIST = REPO / "dist"

# Files of vscode/ that are for development only and must not be installed.
EXCLUDED_NAMES = {"TESTING.md", ".vscodeignore", ".DS_Store"}
EXCLUDED_FOLDERS = {"__pycache__", "test-harness"}  # the forms test harness is for development
EXCLUDED_SUFFIXES = {".vsix", ".vsixmanifest"}

CONTENT_TYPES = {
    ".json": "application/json",
    ".vsixmanifest": "text/xml",
    ".js": "application/javascript",
    ".md": "text/markdown",
    ".svg": "image/svg+xml",
    ".txt": "text/plain",
    ".png": "image/png",
    ".css": "text/css",
    ".html": "text/html",
}


def read_version(init_file: Path = INIT) -> str:
    """``__version__`` from ``src/sirr/__init__.py`` without importing the package."""
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', init_file.read_text(encoding="utf-8"), re.MULTILINE)
    if not match:
        raise SystemExit(f"no __version__ in {init_file}")
    return match.group(1)


def set_package_version(package_json: Path, version: str) -> bool:
    """Write ``version`` into the top-level ``"version"`` of ``package.json``.

    Only that one value changes; the file keeps its formatting. Returns whether the
    file was changed."""
    text = package_json.read_text(encoding="utf-8")
    new_text, count = re.subn(r'^(\s*"version":\s*")[^"]*(")', rf"\g<1>{version}\g<2>", text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f'no top-level "version" in {package_json}')
    if new_text == text:
        return False
    package_json.write_text(new_text, encoding="utf-8")
    return True


def extension_files(source: Path = VSCODE) -> list[Path]:
    """The files of ``vscode/`` that go into ``extension/``, sorted, relative to ``source``."""
    files = []
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if not path.is_file():
            continue
        if any(part.startswith(".") or part in EXCLUDED_FOLDERS for part in relative.parts):
            continue
        if path.name in EXCLUDED_NAMES or path.suffix in EXCLUDED_SUFFIXES:
            continue
        files.append(relative)
    return files


def vsix_manifest(manifest: dict, files: list[Path]) -> str:
    """``extension.vsixmanifest`` for ``package.json``'s content, as ``vsce`` writes it."""
    names = {str(file).replace("\\", "/") for file in files}
    assets = [("Microsoft.VisualStudio.Code.Manifest", "extension/package.json")]
    for asset_type, candidates in (
        ("Microsoft.VisualStudio.Services.Content.Details", ("README.md",)),
        ("Microsoft.VisualStudio.Services.Content.Changelog", ("CHANGELOG.md",)),
        ("Microsoft.VisualStudio.Services.Content.License", ("LICENSE", "LICENSE.md", "LICENSE.txt")),
    ):
        for name in candidates:
            if name in names:
                assets.append((asset_type, f"extension/{name}"))
                break
    icon = manifest.get("icon") or manifest.get("contributes", {}).get("viewsContainers", {}).get("activitybar", [{}])[0].get("icon")
    if icon and icon in names:
        assets.append(("Microsoft.VisualStudio.Services.Icons.Default", f"extension/{icon}"))
    engine = manifest.get("engines", {}).get("vscode", "*")
    asset_lines = "\n".join(
        f'        <Asset Type={quoteattr(asset_type)} Path={quoteattr(path)} Addressable="true" />' for asset_type, path in assets
    )
    license_path = next((path for asset_type, path in assets if asset_type.endswith(".License")), None)
    license_line = f"\n        <License>{escape(license_path)}</License>" if license_path else ""
    icon_line = f"\n        <Icon>{escape('extension/' + icon)}</Icon>" if icon and icon in names else ""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
    <Metadata>
        <Identity Language="en-US" Id={quoteattr(manifest["name"])} Version={quoteattr(manifest["version"])} Publisher={quoteattr(manifest["publisher"])} />
        <DisplayName>{escape(manifest.get("displayName", manifest["name"]))}</DisplayName>
        <Description xml:space="preserve">{escape(manifest.get("description", ""))}</Description>
        <Tags>{escape(",".join(manifest.get("keywords", [])))}</Tags>
        <Categories>{escape(",".join(manifest.get("categories", [])))}</Categories>
        <GalleryFlags>Public</GalleryFlags>
        <Properties>
            <Property Id="Microsoft.VisualStudio.Code.Engine" Value={quoteattr(engine)} />
            <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
            <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
            <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
            <Property Id="Microsoft.VisualStudio.Code.LocalizedLanguages" Value="" />
            <Property Id="Microsoft.VisualStudio.Services.GitHubFlavoredMarkdown" Value="true" />
            <Property Id="Microsoft.VisualStudio.Services.Content.Pricing" Value="Free" />
        </Properties>{license_line}{icon_line}
    </Metadata>
    <Installation>
        <InstallationTarget Id="Microsoft.VisualStudio.Code" />
    </Installation>
    <Dependencies />
    <Assets>
{asset_lines}
    </Assets>
</PackageManifest>
"""


def content_types(files: list[Path]) -> str:
    """``[Content_Types].xml``: one ``Default`` per file extension in the zip, sorted."""
    extensions = {".json", ".vsixmanifest"} | {file.suffix.lower() for file in files if file.suffix}
    defaults = "".join(
        f'<Default Extension={quoteattr(ext)} ContentType={quoteattr(CONTENT_TYPES.get(ext, "application/octet-stream"))}/>'
        for ext in sorted(extensions)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">{defaults}</Types>\n'
    )


def build_vsix(out_dir: Path = DIST, source: Path = VSCODE, version: str | None = None) -> Path:
    """Write ``<out_dir>/sirr-<version>.vsix`` from ``source`` and return its path.

    ``version`` defaults to SIRR's; ``source/package.json`` is updated to it first."""
    version = version or read_version()
    package_json = source / "package.json"
    set_package_version(package_json, version)
    manifest = json.loads(package_json.read_text(encoding="utf-8"))
    files = extension_files(source)
    origins = {file: source / file for file in files}
    licence = source.parent / "LICENSE"  # the repository's license, when vscode/ has none of its own
    if Path("LICENSE") not in origins and licence.is_file():
        origins[Path("LICENSE")] = licence
        files = sorted(origins)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{manifest['name']}-{version}.vsix"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as vsix:
        vsix.writestr("extension.vsixmanifest", vsix_manifest(manifest, files))
        vsix.writestr("[Content_Types].xml", content_types(files))
        for file in files:
            vsix.write(origins[file], "extension/" + str(file).replace("\\", "/"))
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=DIST, help="output folder (default: dist/)")
    args = parser.parse_args(argv)
    target = build_vsix(args.out)
    print(f"wrote {target.relative_to(REPO) if target.is_relative_to(REPO) else target} ({target.stat().st_size:,} bytes)")
    print(f"install: code --install-extension {target.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
