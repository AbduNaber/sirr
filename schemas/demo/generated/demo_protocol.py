# This is a generated file! Please edit source .ksy file and use kaitai-struct-compiler to rebuild
# type: ignore

import kaitaistruct
from kaitaistruct import KaitaiStruct, KaitaiStream, BytesIO
from enum import IntEnum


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
    def __init__(self, _io, _parent=None, _root=None):
        super(DemoProtocol, self).__init__(_io)
        self._parent = _parent
        self._root = _root or self
        self._read()

    def _read(self):
        self.header = DemoProtocol.Header(self._io, self, self._root)
        self._raw_status = self._io.read_bytes(1)
        _io__raw_status = KaitaiStream(BytesIO(self._raw_status))
        self.status = DemoProtocol.StatusFlags(_io__raw_status, self, self._root)
        self.device_name = (KaitaiStream.bytes_strip_right(self._io.read_bytes(8), 0)).decode(u"ASCII")
        if self.header.version >= 2:
            pass
            self.extension = self._io.read_u2be()

        self.num_samples = self._io.read_u2be()
        self.samples = []
        for i in range(self.num_samples):
            self.samples.append(DemoProtocol.Sample(self._io, self, self._root))

        self.num_tags = self._io.read_u1()
        self.tags = []
        for i in range(self.num_tags):
            self.tags.append(self._io.read_u2be())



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
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.Header, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.magic = self._io.read_bytes(2)
            if not self.magic == b"\x44\x4D":
                raise kaitaistruct.ValidationNotEqualError(b"\x44\x4D", self.magic, self._io, u"/types/header/seq/0")
            self.version = self._io.read_u1()
            self.message_type = KaitaiStream.resolve_enum(DemoProtocol.MessageType, self._io.read_u1())
            self.sequence = self._io.read_u4be()
            self.timestamp_ms = self._io.read_u8be()


        def _fetch_instances(self):
            pass


    class Sample(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.Sample, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.channel = self._io.read_u1()
            self.kind = KaitaiStream.resolve_enum(DemoProtocol.SampleKind, self._io.read_u1())
            self.value = self._io.read_s4be()
            self.position = DemoProtocol.Vector(self._io, self, self._root)


        def _fetch_instances(self):
            pass
            self.position._fetch_instances()


    class StatusFlags(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.StatusFlags, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.mode = KaitaiStream.resolve_enum(DemoProtocol.OperatingMode, self._io.read_bits_int_be(3))
            self.active = self._io.read_bits_int_be(1) != 0
            self.fault = self._io.read_bits_int_be(1) != 0
            self.reserved = self._io.read_bits_int_be(3)


        def _fetch_instances(self):
            pass


    class Vector(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(DemoProtocol.Vector, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.x = self._io.read_f4be()
            self.y = self._io.read_f4be()


        def _fetch_instances(self):
            pass


    @property
    def is_heartbeat(self):
        if hasattr(self, '_m_is_heartbeat'):
            return self._m_is_heartbeat

        self._m_is_heartbeat = self.header.message_type == DemoProtocol.MessageType.heartbeat
        return getattr(self, '_m_is_heartbeat', None)


