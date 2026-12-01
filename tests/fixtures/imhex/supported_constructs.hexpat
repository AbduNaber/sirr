// Synthetic pattern exercising every construct the converter supports.

#pragma endian little
#pragma description Synthetic converter test pattern

using Count = u16;

enum Kind : u8 {
    Unknown,
    Temperature = 0x10,
    Pressure,
    Voltage = 0x20
};

enum Level : u8 { Low, Mid, High };

bitfield Flags {
    enabled : 1;
    Level level : 2;
    padding : 1;
    channel : 4;
} [[comment("Status flags")]];

struct Point {
    s16 x;
    s16 y;
};

struct Item {
    Kind kind;
    be u32 bigValue;
    if (kind == Kind::Temperature) {
        float celsius;
    } else if (kind == Kind::Pressure) {
        u32 pascal;
    } else {
        u8 raw[2];
    }
    padding[1];
};

struct Packet {
    char tag[4];
    u8 version;
    Flags flags;
    Count itemCount;
    Item items[itemCount];
    Point path[itemCount * 2];
    bool valid;
    double ratio [[name("Ratio")]];
    u64 checksum;
};

Packet packet @ 0x00;
