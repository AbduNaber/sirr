"""The size pre-check of a shared port .

Before the dispatcher decodes a datagram with each protocol of the port, it leaves out
the protocols whose schema fixes a size that is not the size of the datagram. These
tests hold that the fixed size is exact (``Recognition.fixed_size``), that the check
before start confirms it with samples, and that the selection is the same as when each
protocol decodes each datagram (the earlier dispatcher, kept here as the
reference), for many datagrams and many sets of protocols on the port.
"""

from __future__ import annotations

import queue
import random
import shutil
import struct
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from sirr.core import DecodedPacket, MonitorState, passed_id_checks, rejection, select_protocol
from sirr.decoding import DecodeResult, KaitaiDecoder, TechnicalError, load_parser_class
from sirr.decoding.normalizer import normalize
from sirr.network import RawPacket
from sirr.protocols.add import add_protocol
from sirr.protocols.library import DataFolder, protocol_parser
from sirr.protocols.recognition import Recognition, recognition
from sirr.run.shared import AMBIGUOUS, UNMATCHED, SharedPort, check_shared_port

requires_compiler = pytest.mark.skipif(shutil.which("kaitai-struct-compiler") is None,
                                       reason="Kaitai Struct compiler is not installed")


def _schema(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "s.ksy"
    path.write_text(text, encoding="utf-8")
    return path


# The fixed size: exact, or None ----------------------------------------------------------


class TestFixedSize:
    def test_a_user_type_goes_on_in_the_byte_where_the_read_before_it_stopped(self, tmp_path: Path) -> None:
        """The generated parser reads a user type from the same stream: 4 bits, then a type
        of 4 bits, then a byte read take 2 bytes, not 3."""
        schema = _schema(tmp_path, """
meta: {id: s, endian: be}
seq:
  - {id: a, type: b4}
  - {id: n, type: inner}
  - {id: c, type: u1}
types:
  inner:
    seq:
      - {id: x, type: b4}
""")
        assert recognition(schema).fixed_size == recognition(schema).exact_size == 2

    def test_what_a_user_type_reads_depends_on_where_in_a_byte_it_starts(self, tmp_path: Path) -> None:
        # pair: b4 then u1. From bit 0: 4 bits, align, 8 bits = 2 bytes; from bit 4: 1 byte
        # ends the first, then 8 bits. Three pairs after b4: 4 -> 16 -> 32 -> 48 bits.
        schema = _schema(tmp_path, """
meta: {id: s}
seq:
  - {id: a, type: b4}
  - {id: pairs, type: pair, repeat: expr, repeat-expr: 3}
types:
  pair:
    seq:
      - {id: x, type: b4}
      - {id: y, type: u1}
""")
        assert recognition(schema).exact_size == 6

    def test_nothing_repeated_zero_times_aligns(self, tmp_path: Path) -> None:
        schema = _schema(tmp_path, """
meta: {id: s}
seq:
  - {id: a, type: b4}
  - {id: none, type: u1, repeat: expr, repeat-expr: 0}
  - {id: b, type: b4}
""")
        assert recognition(schema).exact_size == 1

    def test_a_local_type_is_found_before_a_root_type_of_the_same_name(self, tmp_path: Path) -> None:
        schema = _schema(tmp_path, """
meta: {id: s}
seq:
  - {id: outer, type: outer}
types:
  outer:
    seq:
      - {id: inner, type: body}
    types:
      body:
        seq:
          - {id: x, type: u4}
  body:
    seq:
      - {id: x, type: u8}
""")
        assert recognition(schema).exact_size == 4

    def test_a_parse_instance_makes_the_size_variable(self, tmp_path: Path) -> None:
        """A parse instance can move the position where the message ends; a value instance
        reads nothing."""
        text = """
meta: {id: s}
seq:
  - {id: a, type: u4}
instances:
  doubled: {value: a * 2}
"""
        assert recognition(_schema(tmp_path, text)).exact_size == 4
        assert recognition(_schema(tmp_path, text + "  b: {pos: 2, type: u1}\n")).exact_size is None
        found = recognition(_schema(tmp_path, text + "  c: {type: u1}\n"))
        assert found.exact_size is None and found.fixed_size == 4  # shown as before

    def test_a_fill_of_repeated_bytes_is_exact_only_after_a_part_of_fixed_size(self, tmp_path: Path) -> None:
        """Repeated ``20 - _io.pos`` times after a longer part, none is read: the message is
        longer than 20 bytes. ``size: 20 - _io.pos`` fails there instead."""
        variable = "  - {id: n, type: u1}\n  - {id: items, type: u1, repeat: expr, repeat-expr: n}\n"
        fixed = "  - {id: n, type: u4}\n"
        repeated = "  - {id: fill, type: u1, repeat: expr, repeat-expr: 20 - _io.pos}\n"
        sized = "  - {id: fill, size: 20 - _io.pos}\n"
        for before, fill, exact in ((variable, repeated, None), (fixed, repeated, 20),
                                    (variable, sized, 20), (fixed, sized, 20)):
            found = recognition(_schema(tmp_path, f"meta: {{id: s}}\nseq:\n{before}{fill}"))
            assert (found.fixed_size, found.exact_size) == (20, exact)
        bits = "  - {id: a, type: b4}\n  - {id: fill, type: u1, repeat: expr, repeat-expr: 1 - _io.pos}\n" \
               "  - {id: b, type: b4}\n"
        assert recognition(_schema(tmp_path, f"meta: {{id: s}}\nseq:\n{bits}")).exact_size == 1  # none read

    @pytest.mark.parametrize("attribute", [
        "{id: tail, size: _io.size - 2}",
        "{id: rest, type: u1, repeat: eos}",
        "{id: until, type: u1, repeat: until, repeat-until: _ == 0}",
        "{id: text, type: strz, encoding: ASCII}",
        "{id: part, type: other(2)}",
        "{id: imported, type: other::thing}",
        "{id: few, type: u1, repeat: expr, repeat-expr: '3'}",
    ])
    def test_sizes_the_schema_alone_does_not_fix(self, tmp_path: Path, attribute: str) -> None:
        schema = _schema(tmp_path, f"meta: {{id: s}}\nseq:\n  - {{id: n, type: u1}}\n  - {attribute}\n")
        assert recognition(schema).fixed_size is None and recognition(schema).exact_size is None


# The protocols of the equivalence test ----------------------------------------------------

# name: (.ksy, exact size). Same fixed sizes (10), ID checks at the start and at the end,
# variable sizes with and without an ID check, bits in a nested type, fills up to a byte,
# a parse instance.
PROTOCOLS: dict[str, tuple[str, int | None]] = {
    "id_a": ("""seq:
  - {id: kind, type: u1, valid: 1}
  - {id: a, type: u4}
  - {id: b, type: u4}
  - {id: c, type: u1}
""", 10),
    "id_b": ("""seq:
  - {id: kind, type: u1, valid: 2}
  - {id: x, type: u2}
  - {id: y, type: u2}
  - {id: z, type: u4}
  - {id: w, type: u1}
""", 10),
    "plain_c": ("""seq:
  - {id: p, type: u4}
  - {id: q, type: u4}
  - {id: r, type: u2}
""", 10),
    "plain_d": ("""seq:
  - {id: first, type: u8}
  - {id: second, type: u8}
""", 16),
    "var_e": ("""seq:
  - {id: kind, type: u1, valid: 5}
  - {id: n, type: u1}
  - {id: items, type: u2, repeat: expr, repeat-expr: n}
""", None),
    "var_f": ("""seq:
  - {id: n, type: u1}
  - {id: items, type: u4, repeat: expr, repeat-expr: n}
""", None),
    "bits_g": ("""seq:
  - {id: a, type: b4}
  - {id: n, type: inner}
  - {id: c, type: u1}
  - {id: d, type: u2}
types:
  inner:
    seq:
      - {id: x, type: b4}
""", 4),
    "tail_h": ("""seq:
  - {id: body, type: u8}
  - {id: pad, type: u2}
  - {id: tag, type: u2, valid: 0x4848}
""", 12),
    "fill_i": ("""seq:
  - {id: kind, type: u1, valid: 9}
  - {id: n, type: u1, valid: {max: 18}}
  - {id: items, type: u1, repeat: expr, repeat-expr: n}
  - {id: fill, size: 20 - _io.pos}
""", 20),
    "inst_j": ("""seq:
  - {id: a, type: u2}
  - {id: b, type: u4}
instances:
  peek: {pos: 1, type: u1}
""", None),
    "fill_k": ("""seq:
  - {id: n, type: u1}
  - {id: items, type: u1, repeat: expr, repeat-expr: n}
  - {id: fill, type: u1, repeat: expr, repeat-expr: 12 - _io.pos}
""", None),  # shown as 12 bytes; a longer list makes a longer message
    "fill_l": ("""seq:
  - {id: kind, type: u1, valid: 11}
  - {id: a, type: u2}
  - {id: fill, type: u1, repeat: expr, repeat-expr: 8 - _io.pos}
""", 8),
}
ID_VALUES = (1, 2, 5, 9, 11, 0x48)


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[KaitaiDecoder, Recognition, Path]]:
    """The protocols, added with the normal ``sirr protocol add`` path."""
    data = DataFolder(tmp_path_factory.mktemp("data") / "SIRR-Data")
    data.ensure()
    sources = tmp_path_factory.mktemp("sources")
    found = {}
    for name, (seq, _) in PROTOCOLS.items():
        source = sources / f"{name}.ksy"
        source.write_text(f"meta:\n  id: {name}\n  endian: be\n  bit-endian: be\n{seq}", encoding="utf-8")
        result = add_protocol(data, source)
        assert result.ok, result.lines
        folder = data.protocol_folder(name)
        schema = folder / f"{name}.ksy"
        found[name] = (KaitaiDecoder(load_parser_class(protocol_parser(folder)), whole=True),
                       recognition(schema), schema)
    return found


