"""Outlines of a protocol's files for an editor: ``.hexpat``, ``.ksy``, ``*.rules.ini``.

An outline is a tree of symbols, each with a name, a detail (a type, a value, what a
rule checks), a kind and its first and last line (1-based). The control API of
``sirr report`` serves it (``/api/outline``); the VS Code extension shows it in its
Outline view and gives it to VS Code's own Outline and breadcrumbs.

- ``.hexpat``: structs, bitfields and enums with their fields, from the converter's own
  parser (``hexpat2ksy``). A pattern it cannot fully read still gets the outline of what
  it read; what it did not convert is in ``problems`` (and marked in the tree).
- ``.ksy``: the top-level ``seq``, ``instances``, ``types`` (nested) and ``enums``, with
  their lines, from the YAML nodes.
- ``*.rules.ini``: one symbol per field, its rules (``#label``) under it and, when the
  file belongs to a protocol of the data folder, the field's gaps (condition values no
  rule covers, as in ``sirr rules check --table``).

Nothing here changes a file. Unsaved text is outlined from ``text``; a rules file's gaps
then come from a copy in the data folder's ``.tmp``, removed after.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

from sirr.protocols.library import RULES_SUFFIX, DataFolder

SUFFIXES = (".hexpat", ".ksy", RULES_SUFFIX)

Symbol = dict[str, Any]


class OutlineError(ValueError):
    """A file that has no outline here (another kind, or outside the data folder)."""


def kind_of(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(RULES_SUFFIX):
        return "rules"
    if name.endswith(".hexpat"):
        return "hexpat"
    if name.endswith(".ksy"):
        return "ksy"
    raise OutlineError(f"{path.name}: an outline is made for .hexpat, .ksy and .rules.ini files")


def protocol_of(data: DataFolder, path: Path) -> str | None:
    """The protocol whose folder holds ``path`` (``protocols/<p>/...``), or None."""
    try:
        relative = path.resolve().relative_to(data.protocols.resolve())
    except ValueError:
        return None
    return relative.parts[0] if len(relative.parts) >= 2 else None


def outline_file(data: DataFolder, path: Path, text: str | None = None) -> dict[str, Any]:
    """The outline of ``path``; of ``text`` as its content when given (an editor's unsaved
    text). Without ``text`` the file must be under the data folder's protocols."""
    kind = kind_of(path)
    if text is None:
        if protocol_of(data, path) is None:
            raise OutlineError(f"{path} is not in the protocols folder of the data folder {data.root}")
        if not path.is_file():
            raise OutlineError(f"{path} does not exist")
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    if kind == "hexpat":
        symbols, problems = hexpat_outline(text)
    elif kind == "ksy":
        symbols, problems = ksy_outline(text)
    else:
        symbols, problems = rules_outline(text, _rules_tables(data, path, text)), []
    return {"file": str(path), "kind": kind, "symbols": symbols, "problems": problems}


def _symbol(name: str, detail: str, kind: str, line: int, end: int | None = None,
            children: list[Symbol] | None = None, state: str | None = None) -> Symbol:
    return {"name": name, "detail": detail, "kind": kind, "line": line, "end": max(line, end or line),
            "children": children or [], "state": state}


# -- .hexpat ----------------------------------------------------------------------------


