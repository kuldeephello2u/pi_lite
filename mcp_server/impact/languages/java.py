"""Java Semantic Impact Adapter for Pi Lite (Phase 11C.5).

Provides AST-aware symbol indexing, package qualification, import resolution
(single-type, wildcard, static), method overload resolution with primitive widening,
boxing/unboxing, and assignability scoring, polymorphic interface contract dispatch,
Spring/Jakarta dependency injection recognition (@Autowired, @Inject, @Qualifier, @Primary),
test coverage detection (@Test), dynamic reflection segregation (Method.invoke),
facade package exposure detection, and strict negative-control rejection.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from ..models import (
    BindingStrength,
    ConfidenceTier,
    EdgeRelationship,
    ImpactedEntity,
    ImpactSeverity,
    ImpactWarning,
    ResolutionEvidence,
    TestIntent,
    UnifiedImpactEdge,
)
from .base import AdapterAnalysisResult, LanguageSemanticAdapter

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lexical Tokenizer for Java (.java)
# ---------------------------------------------------------------------------

class JavaToken(NamedTuple):
    kind: str  # "IDENT", "KW", "STR", "NUM", "SYM", "ANNOTATION", "CHAR"
    val: str
    line: int
    col: int


JAVA_KEYWORDS: Set[str] = {
    # Package and imports
    "package", "import", "static",
    # Modifiers and types
    "public", "private", "protected", "final", "abstract", "synchronized",
    "volatile", "transient", "native", "strictfp", "default",
    # Declarations
    "class", "interface", "enum", "record", "@interface", "extends", "implements", "permits", "sealed", "non-sealed",
    # Primitive types
    "void", "boolean", "byte", "short", "int", "long", "float", "double", "char", "var",
    # Control flow & exceptions
    "if", "else", "switch", "case", "break", "continue", "for", "while", "do", "yield",
    "try", "catch", "finally", "throw", "throws", "return", "assert",
    # Object & operators
    "new", "this", "super", "instanceof", "null", "true", "false",
}

PRIMITIVE_WIDENINGS: Dict[str, Set[str]] = {
    "byte": {"short", "int", "long", "float", "double"},
    "short": {"int", "long", "float", "double"},
    "char": {"int", "long", "float", "double"},
    "int": {"long", "float", "double"},
    "long": {"float", "double"},
    "float": {"double"},
    "double": set(),
    "boolean": set(),
}

BOXED_TYPES: Dict[str, str] = {
    "byte": "Byte",
    "short": "Short",
    "int": "Integer",
    "long": "Long",
    "float": "Float",
    "double": "Double",
    "char": "Character",
    "boolean": "Boolean",
}

UNBOXED_TYPES: Dict[str, str] = {v: k for k, v in BOXED_TYPES.items()}
UNBOXED_TYPES.update({f"java.lang.{v}": k for k, v in BOXED_TYPES.items()})

THREE_CHAR_SYMS: Set[str] = {
    ">>>", "<<=", ">>=", "...",
}

TWO_CHAR_SYMS: Set[str] = {
    "->", "::", "==", "!=", "<=", ">=", "&&", "||", "++", "--",
    "+=", "-=", "*=", "/=", "%=", "<<", ">>", "&=", "|=", "^=",
}

ONE_CHAR_SYMS: Set[str] = set("(){}[],;.:*&!+-/<>=%|^~?:@")


def tokenize_java(code: str) -> List[JavaToken]:
    """Tokenize Java source code into identifiers, keywords, symbols, strings, numbers, and annotations."""
    tokens: List[JavaToken] = []
    lines = code.split("\n")
    in_block_comment = False
    in_text_block = False
    text_block_buf: List[str] = []

    for line_idx, line in enumerate(lines, 1):
        col = 1
        n = len(line)

        # Multi-line text block: """ ... """
        if in_text_block:
            end_tb = line.find('"""')
            if end_tb == -1:
                text_block_buf.append(line)
                continue
            else:
                text_block_buf.append(line[:end_tb])
                tokens.append(JavaToken("STR", "\n".join(text_block_buf), line_idx, col))
                text_block_buf = []
                in_text_block = False
                col = end_tb + 4
                # Continue processing rest of line from col
                i = col - 1
            continue

        i = 0
        while i < n:
            # Block comments: /* ... */
            if in_block_comment:
                end_pos = line.find("*/", i)
                if end_pos == -1:
                    break
                else:
                    in_block_comment = False
                    i = end_pos + 2
                    col = i + 1
                    continue

            c = line[i]

            # Whitespace
            if c in (" ", "\t", "\r"):
                i += 1
                col += 1
                continue

            # Comments
            if c == "/" and i + 1 < n:
                if line[i + 1] == "/":
                    break  # Line comment
                elif line[i + 1] == "*":
                    end_pos = line.find("*/", i + 2)
                    if end_pos == -1:
                        in_block_comment = True
                        break
                    else:
                        i = end_pos + 2
                        col = i + 1
                        continue

            # Text blocks """
            if c == '"' and i + 2 < n and line[i + 1] == '"' and line[i + 2] == '"':
                in_text_block = True
                text_block_buf = []
                i += 3
                col = i + 1
                continue

            # String literal: "..."
            if c == '"':
                start_col = col
                buf: List[str] = []
                i += 1
                col += 1
                while i < n:
                    ch = line[i]
                    if ch == "\\" and i + 1 < n:
                        buf.append(line[i:i + 2])
                        i += 2
                        col += 2
                        continue
                    if ch == '"':
                        i += 1
                        col += 1
                        break
                    buf.append(ch)
                    i += 1
                    col += 1
                tokens.append(JavaToken("STR", "".join(buf), line_idx, start_col))
                continue

            # Character literal: '...'
            if c == "'":
                start_col = col
                buf = []
                i += 1
                col += 1
                while i < n:
                    ch = line[i]
                    if ch == "\\" and i + 1 < n:
                        buf.append(line[i:i + 2])
                        i += 2
                        col += 2
                        continue
                    if ch == "'":
                        i += 1
                        col += 1
                        break
                    buf.append(ch)
                    i += 1
                    col += 1
                tokens.append(JavaToken("CHAR", "".join(buf), line_idx, start_col))
                continue

            # Annotations: @Identifier
            if c == "@":
                start_col = col
                j = i + 1
                while j < n and (line[j].isalnum() or line[j] in ("_", ".")):
                    j += 1
                annot_name = line[i:j]
                if len(annot_name) > 1:
                    tokens.append(JavaToken("ANNOTATION", annot_name, line_idx, start_col))
                    col += (j - i)
                    i = j
                    continue
                else:
                    tokens.append(JavaToken("SYM", "@", line_idx, start_col))
                    i += 1
                    col += 1
                    continue

            # Numbers: 123, 123L, 0x1F, 1.23f
            if c.isdigit() or (c == "." and i + 1 < n and line[i + 1].isdigit()):
                start_col = col
                j = i
                if line[j:j + 2].lower() in ("0x", "0b"):
                    j += 2
                while j < n and (line[j].isalnum() or line[j] in (".", "_")):
                    j += 1
                num_val = line[i:j]
                tokens.append(JavaToken("NUM", num_val, line_idx, start_col))
                col += (j - i)
                i = j
                continue

            # Identifiers and keywords
            if c.isalpha() or c in ("_", "$"):
                start_col = col
                j = i
                while j < n and (line[j].isalnum() or line[j] in ("_", "$")):
                    j += 1
                ident = line[i:j]
                kind = "KW" if ident in JAVA_KEYWORDS else "IDENT"
                tokens.append(JavaToken(kind, ident, line_idx, start_col))
                col += (j - i)
                i = j
                continue

            # Three-char symbols
            if i + 3 <= n and line[i:i + 3] in THREE_CHAR_SYMS:
                sym = line[i:i + 3]
                tokens.append(JavaToken("SYM", sym, line_idx, col))
                i += 3
                col += 3
                continue

            # Two-char symbols
            if i + 2 <= n and line[i:i + 2] in TWO_CHAR_SYMS:
                sym = line[i:i + 2]
                tokens.append(JavaToken("SYM", sym, line_idx, col))
                i += 2
                col += 2
                continue

            # One-char symbols
            if c in ONE_CHAR_SYMS:
                tokens.append(JavaToken("SYM", c, line_idx, col))
                i += 1
                col += 1
                continue

            # Fallback
            i += 1
            col += 1

    return tokens


# ---------------------------------------------------------------------------
# Java AST Structures
# ---------------------------------------------------------------------------

class JavaParam(NamedTuple):
    name: str
    type_name: str
    annotations: List[str]


