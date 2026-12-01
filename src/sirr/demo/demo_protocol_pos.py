# This is a generated file! Please edit source .ksy file and use kaitai-struct-compiler to rebuild
# type: ignore

import kaitaistruct
from kaitaistruct import KaitaiStruct, KaitaiStream, BytesIO
from enum import IntEnum
import collections


if getattr(kaitaistruct, 'API_VERSION', (0, 9)) < (0, 11):
    raise Exception("Incompatible Kaitai Struct Python API: 0.11 or later is required, but you have %s" % (kaitaistruct.__version__))

class DemoProtocol(KaitaiStruct):
    """Synthetic, non-confidential message format used for development and
    automated tests. It exercises big-endian integers, nested structures,
    count-based dynamic arrays, MSB-first bitfields, enums, fixed-size
    character arrays, conditional fields and value instances.
    """

    class MessageType(IntEnum):
        telemetry = 1
        status = 2
        heartbeat = 3

    class OperatingMode(IntEnum):
        idle = 0
        standby = 1
        running = 2
        fault = 3

    class SampleKind(IntEnum):
        temperature = 1
        pressure = 2
        voltage = 3
    SEQ_FIELDS = ["header", "status", "device_name", "extension", "num_samples", "samples", "num_tags", "tags"]
    def __init__(self, _io, _parent=None, _root=None):
        super(DemoProtocol, self).__init__(_io)
        self._parent = _parent
        self._root = _root or self
        self._debug = collections.defaultdict(dict)
        self._read()

    def _read(self):
        self._debug['header']['start'] = self._io.pos()
        self.header = DemoProtocol.Header(self._io, self, self._root)
        self._debug['header']['end'] = self._io.pos()
        self._debug['status']['start'] = self._io.pos()
        self._raw_status = self._io.read_bytes(1)
        _io__raw_status = KaitaiStream(BytesIO(self._raw_status))
        self.status = DemoProtocol.StatusFlags(_io__raw_status, self, self._root)
        self._debug['status']['end'] = self._io.pos()
        self._debug['device_name']['start'] = self._io.pos()
        self.device_name = (KaitaiStream.bytes_strip_right(self._io.read_bytes(8), 0)).decode(u"ASCII")
        self._debug['device_name']['end'] = self._io.pos()
        if self.header.version >= 2:
            pass
            self._debug['extension']['start'] = self._io.pos()
            self.extension = self._io.read_u2be()
            self._debug['extension']['end'] = self._io.pos()

        self._debug['num_samples']['start'] = self._io.pos()
        self.num_samples = self._io.read_u2be()
        self._debug['num_samples']['end'] = self._io.pos()
        self._debug['samples']['start'] = self._io.pos()
        self._debug['samples']['arr'] = []
        self.samples = []
        for i in range(self.num_samples):
            self._debug['samples']['arr'].append({'start': self._io.pos()})
            self.samples.append(DemoProtocol.Sample(self._io, self, self._root))
            self._debug['samples']['arr'][i]['end'] = self._io.pos()

        self._debug['samples']['end'] = self._io.pos()
        self._debug['num_tags']['start'] = self._io.pos()
        self.num_tags = self._io.read_u1()
        self._debug['num_tags']['end'] = self._io.pos()
        self._debug['tags']['start'] = self._io.pos()
        self._debug['tags']['arr'] = []
        self.tags = []
        for i in range(self.num_tags):
            self._debug['tags']['arr'].append({'start': self._io.pos()})
            self.tags.append(self._io.read_u2be())
            self._debug['tags']['arr'][i]['end'] = self._io.pos()

        self._debug['tags']['end'] = self._io.pos()


    def _fetch_instances(self):
        pass
        self.header._fetch_instances()
        self.status._fetch_instances()
        if self.header.version >= 2:
            pass

        for i in range(len(self.samples)):
            pass
            self.samples[i]._fetch_instances()

        for i in range(len(self.tags)):
            pass


    class Header(KaitaiStruct):
        SEQ_FIELDS = ["magic", "version", "message_type", "sequence", "timestamp_ms"]
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.Header, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._debug = collections.defaultdict(dict)
            self._read()

        def _read(self):
            self._debug['magic']['start'] = self._io.pos()
            self.magic = self._io.read_bytes(2)
            self._debug['magic']['end'] = self._io.pos()
            if not self.magic == b"\x44\x4D":
                raise kaitaistruct.ValidationNotEqualError(b"\x44\x4D", self.magic, self._io, u"/types/header/seq/0")
            self._debug['version']['start'] = self._io.pos()
            self.version = self._io.read_u1()
            self._debug['version']['end'] = self._io.pos()
            self._debug['message_type']['start'] = self._io.pos()
            self.message_type = KaitaiStream.resolve_enum(DemoProtocol.MessageType, self._io.read_u1())
            self._debug['message_type']['end'] = self._io.pos()
            self._debug['sequence']['start'] = self._io.pos()
            self.sequence = self._io.read_u4be()
            self._debug['sequence']['end'] = self._io.pos()
            self._debug['timestamp_ms']['start'] = self._io.pos()
            self.timestamp_ms = self._io.read_u8be()
            self._debug['timestamp_ms']['end'] = self._io.pos()


        def _fetch_instances(self):
            pass


    class Sample(KaitaiStruct):
        SEQ_FIELDS = ["channel", "kind", "value", "position"]
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.Sample, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._debug = collections.defaultdict(dict)
            self._read()

        def _read(self):
            self._debug['channel']['start'] = self._io.pos()
            self.channel = self._io.read_u1()
            self._debug['channel']['end'] = self._io.pos()
            self._debug['kind']['start'] = self._io.pos()
            self.kind = KaitaiStream.resolve_enum(DemoProtocol.SampleKind, self._io.read_u1())
            self._debug['kind']['end'] = self._io.pos()
            self._debug['value']['start'] = self._io.pos()
            self.value = self._io.read_s4be()
            self._debug['value']['end'] = self._io.pos()
            self._debug['position']['start'] = self._io.pos()
            self.position = DemoProtocol.Vector(self._io, self, self._root)
            self._debug['position']['end'] = self._io.pos()


        def _fetch_instances(self):
            pass
            self.position._fetch_instances()


    class StatusFlags(KaitaiStruct):
        SEQ_FIELDS = ["mode", "active", "fault", "reserved"]
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.StatusFlags, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._debug = collections.defaultdict(dict)
            self._read()

        def _read(self):
            self._debug['mode']['start'] = self._io.pos()
            self.mode = KaitaiStream.resolve_enum(DemoProtocol.OperatingMode, self._io.read_bits_int_be(3))
            self._debug['mode']['end'] = self._io.pos()
            self._debug['active']['start'] = self._io.pos()
            self.active = self._io.read_bits_int_be(1) != 0
            self._debug['active']['end'] = self._io.pos()
            self._debug['fault']['start'] = self._io.pos()
            self.fault = self._io.read_bits_int_be(1) != 0
            self._debug['fault']['end'] = self._io.pos()
            self._debug['reserved']['start'] = self._io.pos()
            self.reserved = self._io.read_bits_int_be(3)
            self._debug['reserved']['end'] = self._io.pos()


        def _fetch_instances(self):
            pass


    class Vector(KaitaiStruct):
        SEQ_FIELDS = ["x", "y"]
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.Vector, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._debug = collections.defaultdict(dict)
            self._read()

        def _read(self):
            self._debug['x']['start'] = self._io.pos()
            self.x = self._io.read_f4be()
            self._debug['x']['end'] = self._io.pos()
            self._debug['y']['start'] = self._io.pos()
            self.y = self._io.read_f4be()
            self._debug['y']['end'] = self._io.pos()


        def _fetch_instances(self):
            pass


    @property
    def is_heartbeat(self):
        if hasattr(self, '_m_is_heartbeat'):
            return self._m_is_heartbeat

        self._m_is_heartbeat = self.header.message_type == DemoProtocol.MessageType.heartbeat
        return getattr(self, '_m_is_heartbeat', None)