def _datagrams(installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]]) -> list[bytes]:
    """Valid messages of each protocol; cut, with bytes added, with each ID value; random
    bytes of every length up to 40, the fixed sizes among them."""
    from sirr.send.ksy_sample import GenerationError, KsySampleGenerator

    chance = random.Random(71)
    valid: list[bytes] = []
    for _, _, schema in installed.values():
        for max_count in (3, 20):
            for seed in range(8):
                try:
                    valid.append(KsySampleGenerator(schema, max_count, seed).valid().payload)
                except GenerationError:  # inst_j: any 6 bytes, among the random ones below
                    break
    datagrams = list(valid)
    for payload in valid:
        if payload:
            datagrams.append(payload[:chance.randrange(len(payload))])  # cut
        datagrams.append(payload + bytes(chance.randrange(256) for _ in range(chance.randint(1, 6))))
        if payload:
            changed = bytearray(payload)
            changed[0] = chance.choice(ID_VALUES)
            datagrams.append(bytes(changed))
            longer = bytearray(payload + b"\x00\x00")
            longer[-4:-2] = b"HH"  # the ID of tail_h, at its place in a longer datagram
            datagrams.append(bytes(longer))
    for length in range(41):
        for _ in range(3):
            body = bytearray(chance.randrange(256) for _ in range(length))
            if body and chance.random() < 0.5:
                body[0] = chance.choice(ID_VALUES)  # passes the first ID check of one
            datagrams.append(bytes(body))
    datagrams += [struct.pack(">BB", 9, 30) + bytes(18), struct.pack(">BB", 5, 200)]  # beyond the limits
    return datagrams