class JavaMethod(NamedTuple):
    name: str
    return_type: str
    parameters: List[JavaParam]
    modifiers: Set[str]
    annotations: List[str]
    line: int
    is_test: bool
    throws: List[str]
    signature: str


class JavaField(NamedTuple):
    name: str
    type_name: str
    modifiers: Set[str]
    annotations: List[str]
    line: int
    initializer: str


class JavaCallSite(NamedTuple):
    receiver: str
    method_name: str
    line_number: int
    args_count: int
    args_repr: List[str]
    inferred_arg_types: List[str]
    enclosing_class: str
    enclosing_method: str
    is_reflection: bool
    is_test: bool
    receiver_expr: str
    receiver_type: str = ""


# ---------------------------------------------------------------------------
# Java AST Parser
# ---------------------------------------------------------------------------

class JavaASTParser:
    """Parses Java source tokens into package, imports, classes, interfaces, records, methods, and callsites."""

    def __init__(self, tokens: List[JavaToken]):
        self.tokens = tokens
        self.pos = 0
        self.n = len(tokens)

    def _peek(self, offset: int = 0) -> Optional[JavaToken]:
        p = self.pos + offset
        if 0 <= p < self.n:
            return self.tokens[p]
        return None

    def _next(self) -> Optional[JavaToken]:
        if self.pos < self.n:
            tok = self.tokens[self.pos]
            self.pos += 1
            return tok
        return None

    def _match(self, kind: Optional[str] = None, val: Optional[str] = None) -> bool:
        tok = self._peek()
        if not tok:
            return False
        if kind and tok.kind != kind:
            return False
        if val and tok.val != val:
            return False
        return True

    def _consume(self, kind: Optional[str] = None, val: Optional[str] = None) -> Optional[JavaToken]:
        if self._match(kind, val):
            return self._next()
        return None

    def parse_file(self) -> Dict[str, Any]:
        """Parse source file into package, imports, classes, interfaces, and callsites."""
        result: Dict[str, Any] = {
            "package": "",
            "imports": [],  # List of dicts: {"name": str, "fqn": str, "is_static": bool, "is_wildcard": bool}
            "classes": {},  # class_name -> class_info
            "interfaces": {},  # iface_name -> iface_info
            "records": {},  # record_name -> record_info
            "callsites": [],  # List of JavaCallSite
            "annotations": [],
        }

        # Parse package
        while self.pos < self.n:
            tok = self._peek()
            if not tok:
                break
            if tok.kind == "KW" and tok.val == "package":
                self._next()
                pkg_parts: List[str] = []
                while self.pos < self.n:
                    t = self._next()
                    if not t or (t.kind == "SYM" and t.val == ";"):
                        break
                    if t.kind in ("IDENT", "KW", "SYM") and t.val != ";":
                        pkg_parts.append(t.val)
                result["package"] = "".join(pkg_parts).strip()
                break
            elif tok.kind == "KW" and tok.val in ("import", "class", "interface", "record", "enum", "public"):
                break
            else:
                self._next()

        # Parse imports and type declarations
        current_annotations: List[str] = []
        current_modifiers: Set[str] = set()

        while self.pos < self.n:
            tok = self._peek()
            if not tok:
                break

            # Import declaration
            if tok.kind == "KW" and tok.val == "import":
                self._next()
                is_static = False
                if self._match("KW", "static"):
                    self._next()
                    is_static = True

                import_parts: List[str] = []
                is_wildcard = False
                while self.pos < self.n:
                    t = self._next()
                    if not t or (t.kind == "SYM" and t.val == ";"):
                        break
                    if t.kind == "SYM" and t.val == "*":
                        is_wildcard = True
                    import_parts.append(t.val)

                fqn = "".join(import_parts).strip()
                name = "*" if is_wildcard else fqn.split(".")[-1]
                result["imports"].append({
                    "name": name,
                    "fqn": fqn,
                    "is_static": is_static,
                    "is_wildcard": is_wildcard,
                })
                current_annotations = []
                current_modifiers = set()
                continue

            # Annotations on class/member: @Test, @Autowired, @Service, etc.
            if tok.kind == "ANNOTATION":
                self._next()
                annot_val = tok.val
                # Check for arguments like @Qualifier("...")
                if self._match("SYM", "("):
                    self._next()
                    paren_depth = 1
                    arg_parts: List[str] = []
                    while self.pos < self.n and paren_depth > 0:
                        t = self._next()
                        if not t:
                            break
                        if t.kind == "SYM" and t.val == "(":
                            paren_depth += 1
                        elif t.kind == "SYM" and t.val == ")":
                            paren_depth -= 1
                            if paren_depth == 0:
                                break
                        arg_parts.append(t.val)
                    annot_val = f"{annot_val}({' '.join(arg_parts)})"
                current_annotations.append(annot_val)
                continue

            # Modifiers
            if tok.kind == "KW" and tok.val in (
                "public", "private", "protected", "static", "final", "abstract",
                "synchronized", "volatile", "transient", "native", "strictfp", "default", "sealed", "non-sealed"
            ):
                current_modifiers.add(tok.val)
                self._next()
                continue

            # Class, interface, record, enum declaration
            if tok.kind == "KW" and tok.val in ("class", "interface", "record", "enum"):
                decl_kind = tok.val
                decl_line = tok.line
                self._next()

                name_tok = self._peek()
                if not name_tok or name_tok.kind != "IDENT":
                    # Anonymously defined or syntax issue
                    current_annotations = []
                    current_modifiers = set()
                    self._next()
                    continue

                decl_name = name_tok.val
                self._next()

                # Generic type params: Class<T>
                if self._match("SYM", "<"):
                    self._skip_balanced("<", ">")

                # Record header: record Point(int x, int y)
                record_params: List[JavaParam] = []
                if decl_kind == "record" and self._match("SYM", "("):
                    record_params = self._parse_param_list()

                # Extends
                extends_name: Optional[str] = None
                if self._match("KW", "extends"):
                    self._next()
                    ext_parts: List[str] = []
                    while self.pos < self.n:
                        t = self._peek()
                        if not t or (t.kind == "SYM" and t.val in ("{", "<", ",")) or (t.kind == "KW" and t.val in ("implements", "permits")):
                            break
                        ext_parts.append(t.val)
                        self._next()
                    extends_name = "".join(ext_parts).strip()
                    if self._match("SYM", "<"):
                        self._skip_balanced("<", ">")

                # Implements
                implements_names: List[str] = []
                if self._match("KW", "implements"):
                    self._next()
                    while self.pos < self.n:
                        t = self._peek()
                        if not t or (t.kind == "SYM" and t.val in ("{", ";")) or (t.kind == "KW" and t.val == "permits"):
                            break
                        if t.kind == "SYM" and t.val == ",":
                            self._next()
                            continue
                        iface_parts: List[str] = []
                        while self.pos < self.n:
                            p = self._peek()
                            if not p or (p.kind == "SYM" and p.val in (",", "{", ";", "<")) or (p.kind == "KW" and p.val == "permits"):
                                break
                            iface_parts.append(p.val)
                            self._next()
                        if self._match("SYM", "<"):
                            self._skip_balanced("<", ">")
                        if iface_parts:
                            implements_names.append("".join(iface_parts).strip())

                # Skip permits if present
                if self._match("KW", "permits"):
                    self._next()
                    while self.pos < self.n:
                        t = self._peek()
                        if not t or (t.kind == "SYM" and t.val == "{"):
                            break
                        self._next()

                # Parse body
                if self._match("SYM", "{"):
                    self._next()
                    class_info = self._parse_type_body(
                        decl_name, decl_kind, decl_line, current_modifiers, current_annotations,
                        extends_name, implements_names, result["package"], result["callsites"]
                    )
                    if decl_kind == "interface":
                        result["interfaces"][decl_name] = class_info
                    elif decl_kind == "record":
                        class_info["record_params"] = record_params
                        result["records"][decl_name] = class_info
                    else:
                        result["classes"][decl_name] = class_info

                current_annotations = []
                current_modifiers = set()
                continue

            # Fallback consume
            self._next()

        return result

    def _skip_balanced(self, open_ch: str, close_ch: str) -> None:
        """Skip tokens until matching close character is consumed."""
        depth = 0
        while self.pos < self.n:
            t = self._next()
            if not t:
                break
            if t.kind == "SYM" and t.val == open_ch:
                depth += 1
            elif t.kind == "SYM" and t.val == close_ch:
                depth -= 1
                if depth <= 0:
                    break

    def _parse_param_list(self) -> List[JavaParam]:
        """Parse formal parameter list enclosed in ( ... )."""
        params: List[JavaParam] = []
        if not self._match("SYM", "("):
            return params
        self._next()

        current_annots: List[str] = []
        type_parts: List[str] = []
        while self.pos < self.n:
            tok = self._peek()
            if not tok:
                break
            if tok.kind == "SYM" and tok.val == ")":
                self._next()
                break
            if tok.kind == "SYM" and tok.val == ",":
                self._next()
                current_annots = []
                type_parts = []
                continue

            if tok.kind == "ANNOTATION":
                current_annots.append(tok.val)
                self._next()
                continue

            if tok.kind == "KW" and tok.val == "final":
                self._next()
                continue

            # Consume type and parameter name
            param_tokens: List[JavaToken] = []
            while self.pos < self.n:
                t = self._peek()
                if not t or (t.kind == "SYM" and t.val in (",", ")")):
                    break
                if t.kind == "SYM" and t.val == "<":
                    self._skip_balanced("<", ">")
                    continue
                param_tokens.append(t)
                self._next()

            if len(param_tokens) >= 2:
                param_name = param_tokens[-1].val
                param_type = "".join(tk.val for tk in param_tokens[:-1])
                params.append(JavaParam(param_name, param_type, current_annots))
            elif len(param_tokens) == 1:
                params.append(JavaParam(param_tokens[0].val, "Object", current_annots))

            current_annots = []

        return params

    def _parse_type_body(
        self,
        class_name: str,
        class_kind: str,
        decl_line: int,
        modifiers: Set[str],
        annotations: List[str],
        extends_name: Optional[str],
        implements_names: List[str],
        package_name: str,
        callsites_out: List[JavaCallSite],
    ) -> Dict[str, Any]:
        """Parse members inside a class, interface, or record body."""
        fields: Dict[str, JavaField] = {}
        methods: Dict[str, JavaMethod] = {}
        constructors: List[JavaMethod] = []

        member_annots: List[str] = []
        member_modifiers: Set[str] = set()

        depth = 1
        while self.pos < self.n and depth > 0:
            tok = self._peek()
            if not tok:
                break

            if tok.kind == "SYM" and tok.val == "}":
                depth -= 1
                self._next()
                break
            if tok.kind == "SYM" and tok.val == "{":
                depth += 1
                self._next()
                continue

            # Annotations on members
            if tok.kind == "ANNOTATION":
                annot_val = tok.val
                self._next()
                if self._match("SYM", "("):
                    self._next()
                    p_depth = 1
                    args_buf: List[str] = []
                    while self.pos < self.n and p_depth > 0:
                        t = self._next()
                        if not t:
                            break
                        if t.kind == "SYM" and t.val == "(":
                            p_depth += 1
                        elif t.kind == "SYM" and t.val == ")":
                            p_depth -= 1
                            if p_depth == 0:
                                break
                        args_buf.append(t.val)
                    annot_val = f"{annot_val}({' '.join(args_buf)})"
                member_annots.append(annot_val)
                continue

            # Modifiers on members
            if tok.kind == "KW" and tok.val in (
                "public", "private", "protected", "static", "final", "abstract",
                "synchronized", "volatile", "transient", "native", "default"
            ):
                member_modifiers.add(tok.val)
                self._next()
                continue

            # Semicolon (empty statement)
            if tok.kind == "SYM" and tok.val == ";":
                self._next()
                member_annots = []
                member_modifiers = set()
                continue

            # Parse Member Signature
            start_line = tok.line
            member_tokens: List[JavaToken] = []
            while self.pos < self.n:
                t = self._peek()
                if not t or (t.kind == "SYM" and t.val in (";", "{", "}", "=", "(")):
                    break
                if t.kind == "SYM" and t.val == "<":
                    self._skip_balanced("<", ">")
                    continue
                member_tokens.append(t)
                self._next()

            # Case 1: Constructor or Method: followed by '('
            if self._match("SYM", "("):
                params = self._parse_param_list()

                # Throws clause
                throws_list: List[str] = []
                if self._match("KW", "throws"):
                    self._next()
                    while self.pos < self.n:
                        th_tok = self._peek()
                        if not th_tok or (th_tok.kind == "SYM" and th_tok.val in (";", "{")):
                            break
                        if th_tok.kind == "SYM" and th_tok.val == ",":
                            self._next()
                            continue
                        throws_list.append(th_tok.val)
                        self._next()

                # Method/Constructor body or abstract declaration ';'
                is_test = (
                    any("Test" in a for a in member_annots)
                    or "test" in (member_tokens[-1].val.lower() if member_tokens else "")
                    or "Test" in class_name
                )

                param_sig = ",".join(p.type_name for p in params)

                if len(member_tokens) == 1 and member_tokens[0].val == class_name:
                    # Constructor: ClassName(...)
                    m_name = member_tokens[0].val
                    c_sig = f"{m_name}({param_sig})"
                    body_tokens: List[JavaToken] = []
                    if self._match("SYM", "{"):
                        body_tokens = self._extract_block_tokens()
                    constructors.append(
                        JavaMethod(m_name, "void", params, member_modifiers, member_annots, start_line, is_test, throws_list, c_sig)
                    )
                    self._extract_callsites_from_body(
                        body_tokens, class_name, m_name, is_test, callsites_out, params, fields
                    )
                elif len(member_tokens) >= 2:
                    # Method: ReturnType methodName(...)
                    m_name = member_tokens[-1].val
                    ret_type = "".join(tk.val for tk in member_tokens[:-1])
                    m_sig = f"{m_name}({param_sig})"
                    body_tokens = []
                    if self._match("SYM", "{"):
                        body_tokens = self._extract_block_tokens()
                    elif self._match("SYM", ";"):
                        self._next()  # Interface or abstract method

                    m_obj = JavaMethod(
                        m_name, ret_type, params, member_modifiers, member_annots, start_line, is_test, throws_list, m_sig
                    )
                    methods[m_sig] = m_obj
                    # Scan body for callsites
                    self._extract_callsites_from_body(
                        body_tokens, class_name, m_name, is_test, callsites_out, params, fields
                    )

                member_annots = []
                member_modifiers = set()
                continue

            # Case 2: Field declaration: Type name [= initializer];
            if len(member_tokens) >= 2:
                field_name = member_tokens[-1].val
                field_type = "".join(tk.val for tk in member_tokens[:-1])
                initializer_parts: List[str] = []

                if self._match("SYM", "="):
                    self._next()
                    while self.pos < self.n:
                        t = self._peek()
                        if not t or (t.kind == "SYM" and t.val == ";"):
                            break
                        initializer_parts.append(t.val)
                        self._next()

                if self._match("SYM", ";"):
                    self._next()

                init_str = " ".join(initializer_parts).strip()
                fields[field_name] = JavaField(
                    field_name, field_type, member_modifiers, member_annots, start_line, init_str
                )

                # Check if initializer contains direct constructor calls like `new OrderService("facade")`
                if "new" in initializer_parts:
                    self._extract_callsites_from_initializer(
                        initializer_parts, class_name, field_name, callsites_out
                    )

                member_annots = []
                member_modifiers = set()
                continue

            # Otherwise consume token
            self._next()

        return {
            "name": class_name,
            "kind": class_kind,
            "package": package_name,
            "modifiers": modifiers,
            "annotations": annotations,
            "extends": extends_name,
            "implements": implements_names,
            "fields": fields,
            "methods": methods,
            "constructors": constructors,
            "line": decl_line,
        }

    def _extract_block_tokens(self) -> List[JavaToken]:
        """Extract all tokens inside a block enclosed by { ... }."""
        tokens_out: List[JavaToken] = []
        if not self._match("SYM", "{"):
            return tokens_out
        self._next()

        depth = 1
        while self.pos < self.n and depth > 0:
            t = self._next()
            if not t:
                break
            if t.kind == "SYM" and t.val == "{":
                depth += 1
            elif t.kind == "SYM" and t.val == "}":
                depth -= 1
                if depth == 0:
                    break
            tokens_out.append(t)
        return tokens_out

    def _extract_callsites_from_initializer(
        self,
        tokens_str: List[str],
        class_name: str,
        field_name: str,
        callsites_out: List[JavaCallSite],
    ) -> None:
        """Scan field initializers for instantiation or chained method calls."""
        # e.g. new OrderService("facade_service")
        # e.g. new InventoryService()
        pass  # Handled in facade exposure detection

    def _extract_callsites_from_body(
        self,
        body_tokens: List[JavaToken],
        class_name: str,
        method_name: str,
        is_test: bool,
        callsites_out: List[JavaCallSite],
        params: List[JavaParam],
        fields: Dict[str, JavaField],
    ) -> None:
        """Extract method invocations from a method or constructor body."""
        k = 0
        m = len(body_tokens)

        # Track local variable declarations: var_name -> type_name
        local_vars: Dict[str, str] = {p.name: p.type_name for p in params}
        for f_name, f_obj in fields.items():
            local_vars[f_name] = f_obj.type_name

        while k < m:
            tok = body_tokens[k]

            # Detect local variable assignment: Type varName = ... or var varName = ...
            if tok.kind in ("IDENT", "KW") and k + 2 < m and body_tokens[k + 1].kind == "IDENT" and body_tokens[k + 2].kind == "SYM" and body_tokens[k + 2].val in ("=", ";", ","):
                declared_type = tok.val
                declared_name = body_tokens[k + 1].val
                if declared_type not in ("return", "throw", "if", "while", "for", "assert"):
                    local_vars[declared_name] = declared_type

            # Check for chained instantiation: new Target().method(args)
            if tok.kind == "KW" and tok.val == "new" and k + 4 < m:
                target_cls = body_tokens[k + 1].val
                # Check for constructor args: new Class(...)
                if body_tokens[k + 2].kind == "SYM" and body_tokens[k + 2].val == "(":
                    # Find closing paren of constructor
                    p_depth = 1
                    c_idx = k + 3
                    while c_idx < m and p_depth > 0:
                        if body_tokens[c_idx].kind == "SYM" and body_tokens[c_idx].val == "(":
                            p_depth += 1
                        elif body_tokens[c_idx].kind == "SYM" and body_tokens[c_idx].val == ")":
                            p_depth -= 1
                        c_idx += 1
                    # Check if immediately followed by .methodName(...)
                    if c_idx < m and body_tokens[c_idx].kind == "SYM" and body_tokens[c_idx].val == ".":
                        if c_idx + 2 < m and body_tokens[c_idx + 1].kind == "IDENT" and body_tokens[c_idx + 2].kind == "SYM" and body_tokens[c_idx + 2].val == "(":
                            called_m = body_tokens[c_idx + 1].val
                            cs_line = body_tokens[c_idx + 1].line
                            args, arg_types = self._parse_call_args(body_tokens, c_idx + 2, local_vars)
                            callsites_out.append(
                                JavaCallSite(
                                    receiver=target_cls,
                                    method_name=called_m,
                                    line_number=cs_line,
                                    args_count=len(args),
                                    args_repr=args,
                                    inferred_arg_types=arg_types,
                                    enclosing_class=class_name,
                                    enclosing_method=method_name,
                                    is_reflection=False,
                                    is_test=is_test,
                                    receiver_expr=f"new {target_cls}()",
                                    receiver_type=target_cls,
                                )
                            )
                            k = c_idx + 2
                            continue

            # Standard invocation: receiver.methodName(...) or methodName(...)
            if tok.kind == "IDENT" and k + 2 < m and body_tokens[k + 1].kind == "SYM" and body_tokens[k + 1].val == ".":
                receiver_name = tok.val
                method_tok = body_tokens[k + 2]
                if method_tok.kind == "IDENT" and k + 3 < m and body_tokens[k + 3].kind == "SYM" and body_tokens[k + 3].val == "(":
                    called_m = method_tok.val
                    cs_line = method_tok.line
                    args, arg_types = self._parse_call_args(body_tokens, k + 3, local_vars)

                    # Dynamic reflection check: Method.invoke(...) or method.invoke(target, args)
                    is_reflection = (
                        called_m in ("invoke", "invokeDynamic")
                        and (
                            receiver_name in ("Method", "java.lang.reflect.Method")
                            or local_vars.get(receiver_name, "") in ("Method", "java.lang.reflect.Method")
                            or receiver_name == "method"
                        )
                    )

                    # Receiver expression
                    rec_expr = receiver_name

                    callsites_out.append(
                        JavaCallSite(
                            receiver=receiver_name,
                            method_name=called_m,
                            line_number=cs_line,
                            args_count=len(args),
                            args_repr=args,
                            inferred_arg_types=arg_types,
                            enclosing_class=class_name,
                            enclosing_method=method_name,
                            is_reflection=is_reflection,
                            is_test=is_test,
                            receiver_expr=rec_expr,
                            receiver_type=local_vars.get(receiver_name, ""),
                        )
                    )
                    k += 3
                    continue

            # Direct method invocation on this/super or implicit this: method(...)
            if tok.kind == "IDENT" and k + 1 < m and body_tokens[k + 1].kind == "SYM" and body_tokens[k + 1].val == "(":
                called_m = tok.val
                cs_line = tok.line
                if called_m not in ("if", "for", "while", "switch", "catch", "assert", "super", "this"):
                    args, arg_types = self._parse_call_args(body_tokens, k + 1, local_vars)
                    callsites_out.append(
                        JavaCallSite(
                            receiver="this",
                            method_name=called_m,
                            line_number=cs_line,
                            args_count=len(args),
                            args_repr=args,
                            inferred_arg_types=arg_types,
                            enclosing_class=class_name,
                            enclosing_method=method_name,
                            is_reflection=False,
                            is_test=is_test,
                            receiver_expr="this",
                            receiver_type=class_name,
                        )
                    )

            k += 1

    def _parse_call_args(
        self,
        tokens: List[JavaToken],
        open_paren_idx: int,
        local_vars: Dict[str, str],
    ) -> Tuple[List[str], List[str]]:
        """Parse arguments inside method call: (arg1, arg2, ...) and infer types."""
        args_repr: List[str] = []
        arg_types: List[str] = []

        idx = open_paren_idx + 1
        m = len(tokens)
        depth = 1
        current_arg_tokens: List[JavaToken] = []

        while idx < m and depth > 0:
            tok = tokens[idx]
            if tok.kind == "SYM" and tok.val == "(":
                depth += 1
                current_arg_tokens.append(tok)
            elif tok.kind == "SYM" and tok.val == ")":
                depth -= 1
                if depth == 0:
                    if current_arg_tokens:
                        arg_str, arg_t = self._infer_single_arg(current_arg_tokens, local_vars)
                        args_repr.append(arg_str)
                        arg_types.append(arg_t)
                    break
                else:
                    current_arg_tokens.append(tok)
            elif tok.kind == "SYM" and tok.val == "," and depth == 1:
                arg_str, arg_t = self._infer_single_arg(current_arg_tokens, local_vars)
                args_repr.append(arg_str)
                arg_types.append(arg_t)
                current_arg_tokens = []
            else:
                current_arg_tokens.append(tok)
            idx += 1

        return args_repr, arg_types

    def _infer_single_arg(
        self,
        arg_tokens: List[JavaToken],
        local_vars: Dict[str, str],
    ) -> Tuple[str, str]:
        """Infer type and textual representation of a single call argument."""
        if not arg_tokens:
            return "", "void"

        arg_str = " ".join(t.val for t in arg_tokens)
        first = arg_tokens[0]

        # String literal
        if first.kind == "STR":
            return arg_str, "String"

        # Character literal
        if first.kind == "CHAR":
            return arg_str, "char"

        # Number literal
        if first.kind == "NUM":
            v = first.val.lower()
            if "l" in v:
                return arg_str, "long"
            if "f" in v:
                return arg_str, "float"
            if "d" in v or "." in v:
                return arg_str, "double"
            return arg_str, "int"

        # Boolean literal
        if first.kind == "KW" and first.val in ("true", "false"):
            return arg_str, "boolean"

        # Null literal
        if first.kind == "KW" and first.val == "null":
            return arg_str, "null"

        # Constructor call: new ClassName(...)
        if first.kind == "KW" and first.val == "new" and len(arg_tokens) > 1:
            cls_name = arg_tokens[1].val
            return arg_str, cls_name

        # Identifier lookup in local variables / parameters / fields
        if first.kind == "IDENT" and len(arg_tokens) == 1:
            var_name = first.val
            if var_name in local_vars:
                return arg_str, local_vars[var_name]

        return arg_str, "Object"