def hexpat_outline(text: str) -> tuple[list[Symbol], list[dict[str, Any]]]:
    """Structs, bitfields, enums and the placed root of an ImHex pattern; the problems are
    the unsupported findings and a syntax error, if any (the outline then holds what was
    read before it)."""
    from hexpat2ksy.lexer import HexpatSyntaxError, tokenize
    from hexpat2ksy.parser import parse_partial

    problems: list[dict[str, Any]] = []
    try:
        tokens = tokenize(text)
    except HexpatSyntaxError as exc:
        problems.append(_syntax_problem(exc))
        # Outline what comes before the line the lexer stopped at.
        tokens = tokenize("\n".join(text.splitlines()[: max(0, exc.line - 1)]))
    pattern, error = parse_partial(tokens)
    if error is not None:
        problems.append(_syntax_problem(error))
    ranges = _brace_ranges(tokens)
    symbols: list[Symbol] = []
    for enum in pattern.enums.values():
        first, last = ranges.get((enum.token.line, enum.token.column), (enum.token.line, enum.token.line))
        values = [_symbol(name, str(number), "enum-member", _name_line(tokens, name, first, last))
                  for name, number in enum.values]
        symbols.append(_symbol(enum.name, _type_text(enum.base), "enum", enum.token.line, last, values))
    for struct in pattern.structs.values():
        first, last = ranges.get((struct.token.line, struct.token.column), (struct.token.line, struct.token.line))
        members = [_member_symbol(member) for member in struct.members]
        symbols.append(_symbol(struct.name, struct.kind, struct.kind, struct.token.line, last, members))
    if pattern.root is not None and pattern.root_token is not None:
        symbols.append(_symbol(pattern.root.name, "the message (placed at 0)", "root", pattern.root_token.line))
    inside = [(symbol["line"], symbol["end"]) for symbol in symbols if symbol["kind"] in ("struct", "bitfield")]
    for finding in pattern.findings:
        if finding.severity.value != "unsupported":
            continue
        problems.append({"line": finding.line, "column": finding.column, "construct": finding.construct,
                         "message": f"{finding.construct}: {finding.message}"})
        if not any(first <= finding.line <= last for first, last in inside):
            symbols.append(_symbol(finding.construct, "not converted", "unsupported", finding.line,
                                   state="unsupported"))
    symbols.sort(key=lambda symbol: symbol["line"])
    return symbols, problems


def _syntax_problem(exc: Exception) -> dict[str, Any]:
    line, column = getattr(exc, "line", 1), getattr(exc, "column", 1)
    message = re.sub(r"^line \d+, column \d+: ", "", str(exc))
    return {"line": line, "column": column, "construct": "syntax", "message": f"cannot read further: {message}"}


def _brace_ranges(tokens: list[Any]) -> dict[tuple[int, int], tuple[int, int]]:
    """For each ``struct``/``bitfield``/``enum`` (by its keyword and by its name): the lines
    of its ``{`` and its ``}``."""
    found: dict[tuple[int, int], tuple[int, int]] = {}
    for index, token in enumerate(tokens):
        if not token.is_ident("struct", "bitfield", "enum"):
            continue
        opening = next((i for i in range(index + 1, min(index + 8, len(tokens))) if tokens[i].is_op("{")), None)
        if opening is None:
            continue
        depth = 0
        for close in range(opening, len(tokens)):
            if tokens[close].is_op("{"):
                depth += 1
            elif tokens[close].is_op("}"):
                depth -= 1
                if depth == 0:
                    lines = (tokens[opening].line, tokens[close].line)
                    found[(token.line, token.column)] = lines  # a struct's token is its keyword,
                    name = tokens[index + 1]
                    found[(name.line, name.column)] = lines  # an enum's its name
                    break
    return found


def _name_line(tokens: list[Any], name: str, first: int, last: int) -> int:
    return next((token.line for token in tokens if first <= token.line <= last and token.is_ident(name)), first)


def _type_text(ref: Any) -> str:
    return f"{ref.endian} {ref.name}" if ref.endian else ref.name


def _tokens_text(tokens: list[Any]) -> str:
    text = " ".join(token.value for token in tokens)
    return re.sub(r" ?([.\[\]()]|::) ?", r"\1", text)


def _member_symbol(member: Any) -> Symbol:
    from hexpat2ksy.model import FieldMember, PaddingMember

    if isinstance(member, FieldMember):
        detail = _type_text(member.type) if member.type is not None else ""
        if member.count is not None:
            detail += f"[{_tokens_text(member.count)}]"
        if member.bits is not None:
            detail += f" : {member.bits}" if detail else f"{member.bits} bit{'s' if member.bits != 1 else ''}"
        if member.valid is not None:
            detail += f" · ID {_tokens_text(member.valid)}"
        if member.conditions:
            detail += " · if " + " and ".join(_tokens_text(condition) for condition in member.conditions)
        return _symbol(member.name, detail.strip(), "field", member.token.line)
    if isinstance(member, PaddingMember):
        size = f"[{_tokens_text(member.size)}]" if member.size else f" : {member.bits}" if member.bits else ""
        return _symbol("padding", f"padding{size}", "padding", member.token.line)
    return _symbol(member.source, f"{member.construct} · not converted", "unsupported", member.token.line,
                   state="unsupported")


# -- .ksy -------------------------------------------------------------------------------


