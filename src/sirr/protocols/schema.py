"""The fields a Kaitai schema (.ksy) describes, as the monitor names them.

Paths are written as in rules files: names joined by dots, ``[*]`` for every
element of a repeated field (``samples[*].value``). Each field has a kind and
what is known about its values (integer range, enum values), which the rules
template and ``rules check`` use. Only what the schema says is used; the
monitor itself never reads .ksy files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_INTEGERS = {"u1": (0, 2**8 - 1), "u2": (0, 2**16 - 1), "u4": (0, 2**32 - 1), "u8": (0, 2**64 - 1),
             "s1": (-(2**7), 2**7 - 1), "s2": (-(2**15), 2**15 - 1), "s4": (-(2**31), 2**31 - 1),
             "s8": (-(2**63), 2**63 - 1)}


# libyaml reads large schemas many times faster; the pure-Python loader gives the same data.
_SAFE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class SchemaError(ValueError):
    """The file is not a Kaitai schema this reader understands."""


@dataclass(slots=True)
class SchemaField:
    path: str
    kind: str  # integer, float, boolean, enum, string, bytes, structure, computed, unknown
    type_name: str = ""  # as written in the schema (u2, b3, f4, str, a user type)
    minimum: int | None = None
    maximum: int | None = None
    enum_name: str = ""
    enum_values: list[tuple[str, int]] = field(default_factory=list)
    conditional: bool = False  # absent from some messages (if, switch, repeat until)
    fields: int = 0  # for a structure: the fields below it

    @property
    def is_structure(self) -> bool:
        return self.kind == "structure"

    def describe(self) -> str:
        """What the field holds, in a few words: ``u1: 0 .. 255``, ``enum mode: idle (0), ...``."""
        if self.kind == "enum":
            values = ", ".join(f"{name} ({value})" for name, value in self.enum_values)
            return f"enum {self.enum_name}: {values}"
        if self.kind == "integer" and self.minimum is not None:
            return f"{self.type_name}: {self.minimum} .. {self.maximum}"
        if self.kind == "boolean":
            return "boolean: true or false"
        if self.kind == "float":
            return f"{self.type_name}: number"
        if self.kind == "string":
            return "text"
        if self.kind == "bytes":
            return "bytes (hex)"
        if self.kind == "computed":
            return "computed by the schema"
        return self.type_name or self.kind


def read_schema(path: Path) -> dict[str, Any]:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_SAFE_LOADER)
    except (OSError, UnicodeDecodeError) as exc:
        raise SchemaError(f"cannot read {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise SchemaError(f"{path} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("meta"), dict):
        raise SchemaError(f"{path} is not a Kaitai schema (no meta section)")
    return data


def schema_id(path: Path) -> str:
    """``meta/id``, the name of the generated module."""
    return str(read_schema(path)["meta"].get("id", path.stem))


@dataclass(slots=True)
class _Scope:
    spec: dict[str, Any]
    parent: _Scope | None

    def find_type(self, name: str) -> tuple[_Scope, dict[str, Any]] | None:
        parts = name.split("::")
        scope: _Scope | None = self
        while scope is not None:
            found = _descend(scope, parts)
            if found is not None:
                return found
            scope = scope.parent
        return None

    def find_enum(self, name: str) -> dict[Any, Any] | None:
        parts = name.split("::")
        scope: _Scope | None = self
        while scope is not None:
            if len(parts) == 1:
                enums = scope.spec.get("enums") or {}
                if parts[0] in enums:
                    return enums[parts[0]]
            else:
                found = _descend(scope, parts[:-1])
                if found is not None:
                    enums = found[1].get("enums") or {}
                    if parts[-1] in enums:
                        return enums[parts[-1]]
            scope = scope.parent
        return None


def _descend(scope: _Scope, parts: list[str]) -> tuple[_Scope, dict[str, Any]] | None:
    current = scope
    spec: dict[str, Any] | None = None
    for part in parts:
        types = (spec if spec is not None else current.spec).get("types") or {}
        if part not in types:
            return None
        if spec is not None:
            current = _Scope(spec, current)
        spec = types[part]
    assert spec is not None
    return _Scope(spec, current), spec


def schema_fields(path: Path) -> list[SchemaField]:
    """The fields of a schema in order, each structure before its members."""
    data = read_schema(path)
    root = _Scope(data, None)
    out: list[SchemaField] = []
    _walk(root, data, "", False, out, set())
    return out


def _walk(scope: _Scope, spec: dict[str, Any], prefix: str, conditional: bool,
          out: list[SchemaField], active: set[int]) -> int:
    """Append the fields of a type; returns how many leaves were found."""
    if id(spec) in active:  # a recursive type: listed once
        return 0
    active = active | {id(spec)}
    leaves = 0
    attributes = [(a, False) for a in spec.get("seq") or []]
    attributes += [({"id": name, **(value or {})}, True)
                   for name, value in (spec.get("instances") or {}).items()]
    for attribute, instance in attributes:
        if not isinstance(attribute, dict) or "id" not in attribute:
            continue
        name = str(attribute["id"])
        path = f"{prefix}.{name}" if prefix else name
        if attribute.get("repeat"):
            path += "[*]"
        optional = conditional or "if" in attribute or attribute.get("repeat") in ("eos", "until")
        if instance and "value" in attribute:
            out.append(SchemaField(path, "computed", conditional=optional))
            leaves += 1
            continue
        leaves += _attribute(scope, attribute, path, optional, out, active)
    return leaves


def _attribute(scope: _Scope, attribute: dict[str, Any], path: str, conditional: bool,
               out: list[SchemaField], active: set[int]) -> int:
    type_spec = attribute.get("type")
    if isinstance(type_spec, dict) and "switch-on" in type_spec:  # one of several types
        structure = SchemaField(path, "structure", "switch", conditional=conditional)
        out.append(structure)
        leaves = 0
        seen: set[str] = set()
        for case_type in (type_spec.get("cases") or {}).values():
            found = scope.find_type(str(case_type))
            if found is None or str(case_type) in seen:
                continue
            seen.add(str(case_type))
            leaves += _walk(found[0], found[1], path, True, out, active)
        structure.fields = leaves
        return leaves
    if "enum" in attribute:
        values = scope.find_enum(str(attribute["enum"])) or {}
        pairs = sorted(((_enum_name(v), int(k)) for k, v in values.items()), key=lambda p: p[1])
        out.append(SchemaField(path, "enum", str(type_spec or ""), enum_name=str(attribute["enum"]),
                               enum_values=pairs, conditional=conditional))
        return 1
    if type_spec is None:
        kind = "string" if "encoding" in attribute else "bytes"
        out.append(SchemaField(path, kind, conditional=conditional))
        return 1
    name = str(type_spec)
    primitive = _primitive(name)
    if primitive is not None:
        kind, minimum, maximum = primitive
        out.append(SchemaField(path, kind, name, minimum, maximum, conditional=conditional))
        return 1
    found = scope.find_type(name)
    if found is None:
        out.append(SchemaField(path, "unknown", name, conditional=conditional))
        return 1
    structure = SchemaField(path, "structure", name, conditional=conditional)
    out.append(structure)
    structure.fields = _walk(found[0], found[1], path, conditional, out, active)
    return structure.fields


def _enum_name(value: Any) -> str:
    return str(value.get("id")) if isinstance(value, dict) else str(value)


def _primitive(name: str) -> tuple[str, int | None, int | None] | None:
    base = name[:-2] if name.endswith(("le", "be")) and name[:-2] in _INTEGERS | {"f4": 0, "f8": 0} \
        else name
    if base in _INTEGERS:
        low, high = _INTEGERS[base]
        return "integer", low, high
    if base in ("f4", "f8"):
        return "float", None, None
    if name.startswith("b") and name[1:].isdigit():
        bits = int(name[1:])
        return ("boolean", None, None) if bits == 1 else ("integer", 0, 2**bits - 1)
    if name in ("str", "strz"):
        return "string", None, None
    return None