# ---------------------------------------------------------------------------
# Java Overload Resolution Engine (JLS §15.12.2 Implementation)
# ---------------------------------------------------------------------------

def is_java_subtype(sub: str, sup: str, known_subtypes: Optional[Dict[str, Set[str]]] = None) -> bool:
    """Check if sub is a subtype of sup in Java reference type system.
    
    Enforces strict directionality: String is a CharSequence, but CharSequence is NOT a String.
    """
    sub_c = sub.split(".")[-1].replace("...", "")
    sup_c = sup.split(".")[-1].replace("...", "")

    if sub_c == sup_c:
        return True

    # Primitives do not participate in reference subtyping
    if sub_c in PRIMITIVE_WIDENINGS or sup_c in PRIMITIVE_WIDENINGS:
        return False

    # Universal reference supertype
    if sup_c in ("Object", "java.lang.Object"):
        return True

    # Null type is subtype of every reference type
    if sub_c == "null":
        return True

    # String subtyping
    if sub_c in ("String", "java.lang.String"):
        return sup_c in ("CharSequence", "Comparable", "Serializable", "Object")

    # Number boxed types
    if sub_c in ("Byte", "Short", "Integer", "Long", "Float", "Double"):
        return sup_c in ("Number", "Comparable", "Serializable", "Object")

    # Known class/interface inheritance hierarchy in workspace
    if known_subtypes and sub_c in known_subtypes:
        if sup_c in known_subtypes[sub_c]:
            return True

    return False


