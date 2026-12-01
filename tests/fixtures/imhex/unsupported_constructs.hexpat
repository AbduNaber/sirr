// Synthetic pattern with constructs the converter does not support.
#pragma endian big
#include <std/mem.pat>
import std.io;

fn checksum(u32 value) { return value; };

union Value { u32 i; float f; };

struct Header {
    u8 magic[4];
    u24 length;
    u32 *pointer : u32;
    match (magic[0]) {
        (0x01): u8 a;
        (_): u8 b;
    }
    u8 data[while(std::mem::read_unsigned($, 1) != 0)];
    std::assert(length > 0, "empty");
    u8 tail;
} [[color("FF0000")]];

enum Range : u8 { Low = 0 ... 9, High = 10 };

Header header @ 0x10;