def _reference(names: Sequence[str], decoders: Sequence[KaitaiDecoder], recognized: Sequence[Recognition],
               payload: bytes, port: int) -> tuple[str | None, DecodeResult]:
    """The earlier dispatcher: each protocol decodes each datagram. The target
    (None: the unmatched session) and the decode result it gets."""
    results = [decoder.decode(payload) for decoder in decoders]
    has_id = [found.has_id for found in recognized]
    passed = [passed_id_checks(result, frozenset(found.places), tuple(path for path, _ in found.checks))
              for found, result in zip(recognized, results, strict=True)]
    selection = select_protocol(results, has_id, passed)
    if selection.index is None:
        reasons = "; ".join(f"{name}: {rejection(result)}" for name, result in zip(names, results, strict=True))
        what = "the protocol" if len(names) == 1 else "no protocol"
        verb = "does not read" if len(names) == 1 else "reads"
        error = TechnicalError(UNMATCHED, f"{what} on port {port} {verb} this datagram to its end ({reasons})")
        return None, DecodeResult(None, error, len(payload), 0)
    if selection.ambiguous:
        listed = [names[index] for index in (selection.index, *selection.others)]
        every = "all" if len(listed) > 2 else "both"
        joined = ", ".join(listed[:-1]) + f" and {listed[-1]}"
        text = (f"this datagram passes the ID checks of {every} {joined}, and fails later in each"
                if selection.broken else f"{joined} {every} read this datagram to its end, and no ID check decides")
        return None, DecodeResult(None, TechnicalError(AMBIGUOUS, text), len(payload), 0)
    return names[selection.index], results[selection.index]