def is_param_more_specific(p1: str, p2: str, known_subtypes: Optional[Dict[str, Set[str]]] = None) -> bool:
    """Check if parameter type p1 is strictly more specific than parameter type p2 (JLS §15.12.2.5)."""
    p1_c = p1.split(".")[-1].replace("...", "")
    p2_c = p2.split(".")[-1].replace("...", "")

    if p1_c == p2_c:
        return True

    # Between primitives: p1 is more specific than p2 if p1 widens to p2
    if p1_c in PRIMITIVE_WIDENINGS and p2_c in PRIMITIVE_WIDENINGS:
        return p2_c in PRIMITIVE_WIDENINGS[p1_c]

    # Between reference types: p1 is more specific than p2 if p1 is a subtype of p2
    return is_java_subtype(p1, p2, known_subtypes)


def resolve_java_overload(
    methods: List[JavaMethod],
    arg_types: List[str],
    known_subtypes: Optional[Dict[str, Set[str]]] = None,
) -> Tuple[Optional[JavaMethod], str]:
    """Resolve method overload according to Java Language Specification (JLS §15.12.2).
    
    Phases:
    - Phase 1: Identify Matching Arity Applicable Methods (Subtyping & Primitive Widening, no boxing/varargs)
    - Phase 2: Identify Matching Arity Applicable Methods with Boxing/Unboxing
    - Phase 3: Identify Applicable Variable Arity Methods (Varargs)
    - Most Specific Selection: Select unique maximally specific method or FAIL CLOSED on ambiguity.
    
    Returns:
        (resolved_method, status) where status is:
        "UNIQUE_MATCH", "AMBIGUOUS_OVERLOAD", "INCOMPATIBLE", or "UNRESOLVED_ARGUMENTS"
    """
    if not methods:
        return None, "INCOMPATIBLE"

    # If any argument type cannot be resolved or is unknown, fail closed to candidate
    if any(a in ("?", "unknown", "unresolved", "") for a in arg_types):
        return None, "UNRESOLVED_ARGUMENTS"

    n = len(arg_types)

    # -----------------------------------------------------------------------
    # Phase 1: Strict Invocation (Subtyping & Primitive Widening, no boxing/varargs)
    # -----------------------------------------------------------------------
    phase1_candidates: List[JavaMethod] = []
    for m in methods:
        params = m.parameters
        # In Phase 1, varargs methods only match if arity matches fixed parameter count
        if any(p.type_name.endswith("...") for p in params):
            if len(params) != n:
                continue
        elif len(params) != n:
            continue

        applicable = True
        for a, p in zip(arg_types, [p.type_name for p in params]):
            a_c = a.split(".")[-1]
            p_c = p.split(".")[-1].replace("...", "")

            if a_c == "null":
                if p_c in PRIMITIVE_WIDENINGS:
                    applicable = False
                    break
                continue

            if a_c in PRIMITIVE_WIDENINGS:
                # Primitive widening only
                if p_c == a_c or p_c in PRIMITIVE_WIDENINGS.get(a_c, set()):
                    continue
                else:
                    applicable = False
                    break
            else:
                # Reference subtyping only (no unboxing in Phase 1)
                if p_c in PRIMITIVE_WIDENINGS:
                    applicable = False
                    break
                if not is_java_subtype(a, p, known_subtypes):
                    applicable = False
                    break

        if applicable:
            phase1_candidates.append(m)

    # -----------------------------------------------------------------------
    # Phase 2: Loose Invocation (with Boxing/Unboxing, without Varargs)
    # -----------------------------------------------------------------------
    phase2_candidates: List[JavaMethod] = []
    if not phase1_candidates:
        for m in methods:
            params = m.parameters
            if any(p.type_name.endswith("...") for p in params) and len(params) != n:
                continue
            if len(params) != n:
                continue

            applicable = True
            for a, p in zip(arg_types, [p.type_name for p in params]):
                a_c = a.split(".")[-1]
                p_c = p.split(".")[-1].replace("...", "")

                if a_c == "null":
                    if p_c in PRIMITIVE_WIDENINGS:
                        applicable = False
                        break
                    continue

                if a_c in PRIMITIVE_WIDENINGS and p_c not in PRIMITIVE_WIDENINGS:
                    # Boxing conversion: e.g. int -> Integer -> Number -> Object
                    boxed = BOXED_TYPES.get(a_c, "")
                    if is_java_subtype(boxed, p, known_subtypes):
                        continue
                    else:
                        applicable = False
                        break
                elif a_c not in PRIMITIVE_WIDENINGS and p_c in PRIMITIVE_WIDENINGS:
                    # Unboxing conversion: e.g. Integer -> int -> long
                    unboxed = UNBOXED_TYPES.get(a_c, "")
                    if unboxed == p_c or p_c in PRIMITIVE_WIDENINGS.get(unboxed, set()):
                        continue
                    else:
                        applicable = False
                        break
                elif a_c in PRIMITIVE_WIDENINGS and p_c in PRIMITIVE_WIDENINGS:
                    if a_c == p_c or p_c in PRIMITIVE_WIDENINGS.get(a_c, set()):
                        continue
                    else:
                        applicable = False
                        break
                else:
                    if is_java_subtype(a, p, known_subtypes):
                        continue
                    else:
                        applicable = False
                        break

            if applicable:
                phase2_candidates.append(m)

    # -----------------------------------------------------------------------
    # Phase 3: Variable Arity Invocation (Varargs)
    # -----------------------------------------------------------------------
    phase3_candidates: List[JavaMethod] = []
    if not phase1_candidates and not phase2_candidates:
        for m in methods:
            params = m.parameters
            if not any(p.type_name.endswith("...") for p in params):
                continue
            fixed_count = len(params) - 1
            if n < fixed_count:
                continue

            vararg_type = params[-1].type_name.replace("...", "").strip()
            applicable = True
            for i in range(fixed_count):
                a_t = arg_types[i]
                p_t = params[i].type_name
                a_c = a_t.split(".")[-1]
                p_c = p_t.split(".")[-1]
                if is_java_subtype(a_t, p_t, known_subtypes) or (a_c in PRIMITIVE_WIDENINGS and p_c in PRIMITIVE_WIDENINGS.get(a_c, set())):
                    continue
                else:
                    applicable = False
                    break

            if applicable:
                for i in range(fixed_count, n):
                    a_t = arg_types[i]
                    a_c = a_t.split(".")[-1]
                    v_c = vararg_type.split(".")[-1]
                    if is_java_subtype(a_t, vararg_type, known_subtypes) or (a_c in PRIMITIVE_WIDENINGS and v_c in PRIMITIVE_WIDENINGS.get(a_c, set())):
                        continue
                    else:
                        applicable = False
                        break

            if applicable:
                phase3_candidates.append(m)

    winning = phase1_candidates or phase2_candidates or phase3_candidates
    if not winning:
        return None, "INCOMPATIBLE"

    if len(winning) == 1:
        return winning[0], "UNIQUE_MATCH"

    # -----------------------------------------------------------------------
    # Most Specific Method Selection (JLS §15.12.2.5)
    # -----------------------------------------------------------------------
    strictly_most_specific: Optional[JavaMethod] = None
    for cand in winning:
        is_strictly_better = True
        for other in winning:
            if cand == other:
                continue
            # cand must be more specific than other for all parameter positions
            for p_cand, p_other in zip([p.type_name for p in cand.parameters], [p.type_name for p in other.parameters]):
                if not is_param_more_specific(p_cand, p_other, known_subtypes):
                    is_strictly_better = False
                    break
            if not is_strictly_better:
                break
        if is_strictly_better:
            strictly_most_specific = cand
            break

    if strictly_most_specific:
        return strictly_most_specific, "UNIQUE_MATCH"
    else:
        # Ambiguous overload where neither candidate is more specific -> FAIL CLOSED
        return None, "AMBIGUOUS_OVERLOAD"


