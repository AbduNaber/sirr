"""``sirr --self-test``: check that an installation can do its work.

Run by the Windows installer after copying the files, and by hand when
something does not work. Every check prints one line; nothing is sent over
the network and nothing in the data folder is changed except that it is
created (with the demo protocol) when missing.
"""

from __future__ import annotations

import platform
import socket
import sys
import tempfile
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import TextIO


def _python() -> str:
    return f"Python {platform.python_version()} ({sys.executable})"


def _packages() -> str:
    import kaitaistruct
    import rich  # noqa: F401
    import yaml

    return f"kaitaistruct {kaitaistruct.__version__}, PyYAML {yaml.__version__}, rich"


def _data_folder() -> str:
    from sirr.protocols.library import DataFolder, data_directory

    data = DataFolder(data_directory())
    data.ensure()
    probe = data.root / ".self-test"
    probe.write_text("ok", encoding="utf-8")  # writable
    probe.unlink()
    return f"{data.root} ({len(data.protocol_names())} protocols)"


def _decoding() -> str:
    from sirr.decoding import KaitaiDecoder, load_parser_class, normalize

    demo = resources.files("sirr").joinpath("demo")
    with resources.as_file(demo.joinpath("demo_protocol.py")) as module:
        decoder = KaitaiDecoder(load_parser_class(module), whole=True)
    result = decoder.decode(demo.joinpath("demo_message.bin").read_bytes())
    if result.error is not None or result.message is None:
        raise RuntimeError(f"the demo message was not decoded: {result.error}")
    normalize(result.message)
    return "the demo message decodes"


def _schema_reader() -> str:
    from sirr.protocols.schema import schema_fields

    with resources.as_file(resources.files("sirr").joinpath("demo", "demo_protocol.ksy")) as path:
        return f"{len(schema_fields(path))} fields read from the demo schema"


def _compiler() -> str:
    from hexpat2ksy.compiler import compile_python, find_compiler

    compiler = find_compiler()
    if compiler is None:
        raise RuntimeError("the Kaitai Struct compiler was not found (protocol add needs it)")
    with tempfile.TemporaryDirectory() as folder, \
            resources.as_file(resources.files("sirr").joinpath("demo", "demo_protocol.ksy")) as schema:
        result = compile_python(schema, compiler, Path(folder) / "parser")
        if not result.ok:
            raise RuntimeError(f"{compiler} failed on the demo schema: {result.output.strip()}")
    return f"{compiler} compiles the demo schema"


def _network() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return f"a UDP port can be opened ({sock.getsockname()[1]} on 127.0.0.1)"


CHECKS: list[tuple[str, Callable[[], str]]] = [
    ("python", _python),
    ("packages", _packages),
    ("data folder", _data_folder),
    ("decoding", _decoding),
    ("rules", _schema_reader),
    ("compiler", _compiler),
    ("network", _network),
]


def run_self_test(out: TextIO) -> bool:
    ok = True
    for name, check in CHECKS:
        try:
            detail, passed = check(), True
        except Exception as exc:  # noqa: BLE001 - every failure is reported, none ends the test
            detail, passed = f"{type(exc).__name__}: {exc}", False
        ok &= passed
        print(f"  {'OK  ' if passed else 'FAIL'}  {name:<12} {detail}", file=out, flush=True)
    print("Self-test passed." if ok else "Self-test FAILED.", file=out)
    return ok
