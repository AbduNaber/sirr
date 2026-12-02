"""The kept results of the check before start of a port (D-08).

The check gives sample messages of each protocol of a port to the selection
(``check_shared_port``). It makes them from the schemas, which takes long for large
schemas, and its result depends only on its inputs: the port, the protocols in their
order (names, schemas, generated parsers) and the check itself. So the result is kept in
the data folder, keyed by a hash of those inputs (file contents, not times), and the next
start with the same inputs takes it at once. A refusal is kept too and refused again with
the same message. A changed schema or parser (``sirr protocol update``) gives a new key, so
the check runs again; so does a new version of SIRR or of the check (``CHECK_VERSION``).

The results are ``<data>/.cache/checks/<key>.json``, at most ``MAX_ENTRIES`` (the least
recently used go), each written atomically. A file that cannot be read is ignored: the
check runs. A file that cannot be written is not kept: the check runs again next time.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from sirr import winfiles
from sirr.decoding import KaitaiDecoder
from sirr.protocols.recognition import Recognition
from sirr.run import shared
from sirr.run.shared import CHECK_VERSION, SAMPLE_COUNTS, SAMPLES_PER_PROTOCOL, CheckResult

CACHE_FOLDER = Path(".cache") / "checks"
MAX_ENTRIES = 64
# A temporary file older than this was left by a process that ended while writing it.
_STALE_TEMPORARY_SECONDS = 600.0


def cache_folder(data_root: Path) -> Path:
    """Where the kept results of the data folder ``data_root`` are."""
    return data_root / CACHE_FOLDER


def check_key(port: int, names: Sequence[str], schemas: Sequence[bytes | None],
              parsers: Sequence[Sequence[tuple[str, bytes]]],
              samples: int = SAMPLES_PER_PROTOCOL) -> str:
    """The key of a check: SHA-256 over everything its result depends on.

    ``schemas``: the contents of each protocol's .ksy (None: not found); ``parsers``: the
    files of each protocol's generated parser, (file name, contents). The versions of SIRR
    and of the Kaitai Struct runtime are part of it: the sample generator and the decoding
    are their code.
    """
    from sirr import __version__

    try:
        from kaitaistruct import __version__ as runtime  # type: ignore[import-untyped]
    except ImportError:  # pragma: no cover - the runtime is a dependency
        runtime = "?"
    digest = hashlib.sha256()

    def add(part: bytes) -> None:
        digest.update(len(part).to_bytes(8, "big") + part)  # lengths: no two inputs hash alike

    add(f"check {CHECK_VERSION}; sirr {__version__}; kaitaistruct {runtime}".encode())
    add(f"port {port}; samples {samples}; counts {SAMPLE_COUNTS}; protocols {len(names)}".encode())
    for name, schema, files in zip(names, schemas, parsers, strict=True):
        add(name.encode("utf-8"))
        add(b"\x00" if schema is None else b"\x01" + schema)
        add(str(len(files)).encode())
        for file_name, content in sorted(files):
            add(file_name.encode("utf-8"))
            add(content)
    return digest.hexdigest()


def check_port(data_root: Path, port: int, names: Sequence[str], decoders: Sequence[KaitaiDecoder],
               has_id: Sequence[bool], schemas: Sequence[Path | None],
               recognized: Sequence[Recognition | None], parsers: Sequence[Sequence[tuple[str, bytes]]],
               ) -> tuple[CheckResult, bool]:
    """``check_shared_port`` with its result kept in the data folder ``data_root``; True with
    a kept result. A schema that cannot be read now is checked without the kept results."""
    contents: list[bytes | None] = []
    for schema in schemas:
        try:
            contents.append(schema.read_bytes() if schema is not None else None)
        except OSError:
            return shared.check_shared_port(port, names, decoders, has_id, schemas, recognized), False
    folder = cache_folder(data_root)
    key = check_key(port, names, contents, parsers)
    kept = read_kept(folder, key, len(names))
    if kept is not None:
        return kept, True
    result = shared.check_shared_port(port, names, decoders, has_id, schemas, recognized)
    keep(folder, key, result)
    return result, False


def read_kept(folder: Path, key: str, count: int) -> CheckResult | None:
    """The kept result of ``key`` for ``count`` protocols; None when there is none or it cannot
    be read as one (then the check runs)."""
    path = folder / f"{key}.json"
    try:
        # Windows: another sirr run may be replacing it at this moment.
        record = json.loads(winfiles.read_text(path))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    result = _result_of(record, key, count)
    if result is not None:
        try:
            os.utime(path)  # used now: the least recently used go first
        except OSError:
            pass
    return result


def _result_of(record: Any, key: str, count: int) -> CheckResult | None:
    if not isinstance(record, dict) or record.get("check") != CHECK_VERSION or record.get("key") != key:
        return None
    problem, notes, sizes = record.get("problem"), record.get("notes"), record.get("sizes")
    if problem is not None and not isinstance(problem, str):
        return None
    if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
        return None
    if not isinstance(sizes, list) or not all(
            size is None or (isinstance(size, int) and not isinstance(size, bool) and size > 0) for size in sizes):
        return None
    if problem is None and len(sizes) != count:
        return None  # a result that lets the port open gives a size (or None) for each protocol
    return CheckResult(problem, tuple(notes), tuple(sizes))


def keep(folder: Path, key: str, result: CheckResult) -> bool:
    """Keep ``result`` under ``key``, atomically (a reader never sees half of it); then the
    oldest entries go, so that at most ``MAX_ENTRIES`` are kept. False if it could not be
    written (nothing else happens: the check runs again next time)."""
    record = {"check": CHECK_VERSION, "key": key, "problem": result.problem,
              "notes": list(result.notes), "sizes": list(result.sizes)}
    path = folder / f"{key}.json"
    temporary = folder / f".{key}.{os.getpid()}.tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(record, indent=1), encoding="utf-8")
        # Windows: another sirr run may be reading it, or a virus scanner the new file.
        winfiles.replace(temporary, path, winfiles.WRITE_ATTEMPTS)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    prune(folder)
    return True


def prune(folder: Path, limit: int = MAX_ENTRIES) -> None:
    """Remove the least recently used results beyond ``limit``, and temporary files left by a
    process that ended while writing."""
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return
    now = time.time()
    kept: list[tuple[float, str, Path]] = []
    for entry in entries:
        try:
            changed = entry.stat().st_mtime
        except OSError:
            continue
        if entry.name.endswith(".tmp"):
            if now - changed > _STALE_TEMPORARY_SECONDS:
                _remove(Path(entry.path))
        elif entry.name.endswith(".json"):
            kept.append((changed, entry.name, Path(entry.path)))
    kept.sort()
    for _, _, path in kept[:max(0, len(kept) - limit)]:
        _remove(path)


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # in use (Windows) or gone: the next prune tries again
