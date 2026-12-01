# This is a generated file! Please edit source .ksy file and use kaitai-struct-compiler to rebuild
# type: ignore

import kaitaistruct
from kaitaistruct import KaitaiStruct, KaitaiStream, BytesIO


if getattr(kaitaistruct, 'API_VERSION', (0, 9)) < (0, 11):
    raise Exception("Incompatible Kaitai Struct Python API: 0.11 or later is required, but you have %s" % (kaitaistruct.__version__))

class Root(KaitaiStruct):
    def __init__(self, _io, _parent=None, _root=None):
        super(Root, self).__init__(_io)
        self._parent = _parent
        self._root = _root or self
        self._read()

    def _read(self):
        self.header = Root.Header(self._io, self, self._root)
        self.dock_count = self._io.read_bits_int_be(6)
        self.docks = []
        for i in range(self.dock_count):
            self.docks.append(Root.Dock(self._io, self, self._root))

        self.aisle_count = self._io.read_bits_int_be(10)
        self.aisles = []
        for i in range(self.aisle_count):
            self.aisles.append(Root.Aisle(self._io, self, self._root))



    def _fetch_instances(self):
        pass
        self.header._fetch_instances()
        for i in range(len(self.docks)):
            pass
            self.docks[i]._fetch_instances()

        for i in range(len(self.aisles)):
            pass
            self.aisles[i]._fetch_instances()


    class Aisle(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(Root.Aisle, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.code = self._io.read_bits_int_be(7)
            self.cooled = self._io.read_bits_int_be(1) != 0
            self.shelf_count = self._io.read_bits_int_be(16)
            self.shelves = []
            for i in range(self.shelf_count):
                self.shelves.append(Root.Shelf(self._io, self, self._root))



        def _fetch_instances(self):
            pass
            for i in range(len(self.shelves)):
                pass
                self.shelves[i]._fetch_instances()



    class Climate(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(Root.Climate, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.heat = self._io.read_bits_int_be(7)
            self.humidity = self._io.read_bits_int_be(7)
            self.alarm = self._io.read_bits_int_be(2)


        def _fetch_instances(self):
            pass


    class Dock(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(Root.Dock, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.door = self._io.read_bits_int_be(5)
            self.ready = self._io.read_bits_int_be(1) != 0
            self.truck = self._io.read_bits_int_be(10)


        def _fetch_instances(self):
            pass


    class Header(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(Root.Header, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.revision = Root.Revision(self._io, self, self._root)
            self.depot = self._io.read_bits_int_be(8)
            self.sequence = self._io.read_bits_int_be(16)


        def _fetch_instances(self):
            pass
            self.revision._fetch_instances()


    class Parcel(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(Root.Parcel, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.route = self._io.read_bits_int_be(9)
            self.grams = self._io.read_bits_int_be(13)
            self.fragile = self._io.read_bits_int_be(1) != 0
            self.priority = self._io.read_bits_int_be(2)
            self.zone = self._io.read_bits_int_be(7)


        def _fetch_instances(self):
            pass


    class Revision(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(Root.Revision, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.release = self._io.read_bits_int_be(4)
            self.patch = self._io.read_bits_int_be(4)


        def _fetch_instances(self):
            pass


    class Shelf(KaitaiStruct):
        def __init__(self, _io, _parent=None, _root=None):
            super(Root.Shelf, self).__init__(_io)
            self._parent = _parent
            self._root = _root
            self._read()

        def _read(self):
            self.slot = self._io.read_bits_int_be(4)
            self.climate = Root.Climate(self._io, self, self._root)
            self.parcel_count = self._io.read_bits_int_be(12)
            self.parcels = []
            for i in range(self.parcel_count):
                self.parcels.append(Root.Parcel(self._io, self, self._root))



        def _fetch_instances(self):
            pass
            self.climate._fetch_instances()
            for i in range(len(self.parcels)):
                pass
                self.parcels[i]._fetch_instances()




