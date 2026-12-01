# ImHex to Kaitai Struct - Early Feasibility Check

Status: implemented. The converter (the `hexpat2ksy` package, used by `sirr protocol add`; see [ImHex pattern conversion](REFERENCE.md#imhex-pattern-conversion)) implements the constructs classified *Direct* below and these *Careful* ones: per-field `be`/`le`, `bool` (as `u1`), `char[N]` (as ISO-8859-1 strings), `padding`, bitfields (classic and C-style bit members in structs), `if` / `else if` / `else`, `parent` references, `[[name]]`/`[[comment]]` as `doc`, and `std::assert(field == value, "text");` as `valid` on that field (see below). Everything else is reported as unsupported with its location and left as a `TODO(hexpat2ksy)` marker in the draft.

## 1. Goal

Decide early whether a `.hexpat` → `.ksy` converter is realistic, which ImHex constructs it must support, and where manual completion of drafts will be needed. The assessment is generic and does not depend on any particular protocol.

## 2. Runtime capabilities confirmed

The synthetic schema `schemas/demo/demo_protocol.ksy` confirms that Kaitai Struct 0.11 and the generic decoder/normalizer handle every capability the requirements ask for:

| Requirement | Kaitai construct | Verified by |
| --- | --- | --- |
| Big-endian structures | `meta/endian: be` | `test_big_endian_integers` |
| Nested structures | `types` + `type:` | `test_nested_structures` |
| Count-based dynamic arrays | `repeat: expr` + `repeat-expr` | `test_dynamic_array_*` |
| MSB-first bitfields | `meta/bit-endian: be` + `bN` | `test_msb_first_bit_order_is_explicit` |
| Raw bitfield bytes | bitfield type read from a `size:` substream (`_raw_<field>`) | `test_msb_first_bitfields_with_raw_byte` |
| Enums (name + value) | `enums` + `enum:` | `test_enum_names_and_values` |
| Fixed-size char arrays | `type: str`, `size`, `encoding`, `pad-right` | `test_fixed_size_char_array` |
| Conditional fields | `if:` | `test_absent_conditional_field_is_omitted` |

The converter therefore only has to produce valid `.ksy`; no runtime extensions are needed for these constructs.

## 3. Construct mapping

Legend: **Direct** - mechanical translation. **Careful** - translatable, but semantics differ and need specific handling or review. **Unsupported** - report and leave for manual completion.

### Types and layout

| ImHex | Kaitai | Class | Notes |
| --- | --- | --- | --- |
| `u8 u16 u32 u64`, `s8 … s64` | `u1 u2 u4 u8`, `s1 … s8` | Direct | Byte widths differ from ImHex bit-width names. |
| `float`, `double` | `f4`, `f8` | Direct | |
| `be` / `le` prefix, `#pragma endian` | `u4be`, `meta/endian` | Direct | Runtime endianness switching needs `endian: switch-on`: Careful. |
| `u24`, `u48`, `s24` | `b24`, `b48` | Careful | Kaitai has no 3/6-byte integer types; bit-sized integers work but signed values need a value instance for sign extension. |
| `u128`, `s128` | - | Unsupported | Kaitai integers are limited to 64 bits; can be kept as `size: 16` raw bytes. |
| `bool` | `u1` + value instance, or `b1` | Careful | |
| `char name[N]` | `type: str`, `size: N`, `encoding: ASCII` | Careful | Null termination/padding must be chosen (`pad-right: 0` or `terminator: 0`). |
| `char16` | `str`, `encoding: UTF-16BE/LE` | Careful | |
| `padding[N]` | `size: N` without `id` | Direct | Unnamed fields are hidden by the normalizer. |
| `using Alias = T;` | resolved to `T` | Direct | |
| `struct` | `types` entry | Direct | |
| `union` | parse instances at the same `pos` | Careful | No union construct in Kaitai. |
| `struct S<T>` templates | - | Unsupported | Kaitai `params` are value parameters, not type parameters; templates must be expanded. |
| `namespace` | flattened, prefixed type names | Careful | |

### Enums and bitfields

| ImHex | Kaitai | Class | Notes |
| --- | --- | --- | --- |
| `enum E : u8 { A = 1, B }` | `enums` + `type: u1, enum: e` | Direct | Implicit increments must be resolved to explicit values. |
| Enum ranges `A = 1 ... 5` | - | Unsupported | Kaitai enums map single values. |
| `bitfield B { a : 3; b : 1; }` | type with `b3`, `b1` read from a `size:` substream | Careful | See bit-order risk below. |
| Nested bitfields, bitfield arrays | nested type without `size:`; bits stay packed, also between the elements of a bitfield array in a struct | Careful | As in ImHex, a struct member starts at a byte boundary: a bitfield with a fixed width is read from a `size:` substream (raw bytes kept); packed arrays and bitfields without a fixed width (conditions, variable counts) are followed by a `size: 0` alignment and their raw bytes are not kept. |
| Enum / bool typed bitfield members | `bN` + `enum:` | Direct | |
| Signed bitfield members | `bN` + value instance | Careful | Kaitai bit integers are unsigned. |

### Arrays and control flow

| ImHex | Kaitai | Class | Notes |
| --- | --- | --- | --- |
| `T arr[N]`, `T arr[count]` | `repeat: expr` | Direct | |
| `T arr[while(cond)]` | `repeat: until` | Careful | ImHex checks before reading an element, Kaitai checks after (`_` is the last element). |
| `T arr[]` (unsized) | `repeat: eos` or `terminator` | Careful | Depends on context. |
| `if / else` | `if:` per field, negated for `else` | Careful | Each field in a branch gets its own condition. |
| `match (x) { (1): … }` | `switch-on` + `cases` | Careful | Works when every branch reads one typed field; otherwise wrap branches in types. |
| Placement `@ offset`, pointers `T *p : u32` | parse instances with `pos:` | Careful | |
| `$` | `_io.pos` | Careful | Converted since 0.12.3 outside bitfields (struct members are read from the message's stream, so the position counts from its start): `padding[1000 - $];` fills a message up to 1000 bytes. Inside a bitfield it is reported. |
| `addressof`, `sizeof` | `_sizeof` | Unsupported | |

### Attributes and logic

| ImHex | Kaitai | Class | Notes |
| --- | --- | --- | --- |
| `[[name]]`, `[[comment]]` | `doc` | Direct | |
| `[[color]]`, `[[hidden]]`, `[[inline]]`, `[[sealed]]` | - | Ignorable | Presentation only; report as ignored. |
| `[[format("fn")]]`, `[[transform("fn")]]` | - | Unsupported | Arbitrary functions; values decoded raw. |
| `fn` functions, local variables, loops | - | Unsupported | Kaitai is declarative. |
| `std::assert(field == value, "text");` | `valid: value` on the field | Careful | Converted since 0.12.0 when the field is declared before the assert in the same struct, neither has a condition, and the value is an integer, a character, a string (for a `char` array of the same length) or `Enum::Entry`. It identifies a message type on a shared port (docs/DECISIONS.md, D-09). Other forms stay unsupported. |
| Other `std::` library calls, `#include <std/…>` | - | Unsupported | |
| `import` / `#include` of project files | `meta/imports` | Careful | |

## 4. Main risks

1. **Bitfield bit order.** SIRR assumes MSB-first bitfields by default. ImHex's default bitfield ordering and its overrides (`be`/`le` on the bitfield, bitfield order attributes, which have changed between ImHex versions) must be confirmed against the pattern and the ImHex version that produced it. Mitigation: the converter must never guess; it should take the order from explicit markers or a converter option, and the conversion should be checked with a known sample payload.
2. **Imperative constructs.** Functions, loops and `std::` calls have no Kaitai equivalent. If the protocol definition depends on them for layout (not just display), those parts need manual `.ksy` work.
3. **Loop and condition semantics.** `while` arrays and `if/else` blocks translate, but small semantic differences can silently change parsing. Every Careful construct should be listed in the conversion report for review.

## 5. Conclusion

Converting the declarative subset (primitive types, structs, enums, bitfields, fixed/count arrays, char arrays, simple conditions) is feasible and maps to Kaitai constructs already proven in section 2. Imperative ImHex features should be reported as unsupported and handled by manual completion of the draft, as the requirements already foresee.

## 6. Bit-order check

The pattern alone does not show whether the first bitfield member is the most or the least significant bit. To check it in ImHex, for example with the synthetic pattern `tests/fixtures/imhex/telemetry_message.hexpat` (expected conversion: `tests/fixtures/imhex/telemetry_message.expected.ksy`), create a 7-byte file whose bitfield byte (offset 6) is `0x80` = `1000 0000`:

```sh
printf 'TEST\x01\x00\x80' > bit_order_test.bin
```

Open it in ImHex with the pattern and inspect `header.flags`:

- `active = 1`, `mode = 0` → MSB-first: the conversion uses `bit-endian: be` (the default).
- `active = 0`, `mode = 8` → LSB-first: the conversion uses `bit-endian: le`, keeping the member order. Add the protocol with `sirr protocol add FILE.hexpat --bit-order lsb`.

Byte order (`#pragma endian`) and bit order are independent: the byte order arranges the bytes of multi-byte values, the bit order decides whether the first bitfield member starts at the most or the least significant bit. The check above is therefore needed even for big-endian patterns. Both the `bitfield Name { ... };` syntax and C-style bit members inside a `struct` (`u8 active : 1;`) are converted the same way.