def _outcome(target: str | None, result: DecodeResult) -> tuple[Any, ...]:
    """What the session of the target records from it."""
    tree = (normalize(result.message) if result.message is not None
            else normalize(result.partial, partial=True) if result.partial is not None else None)
    return target, result.error, result.payload_size, result.consumed_bytes, tree


class _Counted:
    """A decoder that counts its decodes."""

    def __init__(self, decoder: KaitaiDecoder) -> None:
        self.decoder = decoder
        self.count = 0
        self.whole = decoder.whole

    def decode(self, payload: bytes) -> DecodeResult:
        self.count += 1
        return self.decoder.decode(payload)


def _port(names: Sequence[str], installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]],
          sizes: bool = True) -> tuple[SharedPort, list[queue.Queue[object]], list[_Counted]]:
    port = SharedPort("127.0.0.1", 0, 10)
    queues: list[queue.Queue[object]] = [queue.Queue() for _ in range(len(names) + 1)]
    counted = []
    for name, packets in zip(names, queues, strict=False):
        decoder, found, _ = installed[name]
        counted.append(_Counted(decoder))
        port.member(name, counted[-1], found, packets, MonitorState(no_data_timeout=5),  # type: ignore[arg-type]
                    lambda packet: None)
    port.unmatched(queues[-1], MonitorState(no_data_timeout=5), lambda packet: None)
    if sizes:
        port.use_sizes([installed[name][1].exact_size for name in names])
    return port, queues, counted


def _dispatched(port: SharedPort, queues: Sequence[queue.Queue[object]], names: Sequence[str],
                payload: bytes) -> tuple[str | None, DecodeResult]:
    port._dispatch(RawPacket(payload, datetime.now(timezone.utc), "127.0.0.1", 9))
    got = [(index, packets.get_nowait()) for index, packets in enumerate(queues) if not packets.empty()]
    assert len(got) == 1
    index, item = got[0]
    assert isinstance(item, DecodedPacket) and item.packet.payload == payload  # the original payload
    return (names[index] if index < len(names) else None), item.decoded


