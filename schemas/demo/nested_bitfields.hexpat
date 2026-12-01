// Synthetic pattern of a parcel depot report: bitfields nested in bitfields and
// count-prefixed arrays of bitfields, nested up to four levels deep.

#pragma endian big

bitfield Revision {
    release : 4;
    patch   : 4;
};

bitfield Header {
    Revision revision;
    depot    : 8;
    sequence : 16;
};

bitfield Dock {
    door  : 5;
    ready : 1;
    truck : 10;
};

bitfield Climate {
    heat     : 7;
    humidity : 7;
    alarm    : 2;
};

bitfield Parcel {
    route    : 9;
    grams    : 13;
    fragile  : 1;
    priority : 2;
    zone     : 7;
};

bitfield Shelf {
    slot : 4;
    Climate climate;
    parcel_count : 12;
    Parcel parcels[parcel_count];
};

bitfield Aisle {
    code   : 7;
    cooled : 1;
    shelf_count : 16;
    Shelf shelves[shelf_count];
};

bitfield Root {
    Header header;

    dock_count : 6;
    Dock docks[dock_count];

    aisle_count : 10;
    Aisle aisles[aisle_count];
};

Root root @ 0x00;
