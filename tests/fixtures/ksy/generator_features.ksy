meta:
  id: generator_features
  endian: le
  bit-endian: be
doc: Synthetic schema exercising what the .ksy message generator supports.
seq:
  - id: magic
    contents: "GF"
  - id: header
    type: header
  - id: kind
    type: u1
    enum: kind
  - id: body
    type:
      switch-on: kind
      cases:
        kind::reading: reading
        kind::note: note
  - id: version
    type: u2be
    valid:
      min: 1
      max: 3
  - id: extra
    type: u4
    if: version >= 2
  - id: name
    type: strz
    encoding: ASCII
  - id: label
    type: str
    terminator: 0x3b
    encoding: ASCII
  - id: blob_size
    type: u1
  - id: blob
    size: blob_size
  - id: flags
    type: b4
  - id: on
    type: b1
  - id: rest_bits
    type: b3
  - id: groups
    type: group
    repeat: expr
    repeat-expr: header.count
  - id: tail
    type: u2
    repeat: eos
types:
  header:
    seq:
      - id: count
        type: u1
      - id: mode
        type: u1
        valid:
          any-of: [5, 7]
  reading:
    seq:
      - id: value
        type: s4
      - id: scale
        type: f8be
  note:
    seq:
      - id: length
        type: u1
      - id: text
        type: str
        size: length
        encoding: ASCII
  group:
    seq:
      - id: n
        type: u1
      - id: items
        type: item
        repeat: expr
        repeat-expr: n
  item:
    seq:
      - id: a
        type: u2
      - id: b
        type: u1
        if: _parent.n > 1
enums:
  kind:
    1: reading
    2: note