@requires_compiler
class TestTheSameSelection:
    def test_the_fixed_sizes_are_those_of_the_schemas(
            self, installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]]) -> None:
        assert {name: found.exact_size for name, (_, found, _) in installed.items()} == {
            name: size for name, (_, size) in PROTOCOLS.items()}

    def test_the_same_as_when_each_protocol_decodes_each_datagram(
            self, installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]]) -> None:
        datagrams = _datagrams(installed)
        chance = random.Random(7)
        everything = list(PROTOCOLS)
        sets = [everything, everything[::-1],
                [n for n in everything if installed[n][1].has_id],
                [n for n in everything if not installed[n][1].has_id],
                ["id_a", "id_b", "plain_c"],  # one fixed size
                ["plain_c", "tail_h"], ["tail_h"], ["id_a"]]
        sets += [chance.sample(everything, chance.randint(2, 6)) for _ in range(10)]
        outcomes: set[tuple[str | None, str | None]] = set()
        decoded = reference_decodes = 0
        for names in sets:
            port, queues, counted = _port(names, installed)
            decoders = [installed[name][0] for name in names]
            recognized = [installed[name][1] for name in names]
            for payload in datagrams:
                expected = _reference(names, decoders, recognized, payload, port.port)
                got = _dispatched(port, queues, names, payload)
                assert _outcome(*got) == _outcome(*expected), (names, payload.hex())
                outcomes.add((got[0], got[1].error.kind if got[1].error is not None else None))
            decoded += sum(decoder.count for decoder in counted)
            reference_decodes += len(datagrams) * len(names)
        # Every way of the selection was tried: each protocol got messages, broken ones too,
        # and datagrams were unmatched and ambiguous.
        assert {target for target, _ in outcomes} == {*everything, None}
        kinds = {kind for _, kind in outcomes}
        assert {None, UNMATCHED, AMBIGUOUS, "BytesLeft", "EndOfStreamError"} <= kinds
        # Fewer decodes, though most of these datagrams are no message: an unmatched one is
        # decoded by each protocol, for the reasons of its record.
        assert decoded < reference_decodes

    def test_a_message_of_a_fixed_size_is_decoded_by_the_protocols_of_that_size(
            self, installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]]) -> None:
        names = ["id_a", "id_b", "plain_d", "bits_g", "tail_h", "fill_i", "var_e"]
        port, queues, counted = _port(names, installed)
        message = struct.pack(">BIIB", 1, 2, 3, 4)  # id_a, 10 bytes: id_b and var_e (variable) too
        assert _dispatched(port, queues, names, message)[0] == "id_a"
        assert [decoder.count for decoder in counted] == [1, 1, 0, 0, 0, 0, 1]
        message = bytes(8) + b"\x00\x00HH"  # tail_h: has an ID check, nothing else is 12 bytes
        assert _dispatched(port, queues, names, message)[0] == "tail_h"
        assert [decoder.count for decoder in counted] == [1, 1, 0, 0, 1, 0, 2]
        # plain_d has no ID check: the protocols with one are decoded to see whether the
        # datagram is a broken message of one of them (D-17).
        assert _dispatched(port, queues, names, bytes(16))[0] == "plain_d"
        assert [decoder.count for decoder in counted] == [2, 2, 1, 0, 2, 1, 3]

    def test_without_sizes_each_protocol_decodes_each_datagram(
            self, installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]]) -> None:
        names = list(PROTOCOLS)
        port, queues, counted = _port(names, installed, sizes=False)
        _dispatched(port, queues, names, bytes(10))
        assert [decoder.count for decoder in counted] == [1] * len(names)

    def test_a_decoder_that_ignores_bytes_left_is_not_left_out(
            self, installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]]) -> None:
        port = SharedPort("127.0.0.1", 0, 10)
        decoder = KaitaiDecoder(installed["id_a"][0].parser_class)  # not whole
        port.member("id_a", decoder, installed["id_a"][1], queue.Queue(), MonitorState(no_data_timeout=5),
                    lambda packet: None)
        port.use_sizes([10])
        assert port._members[0].size is None

    def test_the_check_before_start_confirms_the_sizes_with_samples(
            self, installed: dict[str, tuple[KaitaiDecoder, Recognition, Path]]) -> None:
        names = ["id_a", "plain_d", "var_e", "tail_h", "fill_i", "inst_j"]
        decoders = [installed[name][0] for name in names]
        recognized = [installed[name][1] for name in names]
        schemas = [installed[name][2] for name in names]
        has_id = [found.has_id for found in recognized]
        result = check_shared_port(5000, names, decoders, has_id, schemas, recognized)
        assert result.problem is None
        assert result.sizes == (10, 16, None, 12, 20, None)
        # A size the samples and the parser do not confirm is not used.
        wrong = [Recognition(found.checks, found.fixed_size, found.places,
                             11 if found.exact_size == 10 else found.exact_size) for found in recognized]
        assert check_shared_port(5000, names, decoders, has_id, schemas, wrong).sizes == (
            None, 16, None, 12, 20, None)


# The budget: the cost of the selection does not grow with the protocols of the port -----

# With different fixed sizes each datagram is decoded by one protocol, whatever their number:
# 20 protocols cost about what 2 cost (the size of each protocol is compared, a small part of
# one decode). Before the size pre-check each protocol decoded each datagram: 20 against 2 cost
# about 10 times more. Factor 2 leaves room for a slow or busy computer; costs below the
# floor count as the floor.
FEW, MANY = 2, 20
GROWTH = 2.0
FLOOR_SECONDS = 10e-6


@requires_compiler
@pytest.mark.performance
def test_the_cost_of_the_selection_does_not_grow_with_the_protocols(
        tmp_path_factory: pytest.TempPathFactory) -> None:
    from benchmark_shared import add_protocols, free_udp_port, monitors, packets, selection_cost

    data = DataFolder(tmp_path_factory.mktemp("data") / "SIRR-Data")
    data.ensure()
    costs = {}
    for count in (FEW, MANY):
        names = add_protocols(data, "fixed", "small", count)
        _, shared = monitors(data, names, free_udp_port())
        assert all(member.size is not None for member in shared._members)
        costs[count] = selection_cost(shared, packets("fixed", "small", count, 400))
    few, many = (max(costs[count], FLOOR_SECONDS) for count in (FEW, MANY))
    assert many <= GROWTH * few, f"{MANY} protocols: {costs[MANY] * 1e6:.1f} us, {FEW}: {costs[FEW] * 1e6:.1f} us"