def ksy_outline(text: str) -> tuple[list[Symbol], list[dict[str, Any]]]:
    """``meta``, ``seq``, ``instances``, ``types`` and ``enums`` of a Kaitai Struct schema."""
    import yaml

    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = mark.line + 1 if mark is not None else 1
        return [], [{"line": line, "column": (mark.column + 1) if mark is not None else 1, "construct": "yaml",
                     "message": f"cannot read the YAML: {getattr(exc, 'problem', None) or exc}"}]
    if not isinstance(root, yaml.MappingNode):
        return [], []
    symbols: list[Symbol] = []
    meta = _get(root, "meta")
    if isinstance(meta, yaml.MappingNode):
        detail = " · ".join(f"{key} {_scalar(_get(meta, key))}" for key in ("id", "endian") if _get(meta, key))
        symbols.append(_symbol("meta", detail, "meta", _key_line(root, "meta"), _end(meta)))
    symbols += _type_body(root)
    return symbols, []


def _type_body(node: Any) -> list[Symbol]:
    import yaml

    symbols: list[Symbol] = []
    seq = _get(node, "seq")
    if isinstance(seq, yaml.SequenceNode):
        symbols.append(_symbol("seq", f"{len(seq.value)} field{'s' if len(seq.value) != 1 else ''}", "seq",
                               _key_line(node, "seq"), _end(seq), [_attribute(item) for item in seq.value
                                                                  if isinstance(item, yaml.MappingNode)]))
    instances = _get(node, "instances")
    if isinstance(instances, yaml.MappingNode):
        symbols.append(_symbol("instances", "", "instances", _key_line(node, "instances"), _end(instances),
                               [_attribute(value, _scalar(key), "instance") for key, value in instances.value]))
    types = _get(node, "types")
    if isinstance(types, yaml.MappingNode):
        for key, value in types.value:
            symbols.append(_symbol(_scalar(key), "type", "type", _line(key), _end(value), _type_body(value)))
    enums = _get(node, "enums")
    if isinstance(enums, yaml.MappingNode):
        for key, value in enums.value:
            members = []
            if isinstance(value, yaml.MappingNode):
                for number, name in value.value:
                    label = _scalar(_get(name, "id")) if isinstance(name, yaml.MappingNode) else _scalar(name)
                    members.append(_symbol(label, _scalar(number), "enum-member", _line(number)))
            symbols.append(_symbol(_scalar(key), "enum", "enum", _line(key), _end(value), members))
    return symbols


def _attribute(node: Any, name: str | None = None, kind: str = "field") -> Symbol:
    import yaml

    if not isinstance(node, yaml.MappingNode):
        return _symbol(name or "?", "", kind, _line(node))
    detail = _scalar(_get(node, "type")) or (f"{_scalar(_get(node, 'size'))} bytes" if _get(node, "size") else "")
    if _get(node, "value") is not None and not detail:
        detail = f"= {_scalar(_get(node, 'value'))}"
    if _get(node, "contents") is not None:
        detail = detail or "contents"
    if _get(node, "repeat") is not None:
        detail += "[]"
    if _get(node, "enum") is not None:
        detail += f" → {_scalar(_get(node, 'enum'))}"
    if _get(node, "valid") is not None:
        valid = _get(node, "valid")
        detail += f" · ID {_scalar(valid) if isinstance(valid, yaml.ScalarNode) else 'valid'}"
    if _get(node, "if") is not None:
        detail += f" · if {_scalar(_get(node, 'if'))}"
    return _symbol(name or _scalar(_get(node, "id")) or "?", detail.strip(), kind, _line(node), _end(node))


def _get(node: Any, key: str) -> Any:
    import yaml

    if isinstance(node, yaml.MappingNode):
        for name, value in node.value:
            if isinstance(name, yaml.ScalarNode) and name.value == key:
                return value
    return None


def _key_line(node: Any, key: str) -> int:
    import yaml

    for name, _ in node.value:
        if isinstance(name, yaml.ScalarNode) and name.value == key:
            return _line(name)
    return _line(node)


def _scalar(node: Any) -> str:
    import yaml

    return str(node.value) if isinstance(node, yaml.ScalarNode) else ""


def _line(node: Any) -> int:
    return node.start_mark.line + 1


