// Synthetic example pattern used as converter test input.

#pragma endian big

bitfield StatusFlags {
    active : 1;
    priority : 3;
    mode : 4;
};

bitfield SensorFlags {
    valid : 1;
    quality : 2;
    reserved : 5;
};

struct Sensor {
    u16 id;
    u32 timestamp;
    float temperature;
    SensorFlags flags;
};

struct Header {
    char magic[4];
    u8 version;
    u8 sensor_count;
    StatusFlags flags;
};

struct TelemetryMessage {
    Header header;
    Sensor sensors[header.sensor_count];
};

TelemetryMessage message @ 0x00;
