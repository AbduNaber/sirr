meta:
  id: demo_protocol
  title: Synthetic demo protocol for SIRR
  endian: be
  bit-endian: be
doc: |
  Synthetic, non-confidential message format used for development and
  automated tests. It exercises big-endian integers, nested structures,
  count-based dynamic arrays, MSB-first bitfields, enums, fixed-size
  character arrays, conditional fields and value instances.
seq:
  - id: header
    type: header
  - id: status
    size: 1
    type: status_flags
    doc: Size-limited substream so the raw bitfield byte is preserved.
  - id: device_name
    type: str
    size: 8
    encoding: ASCII
    pad-right: 0
  - id: extension
    type: u2
    if: header.version >= 2
  - id: num_samples
    type: u2
  - id: samples
    type: sample
    repeat: expr
    repeat-expr: num_samples
  - id: num_tags
    type: u1
  - id: tags
    type: u2
    repeat: expr
    repeat-expr: num_tags
instances:
  is_heartbeat:
    value: header.message_type == message_type::heartbeat
types:
  header:
    seq:
      - id: magic
        contents: [0x44, 0x4d]
      - id: version
        type: u1
      - id: message_type
        type: u1
        enum: message_type
      - id: sequence
        type: u4
      - id: timestamp_ms
        type: u8
  status_flags:
    seq:
      - id: mode
        type: b3
        enum: operating_mode
      - id: active
        type: b1
      - id: fault
        type: b1
      - id: reserved
        type: b3
  sample:
    seq:
      - id: channel
        type: u1
      - id: kind
        type: u1
        enum: sample_kind
      - id: value
        type: s4
      - id: position
        type: vector
  vector:
    seq:
      - id: x
        type: f4
      - id: y
        type: f4
enums:
  message_type:
    1: telemetry
    2: status
    3: heartbeat
  operating_mode:
    0: idle
    1: standby
    2: running
    3: fault
  sample_kind:
    1: temperature
    2: pressure
    3: voltage