def _end(node: Any) -> int:
    """The last line of a node: a scalar or a flow collection ends where its end mark is; a
    block collection's end mark is where the next token starts, so it ends a line before."""
    import yaml

    mark = node.end_mark
    block = isinstance(node, yaml.CollectionNode) and not node.flow_style
    at_end = mark.buffer is not None and mark.pointer >= len(mark.buffer) - 1 and mark.column > 0
    if block and mark.line > node.start_mark.line and not at_end:
        return mark.line
    return mark.line + 1


# -- *.rules.ini ------------------------------------------------------------------------

_SECTION = re.compile(r"^\s*\[(.+)\]\s*$")
_KEY = re.compile(r"^([A-Za-z_][\w]*)\s*[=:]\s*(.*)$")


def rules_outline(text: str, tables: list[dict[str, Any]] | None = None) -> list[Symbol]:
    """One symbol per field, in the file's order; its rules under it (labelled ones by
    ``#label``) and its gaps from ``tables`` (``sirr rules check --table --json``)."""
    sections: list[dict[str, Any]] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        match = _SECTION.match(raw)
        if match:
            body = match.group(1).strip()
            field, _, label = body.partition("#")
            sections.append({"field": field.strip(), "label": label.strip(), "line": number, "end": number,
                             "keys": []})
            continue
        stripped = raw.strip()
        if not sections or not stripped or stripped.startswith((";", "#")):
            continue
        sections[-1]["end"] = number
        key = _KEY.match(stripped)
        if key and not raw[:1].isspace():
            sections[-1]["keys"].append((key.group(1), key.group(2).strip()))
        elif sections[-1]["keys"] and raw[:1].isspace():  # a continuation line of the last key
            name, value = sections[-1]["keys"][-1]
            sections[-1]["keys"][-1] = (name, f"{value} {stripped}")
    gaps = {table["field"]: table.get("gaps") or [] for table in tables or []}
    fields: dict[str, Symbol] = {}
    for section in sections:
        rule = _symbol(f"#{section['label']}" if section["label"] else section["field"],
                       _rule_detail(section["keys"]), "rule", section["line"], section["end"])
        symbol = fields.get(section["field"])
        if symbol is None:
            symbol = fields[section["field"]] = _symbol(section["field"], "", "rules-field", section["line"],
                                                        section["end"])
        symbol["end"] = max(symbol["end"], section["end"])
        symbol["children"].append(rule)
    out = []
    for name, symbol in fields.items():
        rules = symbol["children"]
        if len(rules) == 1 and rules[0]["name"] == name:
            symbol["detail"], symbol["children"] = rules[0]["detail"], []  # one rule without a label
        else:
            symbol["detail"] = f"{len(rules)} rule{'s' if len(rules) != 1 else ''}"
        for gap in gaps.get(name, []):
            text = ", ".join(f"{path} {value}" for path, value in gap.items()) or "always"
            symbol["children"].append(_symbol(f"gap: {text}", "not checked", "gap", symbol["line"], state="gap"))
        if gaps.get(name):
            symbol["state"] = "gap"
        out.append(symbol)
    return out


def _rule_detail(keys: list[tuple[str, str]]) -> str:
    parts = []
    for name, value in keys:
        if name == "when":
            parts.insert(0, f"when {value}")
        elif name == "never_decreases":
            parts.append("never decreases" if value.lower() in ("true", "yes", "on", "1") else "")
        else:
            parts.append(f"{name} {value}")
    return " · ".join(part for part in parts if part)


def _rules_tables(data: DataFolder, path: Path, text: str) -> list[dict[str, Any]] | None:
    """The decision tables (with gaps) of a rules file of a protocol, None when it cannot be
    checked (not in a protocol's folder, no schema, a syntax error)."""
    from sirr.protocols.rules_tool import check_rules
    from sirr.protocols.schema import SchemaError, schema_fields

    protocol = protocol_of(data, path)
    schema = data.protocol_folder(protocol) / f"{protocol}.ksy" if protocol else None
    if schema is None or not schema.is_file():
        return None
    try:
        fields = schema_fields(schema)
    except SchemaError:
        return None
    data.temp.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=data.temp, prefix="outline-", suffix=RULES_SUFFIX)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as file:
            file.write(text)
        result = check_rules(Path(name), fields, "")
    finally:
        Path(name).unlink(missing_ok=True)
    return [table.as_json() for table in result.tables or []]


__all__ = ["SUFFIXES", "OutlineError", "hexpat_outline", "kind_of", "ksy_outline", "outline_file",
           "protocol_of", "rules_outline"]
