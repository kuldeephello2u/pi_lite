"""scip_codec.py: Pure-Python strict SCIP protobuf codec built on google.protobuf (Phase 12C.4).

Encodes and decodes canonical ``scip.proto`` binary indexes (both legacy ``range`` /
``enclosing_range`` int32 tuples and typed ``SingleLineRange`` / ``MultiLineRange`` fields
used by ``scip-go`` v0.2.9+ and ``scip-typescript`` v0.6.2+) without requiring external
``protoc`` compilation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
import functools
from typing import Iterable, Optional

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError

from .errors import IndexCorruptionError, SchemaMismatchError

SCIP_CODEC_VERSION = "scip.proto.v0.4"


class ScipProtocolVersion(IntEnum):
    UNSPECIFIED = 0


class ScipTextEncoding(IntEnum):
    UNSPECIFIED = 0
    UTF8 = 1
    UTF16 = 2


class ScipPositionEncoding(IntEnum):
    UNSPECIFIED = 0
    UTF8_CODE_UNIT = 1
    UTF16_CODE_UNIT = 2
    UTF32_CODE_UNIT = 3


class ScipSymbolRole(IntEnum):
    UNSPECIFIED = 0
    DEFINITION = 1
    IMPORT = 2
    WRITE_ACCESS = 4
    READ_ACCESS = 8
    GENERATED = 16
    TEST = 32
    FORWARD_DEFINITION = 64


class ScipSymbolKind(IntEnum):
    UNSPECIFIED = 0
    ARRAY = 1
    ASSERTION = 2
    ASSOCIATED_TYPE = 3
    ATTRIBUTE = 4
    AXIOM = 5
    BOOLEAN = 6
    CLASS = 7
    CONSTANT = 8
    CONSTRUCTOR = 9
    DATA_FAMILY = 10
    ENUM = 11
    ENUM_MEMBER = 12
    EVENT = 13
    FACT = 14
    FIELD = 15
    FILE = 16
    FUNCTION = 17
    GETTER = 18
    GRAMMAR = 19
    INSTANCE = 20
    INTERFACE = 21
    KEY = 22
    LANG = 23
    LEMMA = 24
    MACRO = 25
    METHOD = 26
    METHOD_RECEIVER = 27
    MESSAGE = 28
    MODULE = 29
    NAMESPACE = 30
    NULL = 31
    NUMBER = 32
    OBJECT = 33
    OPERATOR = 34
    PACKAGE = 35
    PACKAGE_OBJECT = 36
    PARAMETER = 37
    PARAMETER_LABEL = 38
    PATTERN = 39
    PREDICATE = 40
    PROPERTY = 41
    PROTOCOL = 42
    QUASIQUOTER = 43
    SELF_PARAMETER = 44
    SETTER = 45
    SIGNATURE = 46
    SUBSCRIPT = 47
    STRING = 48
    STRUCT = 49
    TACTIC = 50
    THEOREM = 51
    THIS_PARAMETER = 52
    TRAIT = 53
    TYPE = 54
    TYPE_ALIAS = 55
    TYPE_CLASS = 56
    TYPE_FAMILY = 57
    TYPE_PARAMETER = 58
    UNION = 59
    VALUE = 60
    VARIABLE = 61
    CONTRACT = 62
    ERROR = 63
    LIBRARY = 64
    MODIFIER = 65
    ABSTRACT_METHOD = 66
    METHOD_SPECIFICATION = 67
    PROTOCOL_METHOD = 68
    PURE_VIRTUAL_METHOD = 69
    TRAIT_METHOD = 70
    TYPE_CLASS_METHOD = 71
    ACCESSOR = 72
    DELEGATE = 73
    METHOD_ALIAS = 74
    SINGLETON_CLASS = 75
    SINGLETON_METHOD = 76
    STATIC_DATA_MEMBER = 77
    STATIC_EVENT = 78
    STATIC_FIELD = 79
    STATIC_METHOD = 80
    STATIC_PROPERTY = 81
    STATIC_VARIABLE = 82
    EXTENSION = 84
    MIXIN = 85
    CONCEPT = 86


CALLABLE_SYMBOL_KINDS: frozenset[int] = frozenset({
    ScipSymbolKind.CONSTRUCTOR,
    ScipSymbolKind.FUNCTION,
    ScipSymbolKind.GETTER,
    ScipSymbolKind.MACRO,
    ScipSymbolKind.METHOD,
    ScipSymbolKind.METHOD_ALIAS,
    ScipSymbolKind.METHOD_SPECIFICATION,
    ScipSymbolKind.PROTOCOL_METHOD,
    ScipSymbolKind.PURE_VIRTUAL_METHOD,
    ScipSymbolKind.SETTER,
    ScipSymbolKind.SINGLETON_METHOD,
    ScipSymbolKind.STATIC_METHOD,
    ScipSymbolKind.TRAIT_METHOD,
    ScipSymbolKind.TYPE_CLASS_METHOD,
    ScipSymbolKind.ABSTRACT_METHOD,
})

TYPE_SYMBOL_KINDS: frozenset[int] = frozenset({
    ScipSymbolKind.ASSOCIATED_TYPE,
    ScipSymbolKind.CLASS,
    ScipSymbolKind.ENUM,
    ScipSymbolKind.INTERFACE,
    ScipSymbolKind.PROTOCOL,
    ScipSymbolKind.SINGLETON_CLASS,
    ScipSymbolKind.STRUCT,
    ScipSymbolKind.TRAIT,
    ScipSymbolKind.TYPE,
    ScipSymbolKind.TYPE_ALIAS,
    ScipSymbolKind.TYPE_CLASS,
    ScipSymbolKind.TYPE_FAMILY,
    ScipSymbolKind.TYPE_PARAMETER,
    ScipSymbolKind.UNION,
})

PACKAGE_MODULE_KINDS: frozenset[int] = frozenset({
    ScipSymbolKind.FILE,
    ScipSymbolKind.LIBRARY,
    ScipSymbolKind.MODULE,
    ScipSymbolKind.NAMESPACE,
    ScipSymbolKind.PACKAGE,
    ScipSymbolKind.PACKAGE_OBJECT,
})


@dataclass(frozen=True)
class ScipRange:
    """Normalized 0-based inclusive-start / exclusive-end line/char span."""

    start_line: int
    start_char: int
    end_line: int
    end_char: int

    def contains(self, inner: "ScipRange") -> bool:
        """Return True when ``inner`` lies within this span."""
        if (inner.start_line, inner.start_char) < (self.start_line, self.start_char):
            return False
        if (inner.end_line, inner.end_char) > (self.end_line, self.end_char):
            return False
        return True

    def span_size(self) -> tuple[int, int]:
        return (self.end_line - self.start_line, self.end_char - self.start_char)

    def as_scip_tuple(self) -> tuple[int, ...]:
        if self.start_line == self.end_line:
            return (self.start_line, self.start_char, self.end_char)
        return (self.start_line, self.start_char, self.end_line, self.end_char)


@dataclass(frozen=True)
class ScipRelationship:
    symbol: str
    is_reference: bool = False
    is_implementation: bool = False
    is_type_definition: bool = False
    is_definition: bool = False


@dataclass(frozen=True)
class ScipSymbolInformation:
    symbol: str
    documentation: tuple[str, ...] = ()
    relationships: tuple[ScipRelationship, ...] = ()
    kind: int = 0
    display_name: str = ""
    enclosing_symbol: str = ""


@dataclass(frozen=True)
class ScipOccurrence:
    symbol: str
    range: Optional[ScipRange] = None
    enclosing_range: Optional[ScipRange] = None
    symbol_roles: int = 0
    syntax_kind: int = 0


@dataclass(frozen=True)
class ScipDocument:
    relative_path: str
    occurrences: tuple[ScipOccurrence, ...] = ()
    symbols: tuple[ScipSymbolInformation, ...] = ()
    language: str = ""
    text: str = ""
    has_text: bool = False
    position_encoding: int = 0


@dataclass(frozen=True)
class ScipMetadata:
    version: int = 0
    tool_name: str = ""
    tool_version: str = ""
    tool_arguments: tuple[str, ...] = ()
    project_root: str = ""
    text_document_encoding: int = 0


@dataclass(frozen=True)
class ScipIndex:
    metadata: Optional[ScipMetadata]
    documents: tuple[ScipDocument, ...] = ()
    external_symbols: tuple[ScipSymbolInformation, ...] = ()


@dataclass(frozen=True)
class ParsedScipSymbol:
    raw: str
    is_local: bool
    scheme: str
    package: str
    descriptor_path: str
    name: str
    suffix: str  # "", "#", ".", "().", "/", "(param)", "[type]"


def parse_scip_symbol_descriptor(symbol: str) -> ParsedScipSymbol:
    """Parse canonical SCIP symbol string without target-specific rules."""
    if not symbol:
        return ParsedScipSymbol("", False, "", "", "", "", "")
    if symbol.startswith("local "):
        return ParsedScipSymbol(symbol, True, "local", "", "", symbol, "local")

    # Format: <scheme> <manager> <package_name> <version> <descriptors...>
    # Package tokens escape spaces with double spaces; standard split handles common SCIP IDs.
    parts = symbol.split(" ", 4)
    if len(parts) < 5:
        leaf = symbol.rsplit("/", 1)[-1].rstrip("#.()")
        return ParsedScipSymbol(symbol, False, parts[0] if parts else "", "", symbol, leaf, "")

    scheme = parts[0]
    pkg = " ".join(parts[1:4])
    desc = parts[4]

    # Strip trailing parameter / type-parameter descriptor if present to find owner suffix
    suffix = ""
    cleaned = desc
    if cleaned.endswith(")") and "(" in cleaned:
        # Either method foo().(param) or top-level (param)
        idx = cleaned.rfind("(")
        if idx > 0 and not cleaned[:idx].endswith("."):
            suffix = "(param)"
            name_tok = cleaned[idx + 1:-1].strip("`")
            return ParsedScipSymbol(symbol, False, scheme, pkg, desc, name_tok, suffix)

    if cleaned.endswith(")."):
        lparen = cleaned.rfind("(")
        last_sep = max(cleaned.rfind("/"), cleaned.rfind("#"), cleaned.rfind(".", 0, len(cleaned) - 1))
        if lparen > last_sep and lparen != -1:
            suffix = "()."
            body = cleaned[:lparen]
        else:
            suffix = "."
            body = cleaned[:-1]
    elif cleaned.endswith("#"):
        suffix = "#"
        body = cleaned[:-1]
    elif cleaned.endswith("."):
        suffix = "."
        body = cleaned[:-1]
    elif cleaned.endswith("/"):
        suffix = "/"
        body = cleaned[:-1]
    else:
        body = cleaned

    if "#" in body:
        owner_tail = body.rsplit("#", 1)[-1]
    elif "/" in body:
        owner_tail = body.rsplit("/", 1)[-1]
    elif "." in body:
        owner_tail = body.rsplit(".", 1)[-1]
    else:
        owner_tail = body

    name = owner_tail.strip("`<>")
    if name == "constructor":
        name = "constructor"
    return ParsedScipSymbol(symbol, False, scheme, pkg, desc, name, suffix)


def _add_field(
    msg: descriptor_pb2.DescriptorProto,
    name: str,
    number: int,
    field_type: int,
    *,
    label: int = descriptor_pb2.FieldDescriptorProto.LABEL_OPTIONAL,
    type_name: Optional[str] = None,
) -> None:
    f = msg.field.add()
    f.name = name
    f.number = number
    f.type = field_type
    f.label = label
    if type_name:
        f.type_name = type_name


@functools.lru_cache(maxsize=1)
def _get_scip_pb_classes() -> dict[str, type]:
    """Construct protobuf message classes matching official scip.proto v0.4."""
    F = descriptor_pb2.FieldDescriptorProto
    fdp = descriptor_pb2.FileDescriptorProto()
    fdp.name = "scip_phase12c4.proto"
    fdp.package = "scip"
    fdp.syntax = "proto3"

    m_slr = fdp.message_type.add()
    m_slr.name = "SingleLineRange"
    _add_field(m_slr, "line", 1, F.TYPE_INT32)
    _add_field(m_slr, "start_character", 2, F.TYPE_INT32)
    _add_field(m_slr, "end_character", 3, F.TYPE_INT32)

    m_mlr = fdp.message_type.add()
    m_mlr.name = "MultiLineRange"
    _add_field(m_mlr, "start_line", 1, F.TYPE_INT32)
    _add_field(m_mlr, "start_character", 2, F.TYPE_INT32)
    _add_field(m_mlr, "end_line", 3, F.TYPE_INT32)
    _add_field(m_mlr, "end_character", 4, F.TYPE_INT32)

    m_diag = fdp.message_type.add()
    m_diag.name = "Diagnostic"
    _add_field(m_diag, "severity", 1, F.TYPE_INT32)
    _add_field(m_diag, "code", 2, F.TYPE_STRING)
    _add_field(m_diag, "message", 3, F.TYPE_STRING)
    _add_field(m_diag, "source", 4, F.TYPE_STRING)
    _add_field(m_diag, "tags", 5, F.TYPE_INT32, label=F.LABEL_REPEATED)

    m_occ = fdp.message_type.add()
    m_occ.name = "Occurrence"
    _add_field(m_occ, "range", 1, F.TYPE_INT32, label=F.LABEL_REPEATED)
    _add_field(m_occ, "symbol", 2, F.TYPE_STRING)
    _add_field(m_occ, "symbol_roles", 3, F.TYPE_INT32)
    _add_field(m_occ, "override_documentation", 4, F.TYPE_STRING, label=F.LABEL_REPEATED)
    _add_field(m_occ, "syntax_kind", 5, F.TYPE_INT32)
    _add_field(m_occ, "diagnostics", 6, F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=".scip.Diagnostic")
    _add_field(m_occ, "enclosing_range", 7, F.TYPE_INT32, label=F.LABEL_REPEATED)
    _add_field(m_occ, "single_line_range", 8, F.TYPE_MESSAGE, type_name=".scip.SingleLineRange")
    _add_field(m_occ, "multi_line_range", 9, F.TYPE_MESSAGE, type_name=".scip.MultiLineRange")
    _add_field(m_occ, "single_line_enclosing_range", 10, F.TYPE_MESSAGE, type_name=".scip.SingleLineRange")
    _add_field(m_occ, "multi_line_enclosing_range", 11, F.TYPE_MESSAGE, type_name=".scip.MultiLineRange")

    m_sig = fdp.message_type.add()
    m_sig.name = "Signature"
    _add_field(m_sig, "occurrences", 2, F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=".scip.Occurrence")
    _add_field(m_sig, "language", 4, F.TYPE_STRING)
    _add_field(m_sig, "text", 5, F.TYPE_STRING)

    m_rel = fdp.message_type.add()
    m_rel.name = "Relationship"
    _add_field(m_rel, "symbol", 1, F.TYPE_STRING)
    _add_field(m_rel, "is_reference", 2, F.TYPE_BOOL)
    _add_field(m_rel, "is_implementation", 3, F.TYPE_BOOL)
    _add_field(m_rel, "is_type_definition", 4, F.TYPE_BOOL)
    _add_field(m_rel, "is_definition", 5, F.TYPE_BOOL)

    m_sym = fdp.message_type.add()
    m_sym.name = "SymbolInformation"
    _add_field(m_sym, "symbol", 1, F.TYPE_STRING)
    _add_field(m_sym, "documentation", 3, F.TYPE_STRING, label=F.LABEL_REPEATED)
    _add_field(m_sym, "relationships", 4, F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=".scip.Relationship")
    _add_field(m_sym, "kind", 5, F.TYPE_INT32)
    _add_field(m_sym, "display_name", 6, F.TYPE_STRING)
    _add_field(m_sym, "signature_documentation", 7, F.TYPE_MESSAGE, type_name=".scip.Signature")
    _add_field(m_sym, "enclosing_symbol", 8, F.TYPE_STRING)

    m_doc = fdp.message_type.add()
    m_doc.name = "Document"
    _add_field(m_doc, "relative_path", 1, F.TYPE_STRING)
    _add_field(m_doc, "occurrences", 2, F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=".scip.Occurrence")
    _add_field(m_doc, "symbols", 3, F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=".scip.SymbolInformation")
    _add_field(m_doc, "language", 4, F.TYPE_STRING)
    _add_field(m_doc, "text", 5, F.TYPE_STRING)
    _add_field(m_doc, "position_encoding", 6, F.TYPE_INT32)

    m_ti = fdp.message_type.add()
    m_ti.name = "ToolInfo"
    _add_field(m_ti, "name", 1, F.TYPE_STRING)
    _add_field(m_ti, "version", 2, F.TYPE_STRING)
    _add_field(m_ti, "arguments", 3, F.TYPE_STRING, label=F.LABEL_REPEATED)

    m_meta = fdp.message_type.add()
    m_meta.name = "Metadata"
    _add_field(m_meta, "version", 1, F.TYPE_INT32)
    _add_field(m_meta, "tool_info", 2, F.TYPE_MESSAGE, type_name=".scip.ToolInfo")
    _add_field(m_meta, "project_root", 3, F.TYPE_STRING)
    _add_field(m_meta, "text_document_encoding", 4, F.TYPE_INT32)

    m_idx = fdp.message_type.add()
    m_idx.name = "Index"
    _add_field(m_idx, "metadata", 1, F.TYPE_MESSAGE, type_name=".scip.Metadata")
    _add_field(m_idx, "documents", 2, F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=".scip.Document")
    _add_field(m_idx, "external_symbols", 3, F.TYPE_MESSAGE, label=F.LABEL_REPEATED, type_name=".scip.SymbolInformation")

    pool = descriptor_pool.DescriptorPool()
    pool.Add(fdp)
    return message_factory.GetMessages([fdp])


def _decode_tuple_range(raw: Iterable[int], *, label: str) -> Optional[ScipRange]:
    vals = [int(v) for v in raw]
    if not vals:
        return None
    if len(vals) == 3:
        sl, sc, ec = vals
        el = sl
    elif len(vals) == 4:
        sl, sc, el, ec = vals
    else:
        raise IndexCorruptionError(f"INVALID_SCIP_{label}_LENGTH:{len(vals)}")
    if sl < 0 or sc < 0 or el < 0 or ec < 0 or el < sl or (el == sl and ec < sc):
        raise IndexCorruptionError(f"INVALID_SCIP_{label}_COORDS:{vals}")
    return ScipRange(sl, sc, el, ec)


def _decode_typed_range(slr_msg: object, mlr_msg: object, *, has_slr: bool, has_mlr: bool, label: str) -> Optional[ScipRange]:
    if has_slr:
        sl = int(getattr(slr_msg, "line"))
        sc = int(getattr(slr_msg, "start_character"))
        ec = int(getattr(slr_msg, "end_character"))
        if sl < 0 or sc < 0 or ec < 0 or ec < sc:
            raise IndexCorruptionError(f"INVALID_SCIP_{label}_SLR:{sl}:{sc}:{ec}")
        return ScipRange(sl, sc, sl, ec)
    if has_mlr:
        sl = int(getattr(mlr_msg, "start_line"))
        sc = int(getattr(mlr_msg, "start_character"))
        el = int(getattr(mlr_msg, "end_line"))
        ec = int(getattr(mlr_msg, "end_character"))
        if sl < 0 or sc < 0 or el < 0 or ec < 0 or el < sl or (el == sl and ec < sc):
            raise IndexCorruptionError(f"INVALID_SCIP_{label}_MLR:{sl}:{sc}:{el}:{ec}")
        return ScipRange(sl, sc, el, ec)
    return None


def _decode_sym_info(pb_sym: object) -> ScipSymbolInformation:
    rels = tuple(
        ScipRelationship(
            symbol=str(getattr(r, "symbol")),
            is_reference=bool(getattr(r, "is_reference")),
            is_implementation=bool(getattr(r, "is_implementation")),
            is_type_definition=bool(getattr(r, "is_type_definition")),
            is_definition=bool(getattr(r, "is_definition")),
        )
        for r in getattr(pb_sym, "relationships")
    )
    return ScipSymbolInformation(
        symbol=str(getattr(pb_sym, "symbol")),
        documentation=tuple(str(d) for d in getattr(pb_sym, "documentation")),
        relationships=rels,
        kind=int(getattr(pb_sym, "kind")),
        display_name=str(getattr(pb_sym, "display_name")),
        enclosing_symbol=str(getattr(pb_sym, "enclosing_symbol")),
    )


def decode_scip_bytes(raw_bytes: bytes) -> ScipIndex:
    """Decode raw ``.scip`` protobuf bytes into immutable validated dataclasses."""
    if not isinstance(raw_bytes, (bytes, bytearray, memoryview)) or len(raw_bytes) == 0:
        raise IndexCorruptionError("EMPTY_SCIP_BUNDLE")
    data = bytes(raw_bytes)
    classes = _get_scip_pb_classes()
    idx_cls = classes["scip.Index"]
    pb_idx = idx_cls()
    try:
        pb_idx.ParseFromString(data)
    except DecodeError as e:
        raise IndexCorruptionError(f"MALFORMED_SCIP_PROTOBUF:{e}") from e

    has_meta = pb_idx.HasField("metadata")
    if not has_meta and len(pb_idx.documents) == 0 and len(pb_idx.external_symbols) == 0:
        raise IndexCorruptionError("CORRUPT_SCIP_NO_RECOGNIZED_FIELDS")

    meta: Optional[ScipMetadata] = None
    if has_meta:
        pb_meta = pb_idx.metadata
        proto_ver = int(pb_meta.version)
        if proto_ver != ScipProtocolVersion.UNSPECIFIED:
            raise SchemaMismatchError(f"UNSUPPORTED_SCIP_PROTOCOL_VERSION:{proto_ver}")
        tde = int(pb_meta.text_document_encoding)
        if tde < 0:
            raise IndexCorruptionError(f"NEGATIVE_SCIP_TEXT_ENCODING:{tde}")
        ti = pb_meta.tool_info
        meta = ScipMetadata(
            version=proto_ver,
            tool_name=str(ti.name),
            tool_version=str(ti.version),
            tool_arguments=tuple(str(a) for a in ti.arguments),
            project_root=str(pb_meta.project_root),
            text_document_encoding=tde,
        )

    docs: list[ScipDocument] = []
    for pb_doc in pb_idx.documents:
        pos_enc = int(pb_doc.position_encoding)
        if pos_enc < 0:
            raise IndexCorruptionError(f"NEGATIVE_SCIP_POSITION_ENCODING:{pos_enc}")
        occs: list[ScipOccurrence] = []
        for pb_occ in pb_doc.occurrences:
            roles_v = int(pb_occ.symbol_roles)
            skind_v = int(pb_occ.syntax_kind)
            if roles_v < 0 or skind_v < 0:
                raise IndexCorruptionError(f"NEGATIVE_SCIP_OCCURRENCE_ENUM:{roles_v}:{skind_v}")
            occ_range = _decode_tuple_range(pb_occ.range, label="RANGE")
            if occ_range is None:
                occ_range = _decode_typed_range(
                    pb_occ.single_line_range,
                    pb_occ.multi_line_range,
                    has_slr=pb_occ.HasField("single_line_range"),
                    has_mlr=pb_occ.HasField("multi_line_range"),
                    label="TYPED_RANGE",
                )
            enc_range = _decode_tuple_range(pb_occ.enclosing_range, label="ENCLOSING_RANGE")
            if enc_range is None:
                enc_range = _decode_typed_range(
                    pb_occ.single_line_enclosing_range,
                    pb_occ.multi_line_enclosing_range,
                    has_slr=pb_occ.HasField("single_line_enclosing_range"),
                    has_mlr=pb_occ.HasField("multi_line_enclosing_range"),
                    label="TYPED_ENCLOSING_RANGE",
                )
            occs.append(
                ScipOccurrence(
                    symbol=str(pb_occ.symbol),
                    range=occ_range,
                    enclosing_range=enc_range,
                    symbol_roles=roles_v,
                    syntax_kind=skind_v,
                )
            )
        syms = tuple(_decode_sym_info(s) for s in pb_doc.symbols)
        for s_item in syms:
            if s_item.kind < 0:
                raise IndexCorruptionError(f"NEGATIVE_SCIP_SYMBOL_KIND:{s_item.kind}")
        doc_text = str(pb_doc.text)
        docs.append(
            ScipDocument(
                relative_path=str(pb_doc.relative_path),
                occurrences=tuple(occs),
                symbols=syms,
                language=str(pb_doc.language),
                text=doc_text,
                has_text=bool(doc_text),
                position_encoding=pos_enc,
            )
        )

    ext_syms = tuple(_decode_sym_info(s) for s in pb_idx.external_symbols)
    for es_item in ext_syms:
        if es_item.kind < 0:
            raise IndexCorruptionError(f"NEGATIVE_SCIP_EXTERNAL_SYMBOL_KIND:{es_item.kind}")
    return ScipIndex(metadata=meta, documents=tuple(docs), external_symbols=ext_syms)


def inspect_unknown_enums(index: ScipIndex) -> dict[str, list[int]]:
    """Return sorted unknown forward enum integers preserved during SCIP decoding."""
    known_kinds = {int(k) for k in ScipSymbolKind}
    known_tenc = {int(t) for t in ScipTextEncoding}
    known_penc = {int(p) for p in ScipPositionEncoding}
    unk_kinds: set[int] = set()
    unk_tenc: set[int] = set()
    unk_penc: set[int] = set()
    if index.metadata and index.metadata.text_document_encoding not in known_tenc:
        unk_tenc.add(index.metadata.text_document_encoding)
    for d in index.documents:
        if d.position_encoding not in known_penc:
            unk_penc.add(d.position_encoding)
        for s in d.symbols:
            if s.kind not in known_kinds:
                unk_kinds.add(s.kind)
    for s in index.external_symbols:
        if s.kind not in known_kinds:
            unk_kinds.add(s.kind)
    return {
        "unknown_symbol_kinds": sorted(unk_kinds),
        "unknown_text_encodings": sorted(unk_tenc),
        "unknown_position_encodings": sorted(unk_penc),
    }


def encode_scip_index(index: ScipIndex) -> bytes:
    """Serialize ``ScipIndex`` dataclasses deterministically into canonical ``.scip`` bytes."""
    classes = _get_scip_pb_classes()
    pb_idx = classes["scip.Index"]()

    if index.metadata is not None:
        m = pb_idx.metadata
        m.version = int(index.metadata.version)
        m.tool_info.name = index.metadata.tool_name
        m.tool_info.version = index.metadata.tool_version
        for arg in index.metadata.tool_arguments:
            m.tool_info.arguments.append(arg)
        m.project_root = index.metadata.project_root
        m.text_document_encoding = int(index.metadata.text_document_encoding)

    def _fill_sym(pb_s: object, sym: ScipSymbolInformation) -> None:
        pb_s.symbol = sym.symbol
        for d in sym.documentation:
            pb_s.documentation.append(d)
        for rel in sym.relationships:
            pb_r = pb_s.relationships.add()
            pb_r.symbol = rel.symbol
            pb_r.is_reference = rel.is_reference
            pb_r.is_implementation = rel.is_implementation
            pb_r.is_type_definition = rel.is_type_definition
            pb_r.is_definition = rel.is_definition
        pb_s.kind = int(sym.kind)
        pb_s.display_name = sym.display_name
        pb_s.enclosing_symbol = sym.enclosing_symbol

    for doc in index.documents:
        pb_d = pb_idx.documents.add()
        pb_d.relative_path = doc.relative_path
        pb_d.language = doc.language
        pb_d.text = doc.text
        pb_d.position_encoding = int(doc.position_encoding)
        for occ in doc.occurrences:
            pb_o = pb_d.occurrences.add()
            pb_o.symbol = occ.symbol
            pb_o.symbol_roles = int(occ.symbol_roles)
            pb_o.syntax_kind = int(occ.syntax_kind)
            if occ.range is not None:
                for v in occ.range.as_scip_tuple():
                    pb_o.range.append(v)
            if occ.enclosing_range is not None:
                for v in occ.enclosing_range.as_scip_tuple():
                    pb_o.enclosing_range.append(v)
        for sym in doc.symbols:
            _fill_sym(pb_d.symbols.add(), sym)

    for esym in index.external_symbols:
        _fill_sym(pb_idx.external_symbols.add(), esym)

    return pb_idx.SerializeToString()

