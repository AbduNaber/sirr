"""Messages generated from .ksy schemas decode with the schema's own parser ."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import PROJECT_ROOT
from hexpat2ksy.compiler import compile_python, find_compiler
from sirr.decoding import KaitaiDecoder, load_parser_class
from sirr.send.ksy_sample import GenerationError, KsySampleGenerator, Leaf

DEMO = PROJECT_ROOT / "schemas" / "demo"
FEATURES = PROJECT_ROOT / "tests" / "fixtures" / "ksy" / "generator_features.ksy"
requires_compiler = pytest.mark.skipif(find_compiler() is None,
                                       reason="Kaitai Struct compiler is not installed")


def _decodes_all(schema: Path, parser: Path, count: int = 200, **options: object) -> list[dict]:
    generator = KsySampleGenerator(schema, seed=1, **options)  # type: ignore[arg-type]
    decoder = KaitaiDecoder(load_parser_class(parser))
    samples = []
    for _ in range(count):
        sample = generator.valid()
        result = decoder.decode(sample.payload)
        assert result.error is None, (result.error, sample.fields)
        assert result.consumed_bytes == len(sample.payload)
        samples.append(sample.fields)
    return samples


def test_demo_messages_decode() -> None:
    samples = _decodes_all(DEMO / "demo_protocol.ksy", DEMO / "generated" / "demo_protocol.py")
    assert all(s["num_samples"] <= 3 and len(s["samples"]) == s["num_samples"] for s in samples)
    assert {s["header"]["message_type"] for s in samples} == {1, 2, 3}  # enum values only
    assert all(("extension" in s) == (s["header"]["version"] >= 2) for s in samples)


def test_nested_bitfield_messages_decode() -> None:
    samples = _decodes_all(DEMO / "nested_bitfields.ksy", DEMO / "generated" / "root.py", count=100)
    assert all(s["dock_count"] <= 3 and len(s["docks"]) == s["dock_count"] for s in samples)
    assert all(len(shelf["parcels"]) == shelf["parcel_count"]
               for s in samples for aisle in s["aisles"] for shelf in aisle["shelves"])


@requires_compiler
def test_switches_validity_strings_and_eos_decode(tmp_path: Path) -> None:
    # The full path, as the product calls it: on Windows the compiler is a .bat, which
    # starting it by its bare name does not find.
    compiler = find_compiler()
    assert compiler is not None
    compiled = compile_python(FEATURES, compiler, tmp_path)
    assert compiled.ok, compiled.output
    samples = _decodes_all(FEATURES, tmp_path / "generator_features.py", count=300)
    assert {s["kind"] for s in samples} == {1, 2}
    assert all(1 <= s["version"] <= 3 and s["header"]["mode"] in (5, 7) for s in samples)
    assert all(("extra" in s) == (s["version"] >= 2) for s in samples)
    assert all(len(s["groups"]) == s["header"]["count"] for s in samples)


def test_fixed_values_win_and_unmatched_paths_are_reported() -> None:
    generator = KsySampleGenerator(DEMO / "demo_protocol.ksy", seed=2, fixed={
        ("num_samples",): 2, ("status", "mode"): "running", ("samples", "*", "value"): -7,
        ("no_such",): 1})
    sample = generator.valid()
    assert sample.fields["num_samples"] == 2 and len(sample.fields["samples"]) == 2
    assert sample.fields["status"]["mode"] == 2
    assert [s["value"] for s in sample.fields["samples"]] == [-7, -7]
    assert generator.unmatched() == [("no_such",)]


def test_choose_gives_values_and_sizes_up_to_max_count() -> None:
    seen: list[Leaf] = []

    def choose(leaf: Leaf) -> object:
        seen.append(leaf)
        return {("header", "version"): 1, ("num_samples",): 2, ("num_tags",): 99}.get(leaf.path)

    sample = KsySampleGenerator(DEMO / "demo_protocol.ksy", max_count=3, seed=3, choose=choose).valid()
    assert sample.fields["header"]["version"] == 1 and "extension" not in sample.fields
    # Sizes are asked for with the largest size allowed; a larger one is not taken.
    sizes = {leaf.path: leaf for leaf in seen if leaf.layout}
    assert set(sizes) == {("header", "version"), ("num_samples",), ("num_tags",)}  # read by an if, sizes
    assert (sizes[("num_samples",)].minimum, sizes[("num_samples",)].maximum) == (0, 3)
    assert len(sample.fields["samples"]) == 2 and len(sample.fields["tags"]) <= 3
    mode = next(leaf for leaf in seen if leaf.path == ("status", "mode"))
    assert mode.kind == "enum" and mode.enum_values == (0, 1, 2, 3) and mode.maximum == 7


def test_the_same_seed_gives_the_same_messages() -> None:
    first = KsySampleGenerator(DEMO / "demo_protocol.ksy", seed=9)
    second = KsySampleGenerator(DEMO / "demo_protocol.ksy", seed=9)
    assert [first.valid().payload for _ in range(5)] == [second.valid().payload for _ in range(5)]


@pytest.mark.parametrize(("snippet", "message"), [
    ("  - id: a\n    type: u1\n    repeat: until\n    repeat-until: _ == 0\n", "a: 'repeat: until' is not supported"),
    ("  - id: a\n    size: 4\n    process: xor(1)\n", "a: 'process' is not supported"),
    ("  - id: a\n    type: u1\n  - id: b\n    type: u1\n    if: 'a > 1 ? true : false'\n", "uses '? :'"),
    ("  - id: a\n    type: u2\n", "no byte order"),
    ("  - id: a\n    type: missing_type\n", "unknown type missing_type"),
])
def test_unsupported_constructs_are_named(tmp_path: Path, snippet: str, message: str) -> None:
    schema = tmp_path / "x.ksy"
    endian = "" if "byte order" in message else "  endian: be\n"
    schema.write_text(f"meta:\n  id: x\n{endian}seq:\n{snippet}", encoding="utf-8")
    with pytest.raises(GenerationError, match=message.replace("?", r"\?").replace("(", r"\(")):
        KsySampleGenerator(schema, seed=1).valid()


def test_positioned_instances_and_parameters_are_refused(tmp_path: Path) -> None:
    schema = tmp_path / "x.ksy"
    schema.write_text("meta:\n  id: x\nseq:\n  - id: a\n    type: u1\ninstances:\n  later:\n    pos: 10\n"
                      "    type: u1\n", encoding="utf-8")
    with pytest.raises(GenerationError, match="later: positioned instances are not supported"):
        KsySampleGenerator(schema).valid()
    schema.write_text("meta:\n  id: x\nseq:\n  - id: a\n    type: t(3)\ntypes:\n  t:\n    params:\n"
                      "      - id: n\n    seq:\n      - id: b\n        type: u1\n", encoding="utf-8")
    with pytest.raises(GenerationError):
        KsySampleGenerator(schema).valid()


def test_schema_contents_give_the_same_messages_as_the_file_and_stay_unchanged() -> None:
    import copy

    from sirr.protocols.schema import read_schema

    document = read_schema(DEMO / "demo_protocol.ksy")
    before = copy.deepcopy(document)
    from_file = KsySampleGenerator(DEMO / "demo_protocol.ksy", max_count=20, seed=4)
    from_contents = KsySampleGenerator(document, max_count=20, seed=4)
    assert [from_file.valid().payload for _ in range(5)] == [from_contents.valid().payload for _ in range(5)]
    assert document == before


# A message larger than a datagram is refused as soon as it is larger -----------------------------

LARGE_NESTED = {("aisle_count",): 40, ("aisles", "*", "shelf_count"): 40,
                ("aisles", "*", "shelves", "*", "parcel_count"): 40}


def test_a_message_larger_than_a_datagram_is_refused_at_once() -> None:
    """nested_bitfields with 40 aisles of 40 shelves of 40 parcels would be about 256,000 bytes; the
    generator stops as soon as it has made more than 65,507 bytes, not after making it whole."""
    import time

    began = time.perf_counter()
    with pytest.raises(GenerationError) as refused:
        KsySampleGenerator(DEMO / "nested_bitfields.ksy", seed=0, fixed=LARGE_NESTED).valid()
    assert time.perf_counter() - began < 5
    assert str(refused.value) == ("the message is larger than 65,507 bytes (the most a UDP datagram "
                                  "holds); use --max-count or --set to make arrays smaller")


def _schema(tmp_path: Path, seq: str, inner: int = 10000) -> Path:
    schema = tmp_path / "x.ksy"
    schema.write_text("meta:\n  id: x\n  endian: be\nseq:\n" + seq +
                      f"types:\n  t:\n    seq:\n      - id: b\n        size: {inner}\n", encoding="utf-8")
    return schema


@pytest.mark.parametrize("seq", [
    "  - id: a\n    size: 2000000000\n",  # bytes: refused before they are made
    "  - id: a\n    type: str\n    size: 2000000000\n    encoding: ASCII\n",  # text too
    "  - id: a\n    type: t\n    size: 2000000000\n",  # the padding of a substream too
    "  - id: a\n    type: t\n    size: 70000\n    repeat: expr\n    repeat-expr: 3\n",
    "  - id: a\n    type: t\n    repeat: expr\n    repeat-expr: 10000\n",  # 10,000 x 10,000 bytes
    "  - id: a\n    type: b3\n    repeat: expr\n    repeat-expr: 10000\n  - id: c\n    type: t\n"
    "    repeat: expr\n    repeat-expr: 10000\n",  # bits, then substreams in a row
])
def test_each_way_of_writing_stops_when_the_message_is_too_large(tmp_path: Path, seq: str) -> None:
    import time

    began = time.perf_counter()
    with pytest.raises(GenerationError, match="the message is larger than 65,507 bytes"):
        KsySampleGenerator(_schema(tmp_path, seq), seed=1).valid()
    assert time.perf_counter() - began < 5


@pytest.mark.parametrize(("seq", "inner"), [
    ("  - id: a\n    size: {n}\n", 1),  # bytes up to the limit
    ("  - id: h\n    type: u1\n  - id: a\n    type: t\n    size: {m}\n", 1),  # a sized substream up to it
    ("  - id: h\n    type: b4\n  - id: a\n    type: t\n", "{m}"),  # a byte of bits, then a substream
])
def test_a_message_of_exactly_a_datagram_is_made_one_byte_more_is_not(tmp_path: Path, seq: str,
                                                                     inner: int | str) -> None:
    for extra in (0, 1):
        n, m = 65507 + extra, 65506 + extra
        schema = _schema(tmp_path, seq.format(n=n, m=m), int(str(inner).format(m=m)))
        if extra:
            with pytest.raises(GenerationError, match="larger than 65,507 bytes"):
                KsySampleGenerator(schema, seed=1).valid()
        else:
            assert len(KsySampleGenerator(schema, seed=1).valid().payload) == 65507


# The samples of the check before start, as the generator made them before the early stop (seeds 0
# to 9, each max_count of SAMPLE_COUNTS that was not refused): a SHA-256 over their lengths and bytes.
_SAMPLES_BEFORE = {
    ("demo_protocol.ksy", 3): "ea35a9122bf66f57",
    ("demo_protocol.ksy", 20): "7537b4df230f43b2",
    ("demo_protocol.ksy", 200): "9cdcd00c42977212",
    ("nested_bitfields.ksy", 3): "77c39e660984bba2",  # made by the generator with the early stop
    ("telemetry_message.expected.ksy", 3): "b4b1fa21d3eb02f9",
    ("telemetry_message.expected.ksy", 20): "da68d041434371f4",
    ("telemetry_message.expected.ksy", 200): "dfee33a2c7818e67",
    ("generator_features.ksy", 3): "f3299be3fb3b5594",
    ("generator_features.ksy", 20): "797aa9c4d9bf120e",
    ("generator_features.ksy", 200): "2cf6099a53dd3972",
}


def test_the_samples_of_the_check_are_the_same_as_before_the_early_stop() -> None:
    import hashlib

    folders = {"demo_protocol.ksy": DEMO, "nested_bitfields.ksy": DEMO, "generator_features.ksy": FEATURES.parent,
               "telemetry_message.expected.ksy": PROJECT_ROOT / "tests" / "fixtures" / "imhex"}
    for (name, max_count), expected in _SAMPLES_BEFORE.items():
        digest = hashlib.sha256()
        for seed in range(10):
            payload = KsySampleGenerator(folders[name] / name, max_count, seed).valid().payload
            digest.update(len(payload).to_bytes(4, "big") + payload)
        assert digest.hexdigest()[:16] == expected, (name, max_count)


def test_the_check_of_demo_and_nested_bitfields_gives_the_same_result_fast() -> None:
    """The check of these two on one port finishes quickly and finds no conflict, in both orders."""
    import time

    from sirr.protocols.recognition import recognition
    from sirr.run.shared import CheckResult, check_shared_port

    names = ["demo", "nested_bitfields"]
    schemas = [DEMO / "demo_protocol.ksy", DEMO / "nested_bitfields.ksy"]
    decoders = [KaitaiDecoder(load_parser_class(DEMO / "generated" / parser), whole=True)
                for parser in ("demo_protocol.py", "root.py")]
    recognized = [recognition(schema) for schema in schemas]
    for order in ((0, 1), (1, 0)):
        began = time.perf_counter()
        result = check_shared_port(5005, [names[i] for i in order], [decoders[i] for i in order],
                                   [recognized[i].has_id for i in order], [schemas[i] for i in order],
                                   [recognized[i] for i in order])
        assert time.perf_counter() - began < 20
        assert result == CheckResult(None, (), (None, None))
