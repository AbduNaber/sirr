"""Generic decoding of binary payloads with Kaitai Struct generated parsers."""

from sirr.decoding.decoder import BYTES_LEFT, DecodeResult, KaitaiDecoder, TechnicalError
from sirr.decoding.loader import ParserLoadError, load_parser_class
from sirr.decoding.normalizer import (
    EnumValue,
    FieldValue,
    NormalizationError,
    NormalizedStruct,
    normalize,
)

__all__ = [
    "BYTES_LEFT",
    "DecodeResult",
    "EnumValue",
    "FieldValue",
    "KaitaiDecoder",
    "NormalizationError",
    "NormalizedStruct",
    "ParserLoadError",
    "TechnicalError",
    "load_parser_class",
    "normalize",
]
