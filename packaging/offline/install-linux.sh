#!/usr/bin/env bash
# Offline installation of SIRR on Linux or WSL; no network access is needed.
#
#   bash install-linux.sh [TARGET_DIR] [--test]
#
# TARGET_DIR defaults to ~/sirr and must not exist yet, so that an existing
# installation is never overwritten.
# --test runs the test suite after installing. Set PYTHON to choose the interpreter
# (default: python3; Python 3.11 to 3.14).
set -euo pipefail

bundle="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
target="$HOME/sirr"
run_tests=0
for argument in "$@"; do
    case "$argument" in
        --test) run_tests=1 ;;
        -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*) echo "unknown option: $argument" >&2; exit 2 ;;
        *) target="$argument" ;;
    esac
done
python="${PYTHON:-python3}"

fail() {
    echo "install-linux.sh: $*" >&2
    exit 1
}

command -v "$python" >/dev/null || fail "$python not found; Python 3.11 to 3.14 is required (set PYTHON=/path/to/python3)"
"$python" -c 'import sys; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 14)))' \
    || fail "$python is $("$python" --version 2>&1); this bundle supports Python 3.11 to 3.14 (its PyYAML package exists only for those). Choose one with PYTHON=/path/to/python3.12"
[ ! -e "$target" ] || fail "$target already exists; choose another directory"
target="$(mkdir -p "$target" && cd "$target" && pwd)"

echo "Installing into $target"
cp -R "$bundle/project/." "$target/"

# --without-pip works even where the distribution omits ensurepip (python3-venv);
# pip itself is installed from the bundled wheel.
"$python" -m venv --without-pip "$target/.venv"
venv_python="$target/.venv/bin/python"
pip_wheel="$(ls "$bundle"/wheels/pip-*.whl | head -n 1)"
"$venv_python" "$pip_wheel/pip" install --quiet --no-index --find-links "$bundle/wheels" pip
"$venv_python" -m pip install --quiet --no-index --find-links "$bundle/wheels" "sirr[dev]"

tools="$target/tools"
java_archive="$(ls "$bundle"/tools/OpenJDK*linux*.tar.gz 2>/dev/null | head -n 1 || true)"
compiler_archive="$(ls "$bundle"/tools/kaitai-struct-compiler-*.zip 2>/dev/null | head -n 1 || true)"
if [ -n "$java_archive" ]; then
    echo "Installing the Java runtime..."
    mkdir -p "$tools/java"
    tar -xzf "$java_archive" -C "$tools/java" --strip-components=1
fi
if [ -n "$compiler_archive" ]; then
    echo "Installing the Kaitai Struct compiler..."
    "$venv_python" - "$compiler_archive" "$tools/kaitai-struct-compiler" <<'PYTHON'
import pathlib, shutil, sys, tempfile, zipfile
archive, destination = sys.argv[1], pathlib.Path(sys.argv[2])
with tempfile.TemporaryDirectory() as temporary:
    zipfile.ZipFile(archive).extractall(temporary)
    (top,) = pathlib.Path(temporary).iterdir()  # kaitai-struct-compiler-<version>/
    shutil.move(str(top), destination)
for launcher in (destination / "bin").iterdir():
    launcher.chmod(0o755)
PYTHON
    wrapper="$target/.venv/bin/kaitai-struct-compiler"
    {
        echo '#!/bin/sh'
        echo '# Runs the bundled Kaitai Struct compiler, with the bundled Java runtime if present.'
        if [ -n "$java_archive" ]; then
            echo "JAVA_HOME=\"$tools/java\"; export JAVA_HOME"
            echo 'PATH="$JAVA_HOME/bin:$PATH"; export PATH'
        fi
        echo "exec \"$tools/kaitai-struct-compiler/bin/kaitai-struct-compiler\" \"\$@\""
    } > "$wrapper"
    chmod 755 "$wrapper"
fi

echo
"$target/.venv/bin/sirr" --version
if [ -x "$target/.venv/bin/kaitai-struct-compiler" ]; then
    "$target/.venv/bin/kaitai-struct-compiler" --version
fi
if [ "$run_tests" = 1 ]; then
    echo "Running the tests..."
    (cd "$target" && PATH="$target/.venv/bin:$PATH" .venv/bin/python -m pytest -q -p no:cacheprovider)
fi

cat <<EOF

Installed. To start:

    source "$target/.venv/bin/activate"
    cd "$target"
    sirr run demo_with_rule --port 5000

Synthetic test traffic, in a second terminal (after the same two first lines):

    sirr send demo_with_rule --port 5000 --invalid 10
EOF