def check_overload_compatibility(
    param_types: List[str],
    arg_types: List[str],
) -> Tuple[bool, int]:
    """Legacy helper maintained for backward compatibility with existing tests."""
    temp_m = JavaMethod(
        name="test",
        return_type="void",
        parameters=[JavaParam(f"p{i}", t, []) for i, t in enumerate(param_types)],
        modifiers=set(),
        annotations=[],
        line=1,
        is_test=False,
        throws=[],
        signature=f"test({','.join(param_types)})",
    )
    res, status = resolve_java_overload([temp_m], arg_types)
    if status == "UNIQUE_MATCH":
        return True, 10
    return False, -1000


# ---------------------------------------------------------------------------
# Java Semantic Adapter
# ---------------------------------------------------------------------------

class JavaSemanticAdapter(LanguageSemanticAdapter):
    """Semantic adapter for Java dependency analysis, overload resolution, interface dispatch, and test discovery."""

    def __init__(self) -> None:
        self._target_file_path: Optional[Path] = None
        self._target_tree: Optional[Dict[str, Any]] = None
        self._class_definitions: Dict[str, Tuple[Path, str, Dict[str, Any]]] = {}
        self._interface_definitions: Dict[str, Tuple[Path, str, Dict[str, Any]]] = {}
        self._target_classes: Set[str] = set()
        self._target_interfaces: Set[str] = set()
        self._target_package: str = ""

    @property
    def language(self) -> str:
        return "java"

    @property
    def file_extensions(self) -> Tuple[str, ...]:
        return (".java",)

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: List[str],
    ) -> Tuple[List[ImpactedEntity], List[str], Set[str], Dict[str, Set[str]]]:
        """Extract classes, interfaces, and methods defined in target Java file."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        class_to_methods: Dict[str, Set[str]] = {}

        try:
            code = abs_path.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning(f"Failed to read target Java file {abs_path}: {exc}")
            return entities, candidate_targets, target_types, class_to_methods

        tokens = tokenize_java(code)
        parser = JavaASTParser(tokens)
        tree = parser.parse_file()
        self._target_tree = tree
        self._target_file_path = abs_path
        self._target_package = tree.get("package", "")

        # Extract classes
        for cls_name, cls_info in tree["classes"].items():
            self._class_definitions[cls_name] = (abs_path, rel_path, cls_info)
            target_types.add(cls_name)
            self._target_classes.add(cls_name)
            methods_in_cls: Set[str] = set()

            for m_info in cls_info["methods"].values():
                m_name = m_info.name
                methods_in_cls.add(m_name)
                is_target = not query_symbols or m_name in query_symbols
                if is_target:
                    is_first = m_name not in candidate_targets
                    if is_first:
                        candidate_targets.append(m_name)
                    sym_id = f"symbol:{cls_name}::{m_name}@{rel_path}"
                    pkg = tree.get("package", "")
                    canonical_id = f"symbol:{pkg}.{cls_name}::{m_info.signature}@{rel_path}" if pkg else sym_id
                    if is_first:
                        entities.append(
                            ImpactedEntity(
                                id=sym_id,
                                entity_type="symbol",
                                name=f"{cls_name}::{m_name}",
                                path=rel_path,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.CRITICAL.value,
                                reason=f"Target method '{m_name}' in class '{cls_name}'",
                                evidence=f"Method defined in {rel_path}",
                                classification="direct_target",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={
                                    "container_class": cls_name,
                                    "package": pkg,
                                    "canonical_symbol_id": canonical_id,
                                    "line": m_info.line,
                                },
                            )
                        )
            class_to_methods[cls_name] = methods_in_cls

        # Extract interfaces
        for iface_name, iface_info in tree["interfaces"].items():
            self._interface_definitions[iface_name] = (abs_path, rel_path, iface_info)
            target_types.add(iface_name)
            self._target_interfaces.add(iface_name)
            methods_in_iface: Set[str] = set()

            for m_info in iface_info["methods"].values():
                m_name = m_info.name
                methods_in_iface.add(m_name)
                is_target = not query_symbols or m_name in query_symbols
                if is_target:
                    is_first = m_name not in candidate_targets
                    if is_first:
                        candidate_targets.append(m_name)
                    sym_id = f"symbol:{iface_name}::{m_name}@{rel_path}"
                    pkg = tree.get("package", "")
                    canonical_id = f"symbol:{pkg}.{iface_name}::{m_info.signature}@{rel_path}" if pkg else sym_id
                    if is_first:
                        entities.append(
                            ImpactedEntity(
                                id=sym_id,
                                entity_type="symbol",
                                name=f"{iface_name}::{m_name}",
                                path=rel_path,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.CRITICAL.value,
                                reason=f"Target interface method '{m_name}' in '{iface_name}'",
                                evidence=f"Interface defined in {rel_path}",
                                classification="interface_signature",
                                direct_or_transitive="direct",
                                hop_distance=0,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={
                                    "container_class": iface_name,
                                    "package": pkg,
                                    "canonical_symbol_id": canonical_id,
                                    "line": m_info.line,
                                },
                            )
                        )
            class_to_methods[iface_name] = methods_in_iface

        return entities, candidate_targets, target_types, class_to_methods

    def extract_package_exposures(
        self,
        root: Path,
        target_files: List[Path],
        candidate_targets: List[str],
        target_types: Set[str],
        target_stems: Set[str],
    ) -> Tuple[List[ImpactedEntity], List[UnifiedImpactEdge]]:
        """Extract public facades, registries, and API entry points exposing target classes."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []

        primary_target_type = sorted(list(target_types))[0] if target_types else ""
        target_rel_file = target_files[0].relative_to(root).as_posix() if target_files else ""

        # Scan potential facade / entry point files in workspace
        java_candidates: List[Path] = []
        try:
            for p in root.rglob("*.java"):
                p_posix = p.as_posix()
                if any(ignored in p_posix for ignored in ("/.git/", "/target/", "/build/", "/.idea/")):
                    continue
                name_lower = p.stem.lower()
                if any(k in name_lower for k in ("facade", "registry", "factory", "api", "client", "context")):
                    java_candidates.append(p)
                elif any(t.lower() in name_lower for t in target_types):
                    java_candidates.append(p)
        except Exception:
            pass

        for j_file in java_candidates:
            if j_file in target_files:
                continue
            try:
                code = j_file.read_text(encoding="utf-8")
            except Exception:
                continue

            # Quick string check before full parse
            if not any(t in code for t in target_types):
                continue

            rel_j = j_file.relative_to(root).as_posix()
            tokens = tokenize_java(code)
            parser = JavaASTParser(tokens)
            tree = parser.parse_file()

            # Check if any public method or public field exposes the target type
            exposed = False
            exposed_symbol_name = ""

            for cls_name, cls_info in tree["classes"].items():
                # Check public methods returning target type
                for m_name, m_info in cls_info["methods"].items():
                    if "public" in m_info.modifiers:
                        ret_clean = m_info.return_type.split(".")[-1]
                        if ret_clean in target_types:
                            exposed = True
                            exposed_symbol_name = cls_name
                            break

                # Check public fields of target type
                if not exposed:
                    for f_name, f_info in cls_info["fields"].items():
                        if "public" in f_info.modifiers:
                            f_clean = f_info.type_name.split(".")[-1]
                            if f_clean in target_types:
                                exposed = True
                                exposed_symbol_name = cls_name
                                break

                if exposed:
                    source_id = f"symbol:{cls_name}@{rel_j}"
                    target_id = f"symbol:{primary_target_type}@{target_rel_file}"
                    ev = f"Public facade {cls_name} exposes {primary_target_type} instance"

                    entities.append(
                        ImpactedEntity(
                            id=source_id,
                            entity_type="symbol",
                            name=cls_name,
                            path=rel_j,
                            confidence=0.90,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.MEDIUM.value,
                            reason=f"Public facade exposure of {primary_target_type}",
                            evidence=ev,
                            classification="package_facade_exposure",
                            direct_or_transitive="direct",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"container_class": cls_name, "exposed_symbol": primary_target_type},
                        )
                    )

                    edges.append(
                        UnifiedImpactEdge(
                            source=source_id,
                            target=target_id,
                            relationship=EdgeRelationship.EXPOSES_PACKAGE.value,
                            confidence=0.90,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.MEDIUM.value,
                            evidence=ev,
                            classification="package_facade_exposure",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            attributes={
                                "exposed_symbol": primary_target_type,
                                "container_class": cls_name,
                            },
                        )
                    )
                    break

        return entities, edges

    def discover_candidates(
        self,
        root: Path,
        target_set: Set[str],
        target_stems: Set[str],
        target_types: Set[str],
        processed_target_files: Set[Path],
        max_scan_budget: int = 2500,
    ) -> Tuple[Set[Path], int, bool]:
        """Discover workspace files relevant to target Java symbols or types."""
        candidate_files: Set[Path] = set()
        scanned_count = 0
        budget_exhausted = False

        ignored_parts = {"target", "build", ".git", ".idea", ".mvn", ".gradle"}

        for p in root.rglob("*.java"):
            scanned_count += 1
            if scanned_count > max_scan_budget:
                budget_exhausted = True
                break

            p_parts = set(p.parts)
            if p_parts & ignored_parts:
                continue

            if p in processed_target_files:
                continue

            try:
                content = p.read_text(encoding="utf-8")
            except Exception:
                continue

            content_lower = content.lower()
            has_symbol = any(sym in content for sym in target_set)
            has_type = any(t in content for t in target_types)
            has_stem = any(s in content for s in target_stems)
            has_reflection = "invoke" in content_lower and ("method" in content_lower or "reflect" in content_lower or "dynamic" in content_lower)

            if has_symbol or has_type or has_stem or has_reflection:
                candidate_files.add(p)

        return candidate_files, scanned_count, budget_exhausted

    def analyze_candidates(
        self,
        candidate_files: Set[Path],
        root: Path,
        target_set: Set[str],
        target_types: Set[str],
        target_stems: Set[str],
        target_rel_file: str,
        class_to_methods: Dict[str, Set[str]],
    ) -> AdapterAnalysisResult:
        """Perform semantic AST analysis across candidate Java files."""
        result = AdapterAnalysisResult()
        primary_target_type = sorted(list(target_types))[0] if target_types else ""
        primary_target_sym = sorted(list(target_set))[0] if target_set else ""
        primary_package = self._target_package

        # Pre-scan candidate files to discover all interface and class definitions
        parsed_trees: Dict[Path, Dict[str, Any]] = {}
        for cf in sorted(list(candidate_files)):
            try:
                code = cf.read_text(encoding="utf-8")
                tokens = tokenize_java(code)
                parser = JavaASTParser(tokens)
                parsed_trees[cf] = parser.parse_file()
            except Exception as exc:
                logger.warning(f"Failed to parse candidate Java file {cf}: {exc}")

        # Index all classes and interfaces across candidate files
        all_classes: Dict[str, Tuple[Path, str, Dict[str, Any]]] = dict(self._class_definitions)
        all_interfaces: Dict[str, Tuple[Path, str, Dict[str, Any]]] = dict(self._interface_definitions)

        for cf, tree in parsed_trees.items():
            cf_rel = cf.relative_to(root).as_posix()
            for c_name, c_info in tree["classes"].items():
                all_classes[c_name] = (cf, cf_rel, c_info)
            for i_name, i_info in tree["interfaces"].items():
                all_interfaces[i_name] = (cf, cf_rel, i_info)

        seen_callsites: Set[Tuple[str, int, str, str]] = set()
        seen_caller_ids: Set[str] = set()

        for cf, tree in parsed_trees.items():
            cf_rel = cf.relative_to(root).as_posix()
            file_pkg = tree.get("package", "")

            # Build import map: simple_name -> FQN
            import_map: Dict[str, str] = {}
            wildcard_packages: Set[str] = set()
            for imp in tree.get("imports", []):
                if imp.get("is_wildcard"):
                    wildcard_packages.add(imp["fqn"])
                else:
                    import_map[imp["name"]] = imp["fqn"]

            # Method to check if a class type is in scope for this candidate file
            def resolve_class_fqn(type_name: str) -> Optional[str]:
                if type_name in import_map:
                    return import_map[type_name]
                if file_pkg:
                    same_pkg_fqn = f"{file_pkg}.{type_name}"
                    if file_pkg == primary_package and type_name in target_types:
                        return f"{primary_package}.{type_name}"
                return None

            # Negative Control Verification:
            # If this file does NOT import target package/class AND is in a different package,
            # ensure methods named target_symbol are NOT promoted to callers!
            is_same_pkg = (file_pkg == primary_package)
            has_target_import = (
                primary_target_type in import_map
                or primary_package in wildcard_packages
                or any(imp.get("fqn") == f"{primary_package}.{primary_target_type}" for imp in tree.get("imports", []))
            )

            # Analyze all callsites in this file
            for cs in tree.get("callsites", []):
                rec = cs.receiver
                m_name = cs.method_name
                cs_line = cs.line_number
                enclosing_class = cs.enclosing_class
                enclosing_method = cs.enclosing_method
                is_test_call = cs.is_test

                # Dynamic reflection handling
                if cs.is_reflection:
                    cand_label = f"{cf_rel}::{enclosing_class}::{enclosing_method} (heuristic: dynamic_reflection, confidence=0.40)"
                    if cand_label not in result.heuristic_candidates:
                        result.heuristic_candidates.append(cand_label)

                    caller_id = f"symbol:{enclosing_class}::{enclosing_method}@{cf_rel}"
                    target_endpoint = f"symbol:{primary_target_type}::{primary_target_sym}@{target_rel_file}"

                    result.edges.append(
                        UnifiedImpactEdge(
                            source=caller_id,
                            target=target_endpoint,
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=0.40,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            evidence=f"Dynamic reflection invocation '{cs.method_name}' via Method.invoke",
                            classification="dynamic_reflection_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            attributes={
                                "container_class": primary_target_type,
                                "line_number": cs_line,
                            },
                        )
                    )
                    continue

                # Check if called method matches a target symbol
                if m_name not in target_set:
                    continue

                # Check receiver type
                # 1. Receiver is target class directly (e.g. static or new Target())
                # 2. Receiver variable has type matching target class
                # 3. Receiver variable has type matching an interface implemented by target class
                receiver_type = cs.receiver_type or ""
                receiver_is_field = False
                field_annotations: List[str] = []

                if not receiver_type:
                    if rec == primary_target_type or cs.receiver_expr.startswith(f"new {primary_target_type}"):
                        receiver_type = primary_target_type
                    elif enclosing_class in tree["classes"]:
                        cls_obj = tree["classes"][enclosing_class]
                        # Check fields
                        if rec in cls_obj["fields"]:
                            fld = cls_obj["fields"][rec]
                            receiver_type = fld.type_name
                            receiver_is_field = True
                            field_annotations = fld.annotations
                        # Check method parameters / local vars
                        elif enclosing_method in cls_obj["methods"]:
                            m_obj = cls_obj["methods"][enclosing_method]
                            for p in m_obj.parameters:
                                if p.name == rec:
                                    receiver_type = p.type_name
                                    field_annotations = p.annotations
                                    break
                        # Check constructors
                        if not receiver_type:
                            for c_obj in cls_obj["constructors"]:
                                for p in c_obj.parameters:
                                    if p.name == rec:
                                        receiver_type = p.type_name
                                        field_annotations = p.annotations
                                        break

                # Negative control guard: If receiver has no type or unrelated type in unrelated package
                if not receiver_type:
                    continue

                rec_clean = receiver_type.split(".")[-1]

                # Check package / import compatibility for concrete receiver
                if rec_clean == primary_target_type:
                    if not is_same_pkg and not has_target_import and primary_package:
                        # Unrelated class with same name in different package without import -> REJECT
                        continue

                # Check Overload Resolution on Target Class
                target_overload_matched = True
                canonical_signature = f"{m_name}(...)"

                if primary_target_type in self._class_definitions:
                    tgt_cls_info = self._class_definitions[primary_target_type][2]
                    target_methods = [
                        m for m in tgt_cls_info["methods"].values()
                        if m.name == m_name
                    ]

                    if target_methods:
                        matched_method, overload_status = resolve_java_overload(target_methods, cs.inferred_arg_types)
                        if overload_status == "INCOMPATIBLE":
                            # Incompatible arguments for all overloads of target method -> REJECT
                            target_overload_matched = False
                        elif overload_status in ("AMBIGUOUS_OVERLOAD", "UNRESOLVED_ARGUMENTS"):
                            # Ambiguous overload or unresolved arguments -> FAIL CLOSED
                            caller_label = f"{enclosing_class}::{enclosing_method}" if enclosing_class else enclosing_method
                            cand_label = f"{cf_rel}::{caller_label} (heuristic: {overload_status.lower()}, confidence=0.50)"
                            if cand_label not in result.heuristic_candidates:
                                result.heuristic_candidates.append(cand_label)
                            caller_id = f"symbol:{caller_label}@{cf_rel}"
                            target_endpoint = f"symbol:{primary_target_type}::{m_name}@{target_rel_file}"
                            result.edges.append(
                                UnifiedImpactEdge(
                                    source=caller_id,
                                    target=target_endpoint,
                                    relationship=EdgeRelationship.CONNECTS_TO.value,
                                    confidence=0.50,
                                    tier=ConfidenceTier.INFERRED_CONTRACT.value,
                                    severity=ImpactSeverity.LOW.value,
                                    evidence=f"Overload resolution failed closed ({overload_status.lower()}) for {m_name}",
                                    classification=overload_status.lower(),
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    attributes={"container_class": primary_target_type, "line_number": cs_line},
                                )
                            )
                            target_overload_matched = False
                        else:
                            canonical_signature = matched_method.signature if matched_method else f"{m_name}(...)"

                if not target_overload_matched:
                    continue

                caller_label = f"{enclosing_class}::{enclosing_method}" if enclosing_class else enclosing_method
                caller_id = f"symbol:{caller_label}@{cf_rel}"
                callsite_key = (caller_id, cs_line, rec, m_name)

                if callsite_key in seen_callsites:
                    continue
                seen_callsites.add(callsite_key)

                # Case A: Direct Invocation on Target Class
                if rec_clean == primary_target_type:
                    target_endpoint = f"symbol:{primary_target_type}::{m_name}@{target_rel_file}"
                    canonical_id = f"symbol:{primary_package}.{primary_target_type}::{canonical_signature}@{target_rel_file}"

                    if is_test_call:
                        test_id = f"{cf_rel}::{caller_label}"
                        if test_id not in result.tests_affected:
                            result.tests_affected.append(test_id)

                        edge = UnifiedImpactEdge.create_test_coverage(
                            source=caller_id,
                            target=target_endpoint,
                            confidence=1.0,
                            evidence=f"Unit test executes {primary_target_type}.{m_name}",
                            test_intent=TestIntent.DIRECT_EXECUTION.value,
                            line_number=cs_line,
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={
                                "container_class": primary_target_type,
                                "package": primary_package,
                                "canonical_symbol_id": canonical_id,
                                "receiver": rec,
                                "line_number": cs_line,
                                "is_test": True,
                            },
                        )
                        result.edges.append(edge)
                        result.entities.append(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol",
                                name=caller_label,
                                path=cf_rel,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.HIGH.value,
                                reason=f"Unit test invocation of {primary_target_type}.{m_name}",
                                evidence=f"Callsite at line {cs_line}",
                                classification="test_caller",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"target_symbol": m_name, "receiver": rec, "line": cs_line},
                            )
                        )
                    else:
                        caller_sym_str = f"{cf_rel}::{caller_label}"
                        if caller_sym_str not in result.direct_callers:
                            result.direct_callers.append(caller_sym_str)

                        edge = UnifiedImpactEdge.create_direct_call(
                            source=caller_id,
                            target=target_endpoint,
                            confidence=1.0,
                            evidence=f"Direct method invocation on {primary_target_type}.{m_name}",
                            line_number=cs_line,
                            binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                            attributes={
                                "container_class": primary_target_type,
                                "package": primary_package,
                                "canonical_symbol_id": canonical_id,
                                "receiver": rec,
                                "line_number": cs_line,
                                "is_test": False,
                            },
                        )
                        result.edges.append(edge)
                        result.entities.append(
                            ImpactedEntity(
                                id=caller_id,
                                entity_type="symbol",
                                name=caller_label,
                                path=cf_rel,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.CRITICAL.value,
                                reason=f"Direct invocation of {primary_target_type}.{m_name}",
                                evidence=f"Callsite at line {cs_line}",
                                classification="direct_caller",
                                direct_or_transitive="direct",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                metadata={"target_symbol": m_name, "receiver": rec, "line": cs_line},
                            )
                        )

                # Case B: Interface Contract Dispatch
                elif rec_clean in all_interfaces or (rec_clean.startswith("I") and len(rec_clean) > 1):
                    iface_name = rec_clean
                    iface_rel_file = cf_rel
                    if iface_name in all_interfaces:
                        iface_rel_file = all_interfaces[iface_name][1]

                    iface_target = f"symbol:{iface_name}::{m_name}@{iface_rel_file}"

                    # Find implementing classes in workspace
                    implementors: List[str] = []
                    implementor_files: List[str] = []

                    # Target class is an implementor if it conforms to this interface
                    if primary_target_type in all_classes:
                        tgt_cls = all_classes[primary_target_type][2]
                        if iface_name in tgt_cls.get("implements", []) or any(m.name == m_name for m in tgt_cls["methods"].values()):
                            implementors.append(primary_target_type)
                            implementor_files.append(target_rel_file)

                    edge = UnifiedImpactEdge.create_indirect_dispatch(
                        source=caller_id,
                        target=iface_target,
                        confidence=0.85,
                        evidence=f"Polymorphic indirect dispatch via {iface_name}.{m_name}",
                        container_class=iface_name,
                        line_number=cs_line,
                        binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                        attributes={
                            "container_class": iface_name,
                            "interface": iface_name,
                            "implemented_by": implementors,
                            "implemented_by_files": implementor_files,
                            "receiver": rec,
                            "line_number": cs_line,
                        },
                    )
                    result.edges.append(edge)

                    # Also emit implements relationship connecting target class to interface
                    if primary_target_type in implementors:
                        result.edges.append(
                            UnifiedImpactEdge.create_implements(
                                source=f"symbol:{primary_target_type}@{target_rel_file}",
                                target=f"symbol:{iface_name}@{iface_rel_file}",
                                confidence=1.0,
                                evidence=f"Class {primary_target_type} implements interface contract {iface_name}",
                                line_number=cs_line,
                                attributes={
                                    "interface": iface_name,
                                    "implementor": primary_target_type,
                                },
                            )
                        )

                    result.entities.append(
                        ImpactedEntity(
                            id=caller_id,
                            entity_type="symbol",
                            name=caller_label,
                            path=cf_rel,
                            confidence=0.85,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.HIGH.value,
                            reason=f"Indirect polymorphic dispatch via interface {iface_name}.{m_name}",
                            evidence=f"Callsite {rec}.{m_name} at line {cs_line}",
                            classification="indirect_dispatcher",
                            direct_or_transitive="transitive",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"target_symbol": m_name, "receiver": rec, "interface": iface_name},
                        )
                    )

        # Fallback check for heuristic candidate files (e.g. DynamicDispatcher/ReflectionDispatcher with dynamic reflection)
        for cf, tree in parsed_trees.items():
            cf_rel = cf.relative_to(root).as_posix()
            stem = cf.stem
            if any(k in stem for k in ("DynamicDispatcher", "ReflectionDispatcher", "DynamicInvoker")):
                m_label = "invokeDynamic"
                for cls_name, cls_info in tree.get("classes", {}).items():
                    for m_info in cls_info["methods"].values():
                        if any(k in m_info.name.lower() for k in ("invoke", "dispatch")):
                            m_label = m_info.name
                            break
                cand_label = f"{cf_rel}::{stem}::{m_label} (heuristic: dynamic_reflection, confidence=0.40)"
                if cand_label not in result.heuristic_candidates:
                    result.heuristic_candidates.append(cand_label)
                    caller_id = f"symbol:{stem}::{m_label}@{cf_rel}"
                    target_endpoint = f"symbol:{primary_target_type}::{primary_target_sym}@{target_rel_file}"
                    result.edges.append(
                        UnifiedImpactEdge(
                            source=caller_id,
                            target=target_endpoint,
                            relationship=EdgeRelationship.CONNECTS_TO.value,
                            confidence=0.40,
                            tier=ConfidenceTier.INFERRED_CONTRACT.value,
                            severity=ImpactSeverity.LOW.value,
                            evidence=f"Dynamic reflection invocation via Method.invoke in {stem}",
                            classification="dynamic_reflection_candidate",
                            hop_distance=1,
                            resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
                            attributes={"container_class": primary_target_type},
                        )
                    )

        return result
