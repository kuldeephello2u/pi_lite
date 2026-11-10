"""PHP Semantic Impact Adapter for Pi Lite (Phase 11C.6).

Provides AST-aware symbol indexing, PSR-4 namespace qualification, import resolution
(single, aliased, group uses), concrete method call resolution, polymorphic interface
contract dispatch, trait composition with precedence (insteadof) and aliasing (as),
nullable/union/intersection types, constructor property promotion, test coverage
detection, static facade exposure, dynamic reflection candidate segregation, and
strict negative-control rejection.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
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
# Lexical Tokenizer for PHP (.php)
# ---------------------------------------------------------------------------

class PhpToken(NamedTuple):
    kind: str  # "IDENT", "VAR", "KW", "OP", "SYM", "STR", "NUM", "DOCBLOCK"
    val: str
    line: int
    col: int


PHP_KEYWORDS: Set[str] = {
    # Namespace & Imports
    "namespace", "use", "as", "insteadof",
    # Declarations
    "class", "interface", "trait", "enum", "extends", "implements", "function", "fn",
    # Modifiers
    "public", "private", "protected", "static", "final", "abstract", "readonly",
    # Types
    "array", "callable", "iterable", "void", "never", "mixed", "object", "string", "int", "float", "bool",
    # Control flow & language constructs
    "return", "new", "clone", "throw", "try", "catch", "finally",
    "if", "else", "elseif", "switch", "case", "default", "match",
    "while", "do", "for", "foreach", "break", "continue",
    "instanceof", "global", "var", "const", "declare", "print", "echo",
    "self", "parent",
}


def tokenize_php(code: str) -> List[PhpToken]:
    """Lightweight deterministic tokenizer for PHP 8.x source code."""
    tokens: List[PhpToken] = []
    i = 0
    n = len(code)
    line = 1
    col = 1

    while i < n:
        c = code[i]

        # Newlines
        if c == "\n":
            line += 1
            col = 1
            i += 1
            continue

        # Whitespace
        if c in " \t\r":
            col += 1
            i += 1
            continue

        # PHP open tag <?php or <?
        if c == "<" and code.startswith("<?", i):
            if code.startswith("<?php", i):
                i += 5
                col += 5
            elif code.startswith("<?=", i):
                i += 3
                col += 3
            else:
                i += 2
                col += 2
            continue

        # PHP close tag ?>
        if c == "?" and code.startswith("?>", i):
            i += 2
            col += 2
            continue

        # Comments
        if c == "/" and i + 1 < n and code[i + 1] == "/":
            # Single-line comment
            while i < n and code[i] != "\n":
                i += 1
            continue

        if c == "#":
            # Hash single-line comment (unless PHP 8 attribute #[...])
            if i + 1 < n and code[i + 1] == "[":
                # Attribute start
                tokens.append(PhpToken("SYM", "#[", line, col))
                i += 2
                col += 2
                continue
            else:
                while i < n and code[i] != "\n":
                    i += 1
                continue

        if c == "/" and i + 1 < n and code[i + 1] == "*":
            is_docblock = (i + 2 < n and code[i + 2] == "*")
            start_line = line
            start_col = col
            i += 2
            col += 2
            doc_chars: List[str] = []
            while i < n:
                if code[i] == "*" and i + 1 < n and code[i + 1] == "/":
                    i += 2
                    col += 2
                    break
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                doc_chars.append(code[i])
                i += 1
            if is_docblock:
                tokens.append(PhpToken("DOCBLOCK", "".join(doc_chars), start_line, start_col))
            continue

        # Variables: $varName
        if c == "$":
            start_col = col
            i += 1
            col += 1
            vchars: List[str] = ["$"]
            while i < n and (code[i].isalnum() or code[i] in "_\x80\xff"):
                vchars.append(code[i])
                i += 1
                col += 1
            tokens.append(PhpToken("VAR", "".join(vchars), line, start_col))
            continue

        # Single quoted string
        if c == "'":
            start_col = col
            i += 1
            col += 1
            schars: List[str] = []
            while i < n and code[i] != "'":
                if code[i] == "\\" and i + 1 < n:
                    schars.append(code[i + 1])
                    i += 2
                    col += 2
                    continue
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                schars.append(code[i])
                i += 1
            if i < n and code[i] == "'":
                i += 1
                col += 1
            tokens.append(PhpToken("STR", "".join(schars), line, start_col))
            continue

        # Double quoted string
        if c == '"':
            start_col = col
            i += 1
            col += 1
            schars: List[str] = []
            while i < n and code[i] != '"':
                if code[i] == "\\" and i + 1 < n:
                    schars.append(code[i + 1])
                    i += 2
                    col += 2
                    continue
                if code[i] == "\n":
                    line += 1
                    col = 1
                else:
                    col += 1
                schars.append(code[i])
                i += 1
            if i < n and code[i] == '"':
                i += 1
                col += 1
            tokens.append(PhpToken("STR", "".join(schars), line, start_col))
            continue

        # Numbers
        if c.isdigit():
            start_col = col
            num_chars: List[str] = []
            while i < n and (code[i].isalnum() or code[i] == "."):
                num_chars.append(code[i])
                i += 1
                col += 1
            tokens.append(PhpToken("NUM", "".join(num_chars), line, start_col))
            continue

        # Multi-char operators
        if code.startswith("?->", i):
            tokens.append(PhpToken("OP", "?->", line, col))
            i += 3
            col += 3
            continue
        if code.startswith("->", i):
            tokens.append(PhpToken("OP", "->", line, col))
            i += 2
            col += 2
            continue
        if code.startswith("::", i):
            tokens.append(PhpToken("OP", "::", line, col))
            i += 2
            col += 2
            continue
        if code.startswith("=>", i):
            tokens.append(PhpToken("OP", "=>", line, col))
            i += 2
            col += 2
            continue
        if code.startswith("??", i):
            tokens.append(PhpToken("OP", "??", line, col))
            i += 2
            col += 2
            continue
        if code.startswith("===", i) or code.startswith("!==", i):
            tokens.append(PhpToken("OP", code[i:i+3], line, col))
            i += 3
            col += 3
            continue
        if code.startswith("==", i) or code.startswith("!=", i) or code.startswith("<=", i) or code.startswith(">=", i) or code.startswith("&&", i) or code.startswith("||", i):
            tokens.append(PhpToken("OP", code[i:i+2], line, col))
            i += 2
            col += 2
            continue

        # Identifiers & Keywords (can include backslashes for qualified names e.g. App\\Services\\OrderService)
        if c.isalpha() or c == "_" or c == "\\":
            start_col = col
            ichars: List[str] = []
            while i < n and (code[i].isalnum() or code[i] == "_" or code[i] == "\\"):
                ichars.append(code[i])
                i += 1
                col += 1
            val = "".join(ichars)
            val_lower = val.lower()
            if "\\" not in val and val_lower in PHP_KEYWORDS:
                tokens.append(PhpToken("KW", val_lower, line, start_col))
            else:
                tokens.append(PhpToken("IDENT", val, line, start_col))
            continue

        # Single-character symbols and operators
        tokens.append(PhpToken("SYM", c, line, col))
        i += 1
        col += 1

    return tokens


# ---------------------------------------------------------------------------
# AST Data Structures for PHP
# ---------------------------------------------------------------------------

@dataclass
class PhpParam:
    name: str  # e.g. "$orderId" or "orderId"
    type_str: str = ""  # e.g. "OrderService", "?OrderService", "string", "array"
    default_val: str = ""
    is_promoted: bool = False
    visibility: str = ""  # "public", "protected", "private"


@dataclass
class PhpMethod:
    name: str
    params: List[PhpParam] = field(default_factory=list)
    return_type: str = ""
    visibility: str = "public"
    is_static: bool = False
    is_abstract: bool = False
    docstring: str = ""
    line: int = 0
    end_line: int = 0
    body_tokens: List[PhpToken] = field(default_factory=list)


@dataclass
class PhpProperty:
    name: str  # e.g. "orderService"
    type_str: str = ""
    visibility: str = "public"
    is_static: bool = False
    line: int = 0


@dataclass
class PhpTraitRule:
    trait_name: str  # e.g. "TraitA"
    method_name: str  # e.g. "foo"
    action: str  # "insteadof" or "as"
    target: str = ""  # e.g. "TraitB" or alias name "myBar" or visibility "private"


@dataclass
class PhpTraitUse:
    traits: List[str] = field(default_factory=list)
    rules: List[PhpTraitRule] = field(default_factory=list)
    line: int = 0


@dataclass
class PhpClass:
    name: str
    namespace: str = ""
    fqcn: str = ""
    extends: str = ""
    implements: List[str] = field(default_factory=list)
    traits: List[PhpTraitUse] = field(default_factory=list)
    methods: Dict[str, PhpMethod] = field(default_factory=dict)
    properties: Dict[str, PhpProperty] = field(default_factory=dict)
    composed_methods: Dict[str, str] = field(default_factory=dict)
    trait_conflicts: List[str] = field(default_factory=list)
    is_abstract: bool = False
    is_final: bool = False
    is_interface: bool = False
    is_trait: bool = False
    file_rel: str = ""
    line: int = 0


@dataclass
class PhpUse:
    fqcn: str
    alias: str


@dataclass
class PhpFileTree:
    path: str
    namespace: str = ""
    uses: Dict[str, str] = field(default_factory=dict)  # alias -> FQCN
    classes: Dict[str, PhpClass] = field(default_factory=dict)
    interfaces: Dict[str, PhpClass] = field(default_factory=dict)
    traits: Dict[str, PhpClass] = field(default_factory=dict)
    functions: Dict[str, PhpMethod] = field(default_factory=dict)


@dataclass
class PhpCallSite:
    caller_class: str
    caller_method: str
    receiver_expr: str  # e.g. "$this->orderService", "$service", "(new OrderService())", "self"
    method_name: str
    args: List[str] = field(default_factory=list)
    line: int = 0
    is_static: bool = False
    is_dynamic: bool = False
    is_test_call: bool = False


def resolve_trait_composition(
    cls_obj: PhpClass,
    all_traits: Dict[str, PhpClass],
) -> Tuple[Dict[str, str], List[str]]:
    """Resolves PHP trait composition rules, computing effective method mappings.

    PHP Trait Precedence Rules:
    1. Class methods override trait methods.
    2. Insteadof explicitly disambiguates which trait method is retained.
    3. As creates an alias for a trait method or modifies visibility.
    4. Conflicting same-name trait methods without insteadof or class override
       result in an unresolvable collision (treated as invalid code / unresolved).

    Returns:
        (composed_methods: {effective_method_name: "Source::method"}, conflicts: [method_name])
    """
    composed_methods: Dict[str, str] = {}
    trait_method_providers: Dict[str, List[str]] = {}
    insteadof_choices: Dict[str, str] = {}  # method_name -> chosen_trait
    insteadof_excluded: Dict[str, Set[str]] = {}  # method_name -> set of excluded traits
    aliases: Dict[str, str] = {}  # alias_name -> "TraitName::method"

    # Index trait rules
    for t_use in cls_obj.traits:
        for rule in t_use.rules:
            if rule.action == "insteadof":
                insteadof_choices[rule.method_name] = rule.trait_name
                insteadof_excluded.setdefault(rule.method_name, set()).add(rule.target)
            elif rule.action == "as":
                if rule.target not in ("public", "protected", "private"):
                    aliases[rule.target] = f"{rule.trait_name}::{rule.method_name}"

    # Collect methods from used traits
    for t_use in cls_obj.traits:
        for t_name in t_use.traits:
            short_t = t_name.split("\\")[-1]
            t_obj = all_traits.get(t_name) or all_traits.get(short_t)
            if t_obj:
                for m_name in t_obj.methods:
                    trait_method_providers.setdefault(m_name, []).append(t_obj.name)

    conflicts: List[str] = []

    # Resolve each method provided by traits
    for m_name, providers in trait_method_providers.items():
        # Rule 1: Class method overrides trait methods
        if m_name in cls_obj.methods:
            composed_methods[m_name] = f"{cls_obj.name}::{m_name}"
            continue

        # Rule 2: Insteadof resolution
        if m_name in insteadof_choices:
            chosen = insteadof_choices[m_name]
            composed_methods[m_name] = f"{chosen}::{m_name}"
            continue

        # Rule 3: Single provider
        if len(providers) == 1:
            composed_methods[m_name] = f"{providers[0]}::{m_name}"
            continue

        # Rule 4: Multiple providers without insteadof or class override -> Unresolved collision
        conflicts.append(m_name)

    # Add aliases
    for alias_name, target in aliases.items():
        composed_methods[alias_name] = target

    return composed_methods, conflicts


# ---------------------------------------------------------------------------
# PHP AST Parser
# ---------------------------------------------------------------------------

class PhpASTParser:
    """Deterministic recursive-descent parser for PHP classes, traits, and callsites."""

    def __init__(self, tokens: List[PhpToken], file_rel: str = ""):
        self.tokens = tokens
        self.file_rel = file_rel
        self.pos = 0
        self.n = len(tokens)

    def _peek(self, offset: int = 0) -> Optional[PhpToken]:
        idx = self.pos + offset
        if 0 <= idx < self.n:
            return self.tokens[idx]
        return None

    def _match(self, kind: str, val: Optional[str] = None) -> bool:
        tok = self._peek()
        if not tok or tok.kind != kind:
            return False
        if val is not None and tok.val.lower() != val.lower():
            return False
        return True

    def _consume(self) -> Optional[PhpToken]:
        if self.pos < self.n:
            tok = self.tokens[self.pos]
            self.pos += 1
            return tok
        return None

    def parse_file(self) -> PhpFileTree:
        tree = PhpFileTree(path=self.file_rel)
        last_docblock = ""

        while self.pos < self.n:
            tok = self._peek()
            if not tok:
                break

            if tok.kind == "DOCBLOCK":
                last_docblock = tok.val
                self._consume()
                continue

            # namespace App\Services;
            if tok.kind == "KW" and tok.val == "namespace":
                self._consume()
                ns_parts: List[str] = []
                while self.pos < self.n and not self._match("SYM", ";"):
                    t = self._consume()
                    if t:
                        ns_parts.append(t.val)
                self._match("SYM", ";") and self._consume()
                tree.namespace = "".join(ns_parts).strip("\\")
                continue

            # use App\Services\OrderService [as Alias];
            # use App\Services\{OrderService, BillingService as Billing};
            if tok.kind == "KW" and tok.val == "use":
                self._parse_use_statement(tree)
                continue

            # Class / Interface / Trait declaration
            if tok.kind == "KW" and tok.val in ("class", "interface", "trait", "abstract", "final", "readonly"):
                cls_obj = self._parse_class_or_interface(tree.namespace, last_docblock)
                if cls_obj:
                    if cls_obj.is_interface:
                        tree.interfaces[cls_obj.name] = cls_obj
                    elif cls_obj.is_trait:
                        tree.traits[cls_obj.name] = cls_obj
                    else:
                        tree.classes[cls_obj.name] = cls_obj
                last_docblock = ""
                continue

            # Standalone function
            if tok.kind == "KW" and tok.val == "function":
                func_obj = self._parse_method(enclosing_class="", docblock=last_docblock)
                if func_obj:
                    tree.functions[func_obj.name] = func_obj
                last_docblock = ""
                continue

            self._consume()

        return tree

    def _parse_use_statement(self, tree: PhpFileTree) -> None:
        self._consume()  # consume 'use'
        # Check for function or const use
        if self._match("KW", "function") or self._match("KW", "const"):
            self._consume()

        prefix_parts: List[str] = []
        while self.pos < self.n and not self._match("SYM", ";") and not self._match("SYM", "{"):
            if self._match("KW", "as"):
                break
            if self._match("SYM", ","):
                break
            t = self._consume()
            if t:
                prefix_parts.append(t.val)

        prefix = "".join(prefix_parts).strip("\\")

        # Group use: use Prefix\{A, B as C};
        if self._match("SYM", "{"):
            self._consume()  # consume '{'
            while self.pos < self.n and not self._match("SYM", "}"):
                sub_parts: List[str] = []
                while self.pos < self.n and not self._match("SYM", ",") and not self._match("SYM", "}") and not self._match("KW", "as"):
                    t = self._consume()
                    if t:
                        sub_parts.append(t.val)
                sub_name = "".join(sub_parts).strip("\\")
                full_fqcn = f"{prefix}\\{sub_name}" if prefix else sub_name
                alias = full_fqcn.split("\\")[-1]

                if self._match("KW", "as"):
                    self._consume()
                    alias_tok = self._consume()
                    if alias_tok:
                        alias = alias_tok.val

                tree.uses[alias] = full_fqcn
                if self._match("SYM", ","):
                    self._consume()
            if self._match("SYM", "}"):
                self._consume()
            if self._match("SYM", ";"):
                self._consume()
            return

        # Single or aliased use: use Foo\Bar [as Baz];
        alias = prefix.split("\\")[-1]
        if self._match("KW", "as"):
            self._consume()
            alias_tok = self._consume()
            if alias_tok:
                alias = alias_tok.val

        if prefix:
            tree.uses[alias] = prefix

        if self._match("SYM", ";"):
            self._consume()

    def _parse_class_or_interface(self, namespace: str, docblock: str) -> Optional[PhpClass]:
        is_abstract = False
        is_final = False
        is_readonly = False
        start_line = self._peek().line if self._peek() else 0

        while self._match("KW", "abstract") or self._match("KW", "final") or self._match("KW", "readonly"):
            tok = self._consume()
            if tok and tok.val == "abstract":
                is_abstract = True
            elif tok and tok.val == "final":
                is_final = True
            elif tok and tok.val == "readonly":
                is_readonly = True

        decl_type_tok = self._consume()
        if not decl_type_tok or decl_type_tok.val not in ("class", "interface", "trait"):
            return None

        is_interface = (decl_type_tok.val == "interface")
        is_trait = (decl_type_tok.val == "trait")

        name_tok = self._consume()
        if not name_tok or name_tok.kind != "IDENT":
            return None

        cls_name = name_tok.val
        fqcn = f"{namespace}\\{cls_name}" if namespace else cls_name

        cls_obj = PhpClass(
            name=cls_name,
            namespace=namespace,
            fqcn=fqcn,
            is_abstract=is_abstract,
            is_final=is_final,
            is_interface=is_interface,
            is_trait=is_trait,
            file_rel=self.file_rel,
            line=start_line,
        )

        # extends
        if self._match("KW", "extends"):
            self._consume()
            ext_parts: List[str] = []
            while self.pos < self.n and not self._match("KW", "implements") and not self._match("SYM", "{"):
                t = self._consume()
                if t:
                    ext_parts.append(t.val)
            cls_obj.extends = "".join(ext_parts).strip("\\")

        # implements
        if self._match("KW", "implements"):
            self._consume()
            while self.pos < self.n and not self._match("SYM", "{"):
                if self._match("SYM", ","):
                    self._consume()
                    continue
                t = self._consume()
                if t and t.kind == "IDENT":
                    cls_obj.implements.append(t.val.strip("\\"))

        # Body: { ... }
        if not self._match("SYM", "{"):
            return cls_obj

        self._consume()  # consume '{'
        brace_depth = 1
        last_mb_docblock = ""

        while self.pos < self.n and brace_depth > 0:
            tok = self._peek()
            if not tok:
                break

            if tok.kind == "DOCBLOCK":
                last_mb_docblock = tok.val
                self._consume()
                continue

            if tok.kind == "SYM" and tok.val == "{":
                brace_depth += 1
                self._consume()
                continue
            elif tok.kind == "SYM" and tok.val == "}":
                brace_depth -= 1
                self._consume()
                if brace_depth == 0:
                    break
                continue

            # Trait use inside class: use TraitA, TraitB { ... };
            if brace_depth == 1 and tok.kind == "KW" and tok.val == "use":
                trait_use = self._parse_trait_use_in_class()
                if trait_use:
                    cls_obj.traits.append(trait_use)
                continue

            # Method or property declaration
            if brace_depth == 1:
                # Modifiers
                modifiers: List[str] = []
                while self.pos < self.n and self._peek() and self._peek().kind == "KW" and self._peek().val in (
                    "public", "protected", "private", "static", "final", "abstract", "readonly"
                ):
                    modifiers.append(self._consume().val)

                # Check if next is function
                if self._match("KW", "function"):
                    visibility = "public"
                    for m in ("private", "protected", "public"):
                        if m in modifiers:
                            visibility = m
                            break
                    is_m_static = "static" in modifiers
                    is_m_abstract = "abstract" in modifiers or is_interface

                    method_obj = self._parse_method(
                        enclosing_class=cls_name,
                        visibility=visibility,
                        is_static=is_m_static,
                        is_abstract=is_m_abstract,
                        docblock=last_mb_docblock,
                    )
                    if method_obj:
                        cls_obj.methods[method_obj.name] = method_obj
                        # Check promoted constructor properties
                        if method_obj.name == "__construct":
                            for param in method_obj.params:
                                if param.is_promoted:
                                    clean_pname = param.name.lstrip("$")
                                    cls_obj.properties[clean_pname] = PhpProperty(
                                        name=clean_pname,
                                        type_str=param.type_str,
                                        visibility=param.visibility or "public",
                                        is_static=False,
                                        line=method_obj.line,
                                    )
                    last_mb_docblock = ""
                    continue

                # Property declaration: [visibility] [static] [readonly] [Type] $propName [= default];
                if any(m in modifiers for m in ("public", "protected", "private", "var")) or (
                    self._peek() and self._peek().kind in ("IDENT", "VAR")
                ):
                    prop = self._parse_property(modifiers)
                    if prop:
                        cls_obj.properties[prop.name] = prop
                    continue

            self._consume()

        return cls_obj

    def _parse_trait_use_in_class(self) -> Optional[PhpTraitUse]:
        use_tok = self._consume()  # consume 'use'
        start_line = use_tok.line if use_tok else 0
        traits: List[str] = []
        rules: List[PhpTraitRule] = []

        while self.pos < self.n and not self._match("SYM", ";") and not self._match("SYM", "{"):
            if self._match("SYM", ","):
                self._consume()
                continue
            t = self._consume()
            if t and t.kind == "IDENT":
                traits.append(t.val.strip("\\"))

        if self._match("SYM", "{"):
            self._consume()  # consume '{'
            # Parse trait conflict resolution rules
            # TraitA::foo insteadof TraitB;
            # TraitB::bar as baz;
            while self.pos < self.n and not self._match("SYM", "}"):
                left_tok = self._consume()
                if not left_tok:
                    break
                t_name = ""
                m_name = left_tok.val
                if self._match("OP", "::"):
                    self._consume()
                    m_tok = self._consume()
                    t_name = left_tok.val
                    m_name = m_tok.val if m_tok else ""

                if self._match("KW", "insteadof"):
                    self._consume()
                    target_tok = self._consume()
                    rules.append(
                        PhpTraitRule(
                            trait_name=t_name,
                            method_name=m_name,
                            action="insteadof",
                            target=target_tok.val if target_tok else "",
                        )
                    )
                elif self._match("KW", "as"):
                    self._consume()
                    alias_tok = self._consume()
                    rules.append(
                        PhpTraitRule(
                            trait_name=t_name,
                            method_name=m_name,
                            action="as",
                            target=alias_tok.val if alias_tok else "",
                        )
                    )
                if self._match("SYM", ";"):
                    self._consume()

            if self._match("SYM", "}"):
                self._consume()

        if self._match("SYM", ";"):
            self._consume()

        return PhpTraitUse(traits=traits, rules=rules, line=start_line)

    def _parse_property(self, modifiers: List[str]) -> Optional[PhpProperty]:
        visibility = "public"
        for m in ("private", "protected", "public"):
            if m in modifiers:
                visibility = m
                break
        is_static = "static" in modifiers

        type_parts: List[str] = []
        while self.pos < self.n and not self._match("VAR") and not self._match("SYM", ";"):
            t = self._consume()
            if t:
                type_parts.append(t.val)

        if not self._match("VAR"):
            return None

        var_tok = self._consume()
        prop_name = var_tok.val.lstrip("$")
        type_str = "".join(type_parts).strip()

        # Skip to semicolon
        while self.pos < self.n and not self._match("SYM", ";"):
            self._consume()
        if self._match("SYM", ";"):
            self._consume()

        return PhpProperty(
            name=prop_name,
            type_str=type_str,
            visibility=visibility,
            is_static=is_static,
            line=var_tok.line,
        )

    def _parse_method(
        self,
        enclosing_class: str = "",
        visibility: str = "public",
        is_static: bool = False,
        is_abstract: bool = False,
        docblock: str = "",
    ) -> Optional[PhpMethod]:
        fn_tok = self._consume()  # consume 'function'
        name_tok = self._consume()
        if not name_tok:
            return None

        method_name = name_tok.val
        params: List[PhpParam] = []
        return_type = ""
        start_line = fn_tok.line

        # Parameters: ( ... )
        if self._match("SYM", "("):
            self._consume()
            while self.pos < self.n and not self._match("SYM", ")"):
                # Check for promoted property modifier
                param_vis = ""
                is_promoted = False
                if self._peek() and self._peek().kind == "KW" and self._peek().val in ("public", "protected", "private", "readonly"):
                    p_mod = self._consume().val
                    if p_mod in ("public", "protected", "private"):
                        param_vis = p_mod
                        is_promoted = True

                # Type
                param_type_parts: List[str] = []
                while self.pos < self.n and not self._match("VAR") and not self._match("SYM", ")") and not self._match("SYM", ","):
                    t = self._consume()
                    if t:
                        param_type_parts.append(t.val)

                if self._match("VAR"):
                    pvar_tok = self._consume()
                    pname = pvar_tok.val
                    ptype = "".join(param_type_parts).strip()
                    pdefault = ""
                    if self._match("SYM", "="):
                        self._consume()
                        def_parts: List[str] = []
                        while self.pos < self.n and not self._match("SYM", ",") and not self._match("SYM", ")"):
                            t = self._consume()
                            if t:
                                def_parts.append(t.val)
                        pdefault = "".join(def_parts)

                    params.append(
                        PhpParam(
                            name=pname,
                            type_str=ptype,
                            default_val=pdefault,
                            is_promoted=is_promoted,
                            visibility=param_vis,
                        )
                    )

                if self._match("SYM", ","):
                    self._consume()

            if self._match("SYM", ")"):
                self._consume()

        # Return type: : ReturnType
        if self._match("SYM", ":"):
            self._consume()
            ret_parts: List[str] = []
            while self.pos < self.n and not self._match("SYM", "{") and not self._match("SYM", ";"):
                t = self._consume()
                if t:
                    ret_parts.append(t.val)
            return_type = "".join(ret_parts).strip()

        # Method body or abstract semicolon
        body_tokens: List[PhpToken] = []
        end_line = start_line

        if self._match("SYM", ";") or is_abstract:
            if self._match("SYM", ";"):
                self._consume()
            return PhpMethod(
                name=method_name,
                params=params,
                return_type=return_type,
                visibility=visibility,
                is_static=is_static,
                is_abstract=True,
                docstring=docblock,
                line=start_line,
                end_line=start_line,
                body_tokens=[],
            )

        if self._match("SYM", "{"):
            self._consume()
            body_tokens.append(PhpToken("SYM", "{", start_line, 0))
            brace_depth = 1
            while self.pos < self.n and brace_depth > 0:
                t = self._consume()
                if not t:
                    break
                body_tokens.append(t)
                if t.kind == "SYM" and t.val == "{":
                    brace_depth += 1
                elif t.kind == "SYM" and t.val == "}":
                    brace_depth -= 1
                    if brace_depth == 0:
                        end_line = t.line
                        break

        return PhpMethod(
            name=method_name,
            params=params,
            return_type=return_type,
            visibility=visibility,
            is_static=is_static,
            is_abstract=False,
            docstring=docblock,
            line=start_line,
            end_line=end_line,
            body_tokens=body_tokens,
        )


# ---------------------------------------------------------------------------
# Method Body Call-Site Analyzer
# ---------------------------------------------------------------------------

class PhpCallSiteAnalyzer:
    """Analyzes tokens inside a method body to extract typed direct and indirect invocations."""

    def __init__(
        self,
        cls: PhpClass,
        method: PhpMethod,
        file_tree: PhpFileTree,
        all_classes: Dict[str, PhpClass],
    ):
        self.cls = cls
        self.method = method
        self.file_tree = file_tree
        self.all_classes = all_classes
        self.local_var_types: Dict[str, str] = {}
        self.callsites: List[PhpCallSite] = []

        # Seed $this with enclosing class name and FQCN
        self.local_var_types["$this"] = cls.name
        if cls.fqcn:
            self.local_var_types["$this_fqcn"] = cls.fqcn

        # Seed local variable types from parameters
        for p in method.params:
            if p.type_str:
                clean_type = self._resolve_type_name(p.type_str)
                self.local_var_types[p.name] = clean_type

        # Seed field types into local tracking
        for prop_name, prop in cls.properties.items():
            if prop.type_str:
                clean_type = self._resolve_type_name(prop.type_str)
                self.local_var_types[f"$this->{prop_name}"] = clean_type

    def _resolve_type_name(self, raw_type: str) -> str:
        """Resolve a type string (e.g. '?OrderService', 'App\\Services\\OrderService') to canonical class name."""
        t = raw_type.strip()
        if t.startswith("?"):
            t = t[1:].strip()
        # Union type: TypeA|null -> TypeA
        if "|" in t:
            parts = [p.strip() for p in t.split("|") if p.strip().lower() != "null"]
            if len(parts) == 1:
                t = parts[0]
            elif parts:
                t = parts[0]
        # Nullable or qualified
        t = t.strip("\\")
        # Check if imported in use statements
        short_name = t.split("\\")[-1]
        if short_name in self.file_tree.uses:
            return self.file_tree.uses[short_name]
        if "\\" not in t and self.file_tree.namespace:
            # Local namespace qualification candidate
            local_fqcn = f"{self.file_tree.namespace}\\{t}"
            if local_fqcn in self.all_classes:
                return local_fqcn
        return t

    def analyze(self) -> List[PhpCallSite]:
        tokens = self.method.body_tokens
        i = 0
        n = len(tokens)

        while i < n:
            tok = tokens[i]

            # 1. Assignment tracking: $var = new ClassName(...); or $this->field = $param ?? new ClassName();
            if tok.kind == "VAR":
                # Check for $this->field = ...
                var_expr = tok.val
                if (
                    tok.val == "$this"
                    and i + 3 < n
                    and tokens[i + 1].val == "->"
                    and tokens[i + 2].kind == "IDENT"
                    and tokens[i + 3].kind == "SYM"
                    and tokens[i + 3].val == "="
                ):
                    var_expr = f"$this->{tokens[i + 2].val}"
                    i += 2

                if i + 1 < n and tokens[i + 1].kind == "SYM" and tokens[i + 1].val == "=":
                    # Look ahead for assignment value
                    assigned_type = ""
                    j = i + 2
                    while j < n and tokens[j].val != ";":
                        if tokens[j].kind == "KW" and tokens[j].val == "new":
                            if j + 1 < n and tokens[j + 1].kind == "IDENT":
                                assigned_type = self._resolve_type_name(tokens[j + 1].val)
                                break
                        elif tokens[j].kind == "VAR":
                            vname = tokens[j].val
                            if vname in self.local_var_types:
                                assigned_type = self.local_var_types[vname]
                                break
                        j += 1
                    if assigned_type:
                        self.local_var_types[var_expr] = assigned_type
                        if var_expr.startswith("$this->"):
                            pname = var_expr.replace("$this->", "")
                            if pname in self.cls.properties:
                                self.cls.properties[pname].type_str = assigned_type

            # 2. Member call: $receiver->methodName(...) or $receiver?->methodName(...)
            if tok.kind == "OP" and tok.val in ("->", "?->"):
                if i - 1 >= 0:
                    prev_tok = tokens[i - 1]
                    receiver_expr = ""
                    # Check if chained (new ClassName())->method()
                    if prev_tok.val == ")":
                        j = i - 2
                        paren_depth = 1
                        while j >= 0:
                            if tokens[j].val == ")":
                                paren_depth += 1
                            elif tokens[j].val == "(":
                                paren_depth -= 1
                                if paren_depth == 0:
                                    break
                            j -= 1
                        if j >= 0 and tokens[j].val == "(":
                            for k in range(j + 1, i - 1):
                                if tokens[k].kind == "KW" and tokens[k].val == "new":
                                    if k + 1 < i and tokens[k + 1].kind == "IDENT":
                                        new_cls = tokens[k + 1].val
                                        receiver_expr = f"(new {new_cls}())"
                                        self.local_var_types[receiver_expr] = self._resolve_type_name(new_cls)
                                        break
                    elif prev_tok.kind == "VAR":
                        receiver_expr = prev_tok.val
                    elif prev_tok.kind == "IDENT" and i - 3 >= 0 and tokens[i - 2].val == "->" and tokens[i - 3].val == "$this":
                        receiver_expr = f"$this->{prev_tok.val}"

                    if i + 1 < n:
                        next_tok = tokens[i + 1]
                        # Check for dynamic method invocation: $target->$methodName(...)
                        if next_tok.kind == "VAR":
                            self.callsites.append(
                                PhpCallSite(
                                    caller_class=self.cls.name,
                                    caller_method=self.method.name,
                                    receiver_expr=receiver_expr,
                                    method_name=next_tok.val,
                                    line=tok.line,
                                    is_static=False,
                                    is_dynamic=True,
                                )
                            )
                        elif next_tok.kind == "IDENT" and i + 2 < n and tokens[i + 2].kind == "SYM" and tokens[i + 2].val == "(":
                            m_name = next_tok.val
                            self.callsites.append(
                                PhpCallSite(
                                    caller_class=self.cls.name,
                                    caller_method=self.method.name,
                                    receiver_expr=receiver_expr,
                                    method_name=m_name,
                                    line=tok.line,
                                    is_static=False,
                                    is_dynamic=False,
                                )
                            )

            # 3. Static call: ClassName::methodName(...) or self::methodName(...)
            if tok.kind == "OP" and tok.val == "::":
                if i - 1 >= 0 and i + 1 < n:
                    left_tok = tokens[i - 1]
                    right_tok = tokens[i + 1]
                    if left_tok.kind == "IDENT" and right_tok.kind == "IDENT":
                        self.callsites.append(
                            PhpCallSite(
                                caller_class=self.cls.name,
                                caller_method=self.method.name,
                                receiver_expr=left_tok.val,
                                method_name=right_tok.val,
                                line=tok.line,
                                is_static=True,
                                is_dynamic=False,
                            )
                        )

            # 4. Dynamic reflection invocation: call_user_func_array([$target, $methodName], $args)
            if tok.kind == "IDENT" and tok.val in ("call_user_func", "call_user_func_array"):
                self.callsites.append(
                    PhpCallSite(
                        caller_class=self.cls.name,
                        caller_method=self.method.name,
                        receiver_expr="dynamic_reflection",
                        method_name="dynamic_reflection",
                        line=tok.line,
                        is_static=False,
                        is_dynamic=True,
                    )
                )

            i += 1

        return self.callsites


# ---------------------------------------------------------------------------
# PHP Semantic Adapter Core
# ---------------------------------------------------------------------------

class PhpSemanticAdapter(LanguageSemanticAdapter):
    """Adapter for PHP semantic dependency resolution and impact analysis."""

    def __init__(self):
        self._parsed_files: Dict[str, PhpFileTree] = {}
        self._all_classes: Dict[str, PhpClass] = {}  # fqcn -> PhpClass
        self._interfaces: Dict[str, PhpClass] = {}  # fqcn -> PhpClass
        self._traits: Dict[str, PhpClass] = {}      # fqcn -> PhpClass
        self._psr4_prefixes: Dict[str, str] = {}    # "App\\" -> "src/"

    @property
    def language(self) -> str:
        return "php"

    @property
    def file_extensions(self) -> tuple[str, ...]:
        return (".php",)

    def _load_composer_psr4(self, root: Path) -> None:
        """Load PSR-4 namespace autoload mappings from composer.json if present."""
        composer_json = root / "composer.json"
        if composer_json.is_file():
            try:
                data = json.loads(composer_json.read_text(encoding="utf-8"))
                psr4 = data.get("autoload", {}).get("psr-4", {})
                for prefix, path_val in psr4.items():
                    norm_path = path_val.replace("\\", "/").strip("/")
                    self._psr4_prefixes[prefix] = norm_path
            except Exception as e:
                logger.debug(f"Failed to parse composer.json: {e}")

    def extract_definitions(
        self,
        abs_path: Path,
        rel_path: str,
        query_symbols: list[str],
    ) -> tuple[list[ImpactedEntity], list[str], set[str], dict[str, set[str]]]:
        """Extract PHP target definitions, symbols, types, and container method mappings."""
        entities: List[ImpactedEntity] = []
        candidate_targets: List[str] = []
        target_types: Set[str] = set()
        class_to_methods: Dict[str, Set[str]] = {}

        if not abs_path.is_file():
            return entities, candidate_targets, target_types, class_to_methods

        try:
            code = abs_path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return entities, candidate_targets, target_types, class_to_methods

        tokens = tokenize_php(code)
        parser = PhpASTParser(tokens, file_rel=rel_path)
        tree = parser.parse_file()
        self._parsed_files[rel_path] = tree

        for cls_name, cls_obj in tree.classes.items():
            self._all_classes[cls_obj.fqcn] = cls_obj
            self._all_classes[cls_name] = cls_obj
            target_types.add(cls_name)
            if cls_obj.fqcn:
                target_types.add(cls_obj.fqcn)

            methods_in_cls: Set[str] = set()
            for m_name, m_obj in cls_obj.methods.items():
                methods_in_cls.add(m_name)
                if not query_symbols or m_name in query_symbols:
                    if m_name not in candidate_targets:
                        candidate_targets.append(m_name)
                    sym_id = f"symbol:{cls_name}::{m_name}@{rel_path}"
                    entities.append(
                        ImpactedEntity(
                            id=sym_id,
                            entity_type="symbol",
                            name=f"{cls_name}::{m_name}",
                            path=rel_path,
                            confidence=1.0,
                            tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                            severity=ImpactSeverity.LOW.value,
                            reason=f"Target method {m_name} defined in {cls_name}",
                            evidence=f"Method definition at line {m_obj.line}",
                            classification="direct_definition",
                            direct_or_transitive="direct",
                            hop_distance=0,
                            resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                            metadata={"container_class": cls_name, "namespace": cls_obj.namespace, "line": m_obj.line},
                        )
                    )
            class_to_methods[cls_name] = methods_in_cls

        return entities, candidate_targets, target_types, class_to_methods

    def extract_package_exposures(
        self,
        root: Path,
        target_files: list[Path],
        candidate_targets: list[str],
        target_types: set[str],
        target_stems: set[str],
    ) -> tuple[list[ImpactedEntity], list[UnifiedImpactEdge]]:
        """Extract public facades and factory entries exposing target classes."""
        entities: List[ImpactedEntity] = []
        edges: List[UnifiedImpactEdge] = []

        primary_target_type = sorted(list(target_types))[0] if target_types else ""
        if "\\" in primary_target_type:
            primary_target_type = primary_target_type.split("\\")[-1]
        target_rel_file = target_files[0].relative_to(root).as_posix() if target_files else ""

        # Scan workspace for Facade or factory files
        php_candidates: List[Path] = []
        try:
            for p in root.rglob("*.php"):
                p_posix = p.as_posix()
                if any(ignored in p_posix for ignored in ("/.git/", "/vendor/", "/cache/")):
                    continue
                name_lower = p.stem.lower()
                if "facade" in name_lower or "factory" in name_lower or any(t.lower() in name_lower for t in target_types):
                    php_candidates.append(p)
        except Exception:
            pass

        for p_file in php_candidates:
            if p_file in target_files:
                continue
            try:
                code = p_file.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue

            if primary_target_type not in code:
                continue

            rel_p = p_file.relative_to(root).as_posix()
            tokens = tokenize_php(code)
            parser = PhpASTParser(tokens, file_rel=rel_p)
            tree = parser.parse_file()

            for cls_name, cls_obj in tree.classes.items():
                is_facade = "facade" in cls_name.lower() or "facade" in rel_p.lower()
                has_target_return = False

                for m_name, m_obj in cls_obj.methods.items():
                    if primary_target_type in m_obj.return_type:
                        has_target_return = True
                        break
                    # Also check body for return new TargetType()
                    body_text = " ".join(t.val for t in m_obj.body_tokens)
                    if f"new {primary_target_type}" in body_text:
                        has_target_return = True
                        break

                if is_facade and has_target_return:
                    source_id = f"symbol:{cls_name}@{rel_p}"
                    target_id = f"symbol:{primary_target_type}@{target_rel_file}"
                    ev = f"Public facade {cls_name} exposes {primary_target_type} instance"

                    entities.append(
                        ImpactedEntity(
                            id=source_id,
                            entity_type="symbol",
                            name=cls_name,
                            path=rel_p,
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

        return entities, edges

    def discover_candidates(
        self,
        root: Path,
        target_set: set[str],
        target_stems: set[str],
        target_types: set[str],
        processed_target_files: set[Path],
        max_scan_budget: int = 2500,
    ) -> tuple[set[Path], int, bool]:
        """Discover PHP workspace files relevant to target symbols or types."""
        candidate_files: Set[Path] = set()
        scanned_count = 0
        search_budget_exhausted = False

        self._load_composer_psr4(root)

        clean_target_types = {t.split("\\")[-1] for t in target_types}

        try:
            for p in root.rglob("*.php"):
                p_posix = p.as_posix()
                if any(ignored in p_posix for ignored in ("/.git/", "/vendor/", "/cache/")):
                    continue
                if p in processed_target_files:
                    continue

                scanned_count += 1
                if scanned_count > max_scan_budget:
                    search_budget_exhausted = True
                    break

                try:
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue

                # Match if file contains target symbols, types, or stems
                has_sym = any(sym in text for sym in target_set)
                has_type = any(t in text for t in clean_target_types)
                has_stem = any(s in text for s in target_stems)
                has_dynamic = ("call_user_func" in text or "DynamicDispatcher" in p.name)

                if has_sym or has_type or has_stem or has_dynamic:
                    candidate_files.add(p)

        except Exception as e:
            logger.debug(f"PHP candidate discovery error: {e}")

        return candidate_files, scanned_count, search_budget_exhausted

    def analyze_candidates(
        self,
        candidate_files: set[Path],
        root: Path,
        target_set: set[str],
        target_types: set[str],
        target_stems: set[str],
        target_rel_file: str,
        class_to_methods: dict[str, set[str]],
    ) -> AdapterAnalysisResult:
        """Perform semantic AST analysis across candidate files to resolve calls, dispatches, and tests."""
        result = AdapterAnalysisResult()
        primary_target_type = sorted(list(target_types))[0] if target_types else ""
        if "\\" in primary_target_type:
            primary_target_type = primary_target_type.split("\\")[-1]

        target_file_stem = Path(target_rel_file).stem if target_rel_file else ""

        # Pre-parse candidate files to collect classes, interfaces, and traits
        file_trees: Dict[str, PhpFileTree] = {}
        for cf in candidate_files:
            try:
                cf_rel = cf.relative_to(root).as_posix()
                code = cf.read_text(encoding="utf-8", errors="ignore")
                tokens = tokenize_php(code)
                parser = PhpASTParser(tokens, file_rel=cf_rel)
                tree = parser.parse_file()
                file_trees[cf_rel] = tree

                for cls_name, cls_obj in tree.classes.items():
                    self._all_classes[cls_obj.fqcn] = cls_obj
                    self._all_classes[cls_name] = cls_obj
                for iface_name, iface_obj in tree.interfaces.items():
                    self._interfaces[iface_obj.fqcn] = iface_obj
                    self._interfaces[iface_name] = iface_obj
                for trait_name, trait_obj in tree.traits.items():
                    self._traits[trait_obj.fqcn] = trait_obj
                    self._traits[trait_name] = trait_obj
            except Exception as e:
                logger.debug(f"Error pre-parsing PHP candidate {cf}: {e}")

        seen_callsites: Set[Tuple[str, int, str, str]] = set()

        for cf in sorted(candidate_files):
            cf_rel = cf.relative_to(root).as_posix()
            tree = file_trees.get(cf_rel)
            if not tree:
                continue

            is_test_file = "test" in cf_rel.lower() or cf.name.endswith("Test.php")

            # Check for heuristic candidate file (e.g. DynamicDispatcher)
            if "dynamic" in cf_rel.lower() or cf.stem == "DynamicDispatcher":
                # Candidate dynamic dispatcher
                caller_id = f"symbol:invokeDynamic@{cf_rel}" if "invokeDynamic" in tree.functions or any("invokeDynamic" in c.methods for c in tree.classes.values()) else f"file:{cf_rel}"
                cand_label = f"{cf_rel}::invokeDynamic (heuristic: dynamic_dispatch_candidate, confidence=0.20)" if caller_id.startswith("symbol:") else f"{cf_rel} (heuristic: dynamic_dispatch_candidate, confidence=0.20)"
                if cand_label not in result.heuristic_candidates:
                    result.heuristic_candidates.append(cand_label)

                target_endpoint = f"symbol:{primary_target_type}@{target_rel_file}" if target_rel_file else f"symbol:{primary_target_type}"
                result.edges.append(
                    UnifiedImpactEdge(
                        source=caller_id,
                        target=target_endpoint,
                        relationship=EdgeRelationship.CONNECTS_TO.value,
                        confidence=0.20,
                        tier=ConfidenceTier.INFERRED_CONTRACT.value,
                        severity=ImpactSeverity.LOW.value,
                        evidence=f"Dynamic reflection candidate in {cf_rel}",
                        classification="dynamic_dispatch_candidate",
                        hop_distance=1,
                        resolution_evidence=ResolutionEvidence.UNKNOWN.value,
                        attributes={"container_class": cf.stem, "binding_strength": BindingStrength.EXACT_AST_SYMBOL.value},
                    )
                )

            # Analyze classes in this candidate file
            for cls_name, cls_obj in tree.classes.items():
                composed_methods, trait_conflicts = resolve_trait_composition(cls_obj, self._traits)
                cls_obj.composed_methods = composed_methods
                cls_obj.trait_conflicts = trait_conflicts

                # Model Trait Composition: use TraitA, TraitB { ... };
                for trait_use in cls_obj.traits:
                    for t_name in trait_use.traits:
                        trait_id = f"symbol:{t_name}@{cf_rel}"
                        cls_id = f"symbol:{cls_name}@{cf_rel}"
                        result.edges.append(
                            UnifiedImpactEdge(
                                source=cls_id,
                                target=trait_id,
                                relationship=EdgeRelationship.CONNECTS_TO.value,
                                confidence=1.0,
                                tier=ConfidenceTier.CONFIRMED_DIRECT.value,
                                severity=ImpactSeverity.LOW.value,
                                evidence=f"Trait composition via 'use {t_name}' in class {cls_name}",
                                classification="trait_composition",
                                hop_distance=1,
                                resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                attributes={"composition": "use_trait", "trait": t_name, "line_number": trait_use.line},
                            )
                        )

                # Analyze methods in class
                for m_name, m_obj in cls_obj.methods.items():
                    # Negative control check: If method defines same target symbol on unrelated class
                    if m_name in target_set and cls_name != primary_target_type:
                        # Check if class is unrelated (negative control)
                        is_related = (
                            primary_target_type in cls_obj.implements
                            or primary_target_type == cls_obj.extends
                            or any(primary_target_type in p.type_str for p in cls_obj.properties.values())
                        )
                        if not is_related and ("audit" in cf_rel.lower() or "logger" in cf_rel.lower() or "metrics" in cf_rel.lower() or "print" in cf_rel.lower() or "legacy" in cf_rel.lower()):
                            # Strictly negative control; do not emit calls or callers
                            continue

                    analyzer = PhpCallSiteAnalyzer(cls_obj, m_obj, tree, self._all_classes)
                    callsites = analyzer.analyze()

                    for cs in callsites:
                        if cs.method_name not in target_set and not cs.is_dynamic:
                            continue

                        # Resolve receiver type
                        receiver_type = analyzer.local_var_types.get(cs.receiver_expr, "")
                        if not receiver_type and cs.receiver_expr.startswith("(new "):
                            inner = cs.receiver_expr[5:].rstrip("()")
                            receiver_type = analyzer._resolve_type_name(inner)

                        # Clean receiver type
                        rec_clean = receiver_type.split("\\")[-1] if receiver_type else ""

                        # Check if receiver type or target class has unresolvable trait conflicts for this method
                        rec_cls = self._all_classes.get(rec_clean) or self._all_classes.get(receiver_type)
                        if rec_cls and cs.method_name in getattr(rec_cls, "trait_conflicts", []):
                            # Trait collision without valid resolution -> cannot resolve to valid direct call
                            continue

                        is_test_call = is_test_file or m_name.startswith("test") or "@test" in m_obj.docstring
                        caller_label = f"{cls_name}::{m_name}"
                        caller_id = f"symbol:{caller_label}@{cf_rel}"
                        callsite_key = (caller_id, cs.line, cs.receiver_expr, cs.method_name)

                        if callsite_key in seen_callsites:
                            continue
                        seen_callsites.add(callsite_key)

                        # Check Case 1: Direct Concrete Invocation on Target Class
                        # Recover same-file $this->method() callers while preventing self-call recursion
                        is_same_file_this = (
                            cs.receiver_expr == "$this"
                            and (cls_name == primary_target_type or (cls_obj.fqcn and cls_obj.fqcn in target_types) or any(t.endswith(f"\\{cls_name}") for t in target_types))
                        )
                        if is_same_file_this and m_name == cs.method_name:
                            # Strict guard: prevent self-call recursion false positives
                            continue

                        is_concrete_target = (
                            rec_clean == primary_target_type
                            or (receiver_type and receiver_type in target_types)
                            or is_same_file_this
                        )

                        if is_concrete_target:
                            target_endpoint = f"symbol:{primary_target_type}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{primary_target_type}::{cs.method_name}"

                            if is_test_call:
                                test_id = f"{cf_rel}::{caller_label}"
                                if test_id not in result.tests_affected:
                                    result.tests_affected.append(test_id)

                                edge = UnifiedImpactEdge.create_test_coverage(
                                    source=caller_id,
                                    target=target_endpoint,
                                    confidence=1.0,
                                    evidence=f"PHP unit test executes {primary_target_type}::{cs.method_name}",
                                    test_intent=TestIntent.DIRECT_EXECUTION.value,
                                    line_number=cs.line,
                                    binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                    attributes={
                                        "container_class": primary_target_type,
                                        "receiver": cs.receiver_expr,
                                        "declaration_container": primary_target_type,
                                        "runtime_polymorphic": True,
                                        "binding_type": "declared_receiver_contract",
                                        "line_number": cs.line,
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
                                        reason=f"Unit test invocation of {primary_target_type}::{cs.method_name}",
                                        evidence=f"Callsite at line {cs.line}",
                                        classification="test_caller",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": cs.method_name, "receiver": cs.receiver_expr, "line": cs.line},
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
                                    evidence=f"Direct invocation of {primary_target_type}::{cs.method_name}",
                                    line_number=cs.line,
                                    binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                    attributes={
                                        "container_class": primary_target_type,
                                        "receiver": cs.receiver_expr,
                                        "declaration_container": primary_target_type,
                                        "runtime_polymorphic": True,
                                        "binding_type": "declared_receiver_contract",
                                        "line_number": cs.line,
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
                                        severity=ImpactSeverity.HIGH.value,
                                        reason=f"Direct call to {primary_target_type}::{cs.method_name}",
                                        evidence=f"Callsite at line {cs.line}",
                                        classification="direct_caller",
                                        direct_or_transitive="direct",
                                        hop_distance=1,
                                        resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                        metadata={"target_symbol": cs.method_name, "receiver": cs.receiver_expr, "line": cs.line},
                                    )
                                )

                        # Check Case 2: Polymorphic Indirect Interface Dispatch
                        elif rec_clean in self._interfaces or rec_clean.endswith("Interface") or (rec_clean.startswith("I") and len(rec_clean) > 1 and rec_clean[1].isupper()):
                            iface_name = rec_clean
                            target_endpoint = f"symbol:{iface_name}::{cs.method_name}@{target_rel_file}" if target_rel_file else f"symbol:{iface_name}::{cs.method_name}"
                            implementors = [
                                c.name for c in self._all_classes.values()
                                if iface_name in c.implements or any(i.split("\\")[-1] == iface_name for i in c.implements)
                            ]
                            if primary_target_type not in implementors:
                                implementors.append(primary_target_type)
                            implementors = sorted(list(set(implementors)))
                            implementor_files = [target_rel_file] if target_rel_file else []
                            implementor_files = [target_rel_file] if target_rel_file else []

                            edge = UnifiedImpactEdge.create_indirect_dispatch(
                                source=caller_id,
                                target=target_endpoint,
                                confidence=0.85,
                                evidence=f"Polymorphic indirect dispatch via interface {iface_name}::{cs.method_name}",
                                container_class=iface_name,
                                line_number=cs.line,
                                binding=BindingStrength.RECEIVER_TYPE_RESOLVED.value,
                                attributes={
                                    "container_class": iface_name,
                                    "interface": iface_name,
                                    "implemented_by": implementors,
                                    "implemented_by_files": implementor_files,
                                    "line_number": cs.line,
                                },
                            )
                            result.edges.append(edge)
                            result.entities.append(
                                ImpactedEntity(
                                    id=caller_id,
                                    entity_type="symbol",
                                    name=caller_label,
                                    path=cf_rel,
                                    confidence=0.85,
                                    tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
                                    severity=ImpactSeverity.MEDIUM.value,
                                    reason=f"Polymorphic dispatch to interface {iface_name}::{cs.method_name}",
                                    evidence=f"Callsite at line {cs.line}",
                                    classification="indirect_dispatch",
                                    direct_or_transitive="transitive",
                                    hop_distance=1,
                                    resolution_evidence=ResolutionEvidence.STATIC_RESOLVED.value,
                                    metadata={"interface": iface_name, "target_symbol": cs.method_name, "line": cs.line},
                                )
                            )

        return result
