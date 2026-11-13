"""Deterministic C++17 semantic pre-analysis and callsite resolution for Pi Lite.

This module intentionally lives inside ``mcp_server/semantic_index`` so that
historical C++ parser modules under ``mcp_server/impact`` remain untouched and
``clang++`` is never required at runtime.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from ..impact.languages.cpp import CppSemanticAdapter, tokenize_cpp

_BINARY_OR_STMT_STOP_VALS = frozenset({
    ";", "{", "}", "(", "[", "]", ",", "=", "?", ":",
    "+", "-", "*", "/", "%", "<", ">", "<=", ">=", "==", "!=",
    "&", "|", "^", "~", "&&", "||", "!", "<<", ">>",
    "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<=", ">>=",
    "return", "if", "else", "while", "for", "switch", "case",
    "throw", "new", "delete", "sizeof", "co_await", "co_return",
})

_NON_CALL_KEYWORDS = frozenset({
    "if", "else", "for", "while", "switch", "case", "default", "return",
    "sizeof", "alignof", "decltype", "static_assert", "typeid", "noexcept",
    "throw", "catch", "try", "new", "delete", "typedef", "using", "namespace",
    "struct", "class", "enum", "union", "template", "typename", "const",
    "volatile", "constexpr", "inline", "static", "virtual", "override",
    "final", "explicit", "friend", "operator", "public", "private", "protected",
    "static_cast", "dynamic_cast", "reinterpret_cast", "const_cast",
})

_PRIMITIVE_TYPE_KW = frozenset({
    "void", "bool", "char", "wchar_t", "char16_t", "char32_t", "char8_t",
    "short", "int", "long", "signed", "unsigned", "float", "double", "auto",
})

_NS_ALIAS_RE = re.compile(
    r"^\s*namespace\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([A-Za-z_][A-Za-z0-9_:]*)\s*;"
)
_USING_NS_RE = re.compile(
    r"^\s*using\s+namespace\s+([A-Za-z_][A-Za-z0-9_:]*)\s*;"
)
_USING_DECL_RE = re.compile(
    r"^\s*using\s+([A-Za-z_][A-Za-z0-9_:]*(?:::[A-Za-z_][A-Za-z0-9_]*)+)\s*;"
)
_DEFINE_RE = re.compile(
    r"^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)(?:\(([^)]*)\))?(?:\s+(.*))?$"
)
_TPL_HEADER_RE = re.compile(r"\btemplate\s*<([^<>]+)>")


@dataclass(frozen=True)
class CppMacroDef:
    name: str
    params: tuple[str, ...]
    body: str
    is_func_like: bool
    line: int
    file_rel: str


@dataclass
class CppPreprocessResult:
    scrubbed_code: str
    ns_aliases: list[dict[str, Any]] = field(default_factory=list)
    using_decls: list[dict[str, Any]] = field(default_factory=list)
    using_namespaces: list[dict[str, Any]] = field(default_factory=list)
    macros: list[CppMacroDef] = field(default_factory=list)
    cond_lines: frozenset[int] = field(default_factory=frozenset)
    tpl_params_by_line: dict[int, list[str]] = field(default_factory=dict)


def _strip_line_comments_and_strings(text: str, in_block_comment: bool) -> tuple[str, bool]:
    """Return code outside comments/strings on one line plus updated block-comment state."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str: str | None = None
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
            else:
                i += 1
            continue
        if in_str is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "/":
            break
        if ch in ('"', "'"):
            in_str = ch
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out), in_block_comment


def _extract_tpl_param_names(raw_params: str) -> list[str]:
    names: list[str] = []
    for part in raw_params.split(","):
        p = part.split("=")[0].strip()
        if not p:
            continue
        toks = p.replace("...", " ").split()
        if len(toks) >= 2 and toks[0] in ("typename", "class", "auto"):
            nm = toks[-1].strip()
            if nm and nm.isidentifier():
                names.append(nm)
    return names


def _parse_pp_directive(line_strip: str) -> tuple[str, str]:
    rest = line_strip.lstrip("#").strip()
    if not rest:
        return "", ""
    parts = rest.split(None, 1)
    return parts[0], (parts[1] if len(parts) > 1 else "")


def preprocess_cpp_source(code: str, rel_path: str = "") -> CppPreprocessResult:
    """Pre-scan C++ source for aliases, using declarations, macros, templates, and guards."""
    raw_lines = code.splitlines(keepends=True)
    scrubbed_lines = list(raw_lines)
    ns_aliases: list[dict[str, Any]] = []
    using_decls: list[dict[str, Any]] = []
    using_namespaces: list[dict[str, Any]] = []
    macros: list[CppMacroDef] = []
    cond_lines: set[int] = set()
    tpl_params_by_line: dict[int, list[str]] = {}

    # Detect file-level header include guard `#ifndef GUARD` followed immediately by `#define GUARD`
    non_comment_indices: list[int] = []
    scan_bc = False
    for idx_scan, ln_scan in enumerate(raw_lines):
        cleaned_scan, scan_bc = _strip_line_comments_and_strings(ln_scan, scan_bc)
        if not cleaned_scan.strip():
            continue
        non_comment_indices.append(idx_scan)
        if len(non_comment_indices) >= 2:
            break
    header_guard_macro: str | None = None
    header_guard_line_idx: int | None = None
    if len(non_comment_indices) >= 2:
        l0 = raw_lines[non_comment_indices[0]].strip()
        l1 = raw_lines[non_comment_indices[1]].strip()
        if l0.startswith("#") and l1.startswith("#"):
            d0, a0 = _parse_pp_directive(l0)
            d1, a1 = _parse_pp_directive(l1)
            if d0 == "ifndef" and d1 == "define" and a0.strip() and a1.strip() and a1.strip().split()[0] == a0.strip():
                header_guard_macro = a0.strip()
                header_guard_line_idx = non_comment_indices[0]

    pp_stack: list[tuple[str, bool]] = []  # (directive, is_header_guard)
    brace_depth = 0
    ns_stack: list[tuple[str, int]] = []  # (ns_name, brace_depth_at_open)
    in_block_comment = False
    pending_tpl_params: list[str] | None = None

    idx = 0
    total = len(raw_lines)
    while idx < total:
        lineno = idx + 1
        raw_ln = raw_lines[idx]
        nl = "\n" if raw_ln.endswith("\n") else ""
        stripped = raw_ln.strip()

        if stripped.startswith("#"):
            # Handle line continuations for #define
            joined = stripped
            end_idx = idx
            while joined.endswith("\\") and end_idx + 1 < total:
                joined = joined[:-1].rstrip() + " " + raw_lines[end_idx + 1].strip()
                end_idx += 1

            d_kw, d_arg = _parse_pp_directive(joined)
            if d_kw in ("if", "ifdef", "ifndef"):
                is_guard = bool(header_guard_line_idx is not None and idx == header_guard_line_idx)
                pp_stack.append((d_kw, is_guard))
            elif d_kw in ("elif", "else"):
                if pp_stack:
                    _, is_guard = pp_stack[-1]
                    pp_stack[-1] = (d_kw, is_guard)
            elif d_kw == "endif":
                if pp_stack:
                    pp_stack.pop()
            elif d_kw == "define":
                m_def = _DEFINE_RE.match(joined)
                if m_def and m_def.group(1) != header_guard_macro:
                    m_name = m_def.group(1)
                    raw_params = m_def.group(2)
                    m_body = (m_def.group(3) or "").strip()
                    if raw_params is not None:
                        params = tuple(p.strip() for p in raw_params.split(",") if p.strip())
                        is_func = True
                    else:
                        params = ()
                        is_func = False
                    if m_body:
                        macros.append(
                            CppMacroDef(
                                name=m_name,
                                params=params,
                                body=m_body,
                                is_func_like=is_func,
                                line=lineno,
                                file_rel=rel_path,
                            )
                        )
            idx = end_idx + 1
            continue

        if any(not is_guard for _, is_guard in pp_stack):
            cond_lines.add(lineno)

        clean_ln, in_block_comment = _strip_line_comments_and_strings(raw_ln, in_block_comment)
        clean_strip = clean_ln.strip()
        cur_scope_ns = "::".join(name for name, _ in ns_stack)

        # Track template<...> header for next declaration line
        m_tpl = _TPL_HEADER_RE.search(clean_strip)
        if m_tpl:
            tparams = _extract_tpl_param_names(m_tpl.group(1))
            if tparams:
                tpl_params_by_line[lineno] = tparams
                tpl_params_by_line[lineno + 1] = tparams
                pending_tpl_params = tparams
        elif pending_tpl_params and clean_strip and not clean_strip.startswith("#"):
            tpl_params_by_line[lineno] = pending_tpl_params
            if "{" in clean_strip or ";" in clean_strip:
                pending_tpl_params = None

        # Detect `namespace alias = target;` and neutralize in scrubbed_code
        m_na = _NS_ALIAS_RE.match(clean_strip)
        if m_na:
            ns_aliases.append({
                "alias": m_na.group(1),
                "target": m_na.group(2),
                "scope_ns": cur_scope_ns,
                "line": lineno,
                "brace_depth": brace_depth,
            })
            scrubbed_lines[idx] = f"// cpp_xray_ns_alias {m_na.group(1)} = {m_na.group(2)}{nl}"
            idx += 1
            continue

        m_uns = _USING_NS_RE.match(clean_strip)
        if m_uns:
            using_namespaces.append({
                "target_ns": m_uns.group(1),
                "scope_ns": cur_scope_ns,
                "line": lineno,
                "brace_depth": brace_depth,
            })

        m_ud = _USING_DECL_RE.match(clean_strip)
        if m_ud and "=" not in clean_strip:
            fq_t = m_ud.group(1)
            using_decls.append({
                "short_name": fq_t.split("::")[-1],
                "target_fqn": fq_t,
                "scope_ns": cur_scope_ns,
                "line": lineno,
                "brace_depth": brace_depth,
            })

        # Track namespace openings and brace depth cleanly
        m_ns_open = re.match(r"^\s*namespace\s+([A-Za-z_][A-Za-z0-9_:]*)\s*\{", clean_strip)
        opens = clean_ln.count("{")
        closes = clean_ln.count("}")
        if m_ns_open:
            for part in m_ns_open.group(1).split("::"):
                ns_stack.append((part, brace_depth + 1))
        brace_depth = max(0, brace_depth + opens - closes)
        while ns_stack and brace_depth < ns_stack[-1][1]:
            ns_stack.pop()
        idx += 1

    return CppPreprocessResult(
        scrubbed_code="".join(scrubbed_lines),
        ns_aliases=ns_aliases,
        using_decls=using_decls,
        using_namespaces=using_namespaces,
        macros=macros,
        cond_lines=frozenset(cond_lines),
        tpl_params_by_line=tpl_params_by_line,
    )


def _skip_angle_brackets(tokens: Sequence[Any], idx: int) -> int:
    """If tokens[idx] is '<' forming balanced template args before '(', return index after '>' else -1."""
    n = len(tokens)
    if idx >= n or tokens[idx].val != "<":
        return -1
    depth = 0
    j = idx
    while j < n and (j - idx) < 48:
        v = tokens[j].val
        if v == "<":
            depth += 1
        elif v == ">":
            depth -= 1
            if depth == 0:
                if j + 1 < n and tokens[j + 1].val in ("(", "{", "::", "IDENT") or (
                    j + 1 < n and tokens[j + 1].kind == "IDENT"
                ):
                    return j + 1
                return -1
        elif v == ">>":
            depth -= 2
            if depth <= 0:
                return j + 1 if depth == 0 else -1
        elif v in (";", "{", "}"):
            return -1
        j += 1
    return -1


def _find_matching_delim(tokens: Sequence[Any], open_idx: int, open_v: str, close_v: str) -> int:
    depth = 0
    n = len(tokens)
    i = open_idx
    while i < n:
        v = tokens[i].val
        if v == open_v:
            depth += 1
        elif v == close_v:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n - 1


def _expand_tokens_with_macros(
    tokens: Sequence[Any],
    macro_map: Mapping[str, CppMacroDef],
    cond_lines: frozenset[int],
    depth: int = 0,
) -> tuple[list[Any], set[str], set[int]]:
    """Expand header/source macro invocations while preserving outer callsite line numbers."""
    if not macro_map or depth >= 4:
        return list(tokens), set(), set()

    expanded: list[Any] = []
    extra_prefilter: set[str] = set()
    macro_tok_ids: set[int] = set()
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        mdef = macro_map.get(tok.val) if tok.kind == "IDENT" else None
        if mdef is None:
            expanded.append(tok)
            i += 1
            continue

        if mdef.is_func_like:
            if i + 1 >= n or tokens[i + 1].val != "(":
                expanded.append(tok)
                i += 1
                continue
            close_i = _find_matching_delim(tokens, i + 1, "(", ")")
            # Split top-level arguments
            raw_args: list[list[Any]] = [[]]
            p_dep = 0
            b_dep = 0
            for k in range(i + 2, close_i):
                tk = tokens[k]
                if tk.val in ("(", "["):
                    p_dep += 1
                elif tk.val in (")", "]"):
                    p_dep = max(0, p_dep - 1)
                elif tk.val == "{":
                    b_dep += 1
                elif tk.val == "}":
                    b_dep = max(0, b_dep - 1)
                if tk.val == "," and p_dep == 0 and b_dep == 0:
                    raw_args.append([])
                else:
                    raw_args[-1].append(tk)
            arg_texts = [" ".join(t.val for t in a).strip() for a in raw_args]
            body_text = mdef.body
            for p_idx, pname in enumerate(mdef.params):
                rep = arg_texts[p_idx] if p_idx < len(arg_texts) else ""
                body_text = re.sub(rf"\b{re.escape(pname)}\b", lambda _m, r=rep: r, body_text)
            rep_toks = tokenize_cpp(body_text)
            is_cond_here = bool(tok.is_conditional or (tok.line in cond_lines))
            pinned = [
                type(tok)(kind=rt.kind, val=rt.val, line=tok.line, col=tok.col, is_conditional=is_cond_here)
                for rt in rep_toks
            ]
            for rt in pinned:
                macro_tok_ids.add(id(rt))
                if rt.kind == "IDENT" and len(rt.val) <= 80:
                    extra_prefilter.add(rt.val)
            sub_toks, sub_pf, sub_mids = _expand_tokens_with_macros(pinned, macro_map, cond_lines, depth + 1)
            for st in sub_toks:
                macro_tok_ids.add(id(st))
            macro_tok_ids |= sub_mids
            expanded.extend(sub_toks)
            extra_prefilter |= sub_pf
            i = close_i + 1
        else:
            rep_toks = tokenize_cpp(mdef.body)
            is_cond_here = bool(tok.is_conditional or (tok.line in cond_lines))
            pinned = [
                type(tok)(kind=rt.kind, val=rt.val, line=tok.line, col=tok.col, is_conditional=is_cond_here)
                for rt in rep_toks
            ]
            for rt in pinned:
                macro_tok_ids.add(id(rt))
                if rt.kind == "IDENT" and len(rt.val) <= 80:
                    extra_prefilter.add(rt.val)
            sub_toks, sub_pf, sub_mids = _expand_tokens_with_macros(pinned, macro_map, cond_lines, depth + 1)
            for st in sub_toks:
                macro_tok_ids.add(id(st))
            macro_tok_ids |= sub_mids
            expanded.extend(sub_toks)
            extra_prefilter |= sub_pf
            i += 1
    return expanded, extra_prefilter, macro_tok_ids


def _strip_tpl_args_from_type(t_str: str) -> str:
    if "<" not in t_str:
        return t_str
    out: list[str] = []
    dep = 0
    for ch in t_str:
        if ch == "<":
            dep += 1
        elif ch == ">":
            dep = max(0, dep - 1)
        elif dep == 0:
            out.append(ch)
    return "".join(out)


def _norm_base_type_with_qual(raw_t: str) -> str:
    """Normalize `const ns::Box<int>*&` -> `ns::Box`, preserving namespace qualifiers."""
    s = _strip_tpl_args_from_type(raw_t or "")
    for kw in ("const", "volatile", "struct", "class", "typename", "mutable"):
        s = re.sub(rf"\b{kw}\b", " ", s)
    s = s.replace("*", " ").replace("&", " ").strip()
    s = re.sub(r"\s+", "", s)
    return s


def _infer_arg_type(arg_toks: Sequence[Any], local_types: Mapping[str, str]) -> str:
    if not arg_toks:
        return "unknown"
    if len(arg_toks) == 1:
        t0 = arg_toks[0]
        if t0.kind == "STR":
            if t0.val.startswith("'") and len(t0.val) <= 4:
                return "char"
            return "const char*"
        if t0.kind == "KW" and t0.val in ("true", "false"):
            return "bool"
        if t0.kind == "NUM":
            v = t0.val
            if v.endswith(("f", "F")):
                return "float"
            if "." in v or "e" in v.lower():
                return "double"
            if v.endswith(("l", "L")):
                return "long"
            return "int"
        if t0.kind == "IDENT":
            lt = local_types.get(t0.val)
            if lt:
                return CppSemanticAdapter._normalize_type(lt) or lt
            return "unknown"
    # Check static_cast<T>(...) / C cast / typed unary op like -1.5
    if len(arg_toks) == 2 and arg_toks[0].val in ("+", "-") and arg_toks[1].kind == "NUM":
        return _infer_arg_type([arg_toks[1]], local_types)
    if arg_toks[0].val in ("static_cast", "reinterpret_cast", "const_cast", "dynamic_cast") and len(arg_toks) >= 4 and arg_toks[1].val == "<":
        end_ang = _skip_angle_brackets(arg_toks, 1)
        if end_ang > 2:
            cast_t = " ".join(t.val for t in arg_toks[2 : end_ang - 1])
            return CppSemanticAdapter._normalize_type(cast_t) or cast_t
    return "unknown"


def _parse_args_slice(
    tokens: Sequence[Any],
    open_paren_idx: int,
    local_types: Mapping[str, str],
) -> tuple[int, int, list[str]]:
    close_idx = _find_matching_delim(tokens, open_paren_idx, "(", ")")
    if close_idx == open_paren_idx + 1:
        return close_idx, 0, []
    args: list[list[Any]] = [[]]
    p_dep = 0
    b_dep = 0
    a_dep = 0
    for k in range(open_paren_idx + 1, close_idx):
        tk = tokens[k]
        if tk.val in ("(", "["):
            p_dep += 1
        elif tk.val in (")", "]"):
            p_dep = max(0, p_dep - 1)
        elif tk.val == "{":
            b_dep += 1
        elif tk.val == "}":
            b_dep = max(0, b_dep - 1)
        elif tk.val == "<":
            a_dep += 1
        elif tk.val == ">" and a_dep > 0:
            a_dep -= 1
        elif tk.val == ">>" and a_dep > 0:
            a_dep = max(0, a_dep - 2)
        if tk.val == "," and p_dep == 0 and b_dep == 0 and a_dep == 0:
            args.append([])
        else:
            args[-1].append(tk)
    arg_types = [_infer_arg_type(a, local_types) for a in args]
    return close_idx, len(args), arg_types


def _extract_fn_namespace(fn_obj: Any, cls_obj: Any, file_ns: str) -> str:
    if cls_obj is not None and getattr(cls_obj, "namespace", ""):
        return str(cls_obj.namespace)
    qname = str(getattr(fn_obj, "qualified_name", "") or "")
    cont = str(getattr(fn_obj, "container_name", "") or "")
    if "::" in qname:
        parts = qname.split("::")[:-1]
        if cont and parts and parts[-1] == cont:
            parts = parts[:-1]
        return "::".join(parts)
    return file_ns or ""


def _scan_locals_and_ctors(
    tokens: Sequence[Any],
    fn_obj: Any,
    cls_obj: Any,
    all_classes: Mapping[str, Any],
    eff_type_aliases: Mapping[str, str],
    pre_res: CppPreprocessResult,
    known_fn_targets: Mapping[str, str],
) -> tuple[dict[str, str], dict[str, str], set[int], list[dict[str, Any]], set[str]]:
    """Infer local variable types, function-pointer bindings, and constructor declarations."""
    local_types: dict[str, str] = {}
    local_fn_ptrs: dict[str, str] = {}
    ctor_var_paren_indices: set[int] = set()
    ctor_sites: list[dict[str, Any]] = []
    fn_ptr_param_names: set[str] = set()

    def _resolve_alias(raw_t: str) -> str:
        t = raw_t.strip()
        seen: set[str] = set()
        while t and t not in seen:
            seen.add(t)
            mapped = eff_type_aliases.get(t) or eff_type_aliases.get(t.split("::")[-1])
            if not mapped:
                break
            t = mapped
        return t

    eff_cls = cls_obj
    if eff_cls is None:
        ool_cls = str(getattr(fn_obj, "container_name", "") or "")
        if ool_cls:
            eff_cls = all_classes.get(ool_cls)
    if eff_cls is not None:
        for f_name, f_obj in getattr(eff_cls, "fields", {}).items():
            local_types[f_name] = _resolve_alias(str(getattr(f_obj, "type_str", "") or ""))
    for p in getattr(fn_obj, "params", ()):
        pname = str(getattr(p, "name", "") or "")
        ptype = _resolve_alias(str(getattr(p, "type_str", "") or ""))
        if pname:
            local_types[pname] = ptype
            if "(*)" in ptype or "(*" in ptype or "FuncPtr" in ptype or "Callback" in ptype:
                fn_ptr_param_names.add(pname)

    # Scan statements split by top-level ';'
    n = len(tokens)
    i = 0
    while i < n:
        tok = tokens[i]
        # Track function-pointer assignments: `[Type] var = &ns::fn;` or `Type (*var)(...) = &ns::fn;`
        if tok.val == "=" and i >= 1:
            lhs_var = ""
            if tokens[i - 1].kind == "IDENT":
                lhs_var = tokens[i - 1].val
            elif i >= 5 and tokens[i - 1].val == ")":
                p_idx = i - 1
                depth = 0
                while p_idx >= 0:
                    if tokens[p_idx].val == ")":
                        depth += 1
                    elif tokens[p_idx].val == "(":
                        depth -= 1
                        if depth == 0:
                            break
                    p_idx -= 1
                if (
                    p_idx >= 4
                    and tokens[p_idx - 1].val == ")"
                    and tokens[p_idx - 2].kind == "IDENT"
                    and tokens[p_idx - 3].val == "*"
                    and tokens[p_idx - 4].val == "("
                ):
                    lhs_var = tokens[p_idx - 2].val
            if lhs_var and lhs_var not in _NON_CALL_KEYWORDS and i + 1 < n:
                j = i + 1
                if tokens[j].val == "&":
                    j += 1
                rhs_parts: list[str] = []
                while j < n and tokens[j].kind == "IDENT":
                    rhs_parts.append(tokens[j].val)
                    if j + 1 < n and tokens[j + 1].val == "::":
                        j += 2
                    else:
                        j += 1
                        break
                if rhs_parts and (j >= n or tokens[j].val in (";", ",", ")")):
                    rhs_fqn = "::".join(rhs_parts)
                    if rhs_fqn in known_fn_targets or rhs_parts[-1] in known_fn_targets:
                        local_fn_ptrs[lhs_var] = rhs_fqn
        # Match statement-start declaration `[const] [ns::]Type[<...>] [*|&] varName [;|=|(|{]`
        at_stmt_start = i == 0 or tokens[i - 1].val in (";", "{", "}", ")")
        if at_stmt_start and tok.val not in ("return", "using", "namespace", "typedef", "throw", "delete", "case"):
            j = i
            while j < n and tokens[j].val in ("const", "volatile", "constexpr", "static", "mutable"):
                j += 1
            if j < n and (tokens[j].kind == "IDENT" or tokens[j].val in _PRIMITIVE_TYPE_KW):
                type_parts = [tokens[j].val]
                k = j + 1
                while k + 1 < n and tokens[k].val == "::" and tokens[k + 1].kind == "IDENT":
                    type_parts.append(tokens[k + 1].val)
                    k += 2
                # Skip optional template args `< ... >`
                if k < n and tokens[k].val == "<":
                    depth = 0
                    while k < n:
                        if tokens[k].val == "<":
                            depth += 1
                        elif tokens[k].val == ">":
                            depth -= 1
                            if depth == 0:
                                k += 1
                                break
                        elif tokens[k].val == ">>":
                            depth -= 2
                            if depth <= 0:
                                k += 1
                                break
                        elif tokens[k].val == ";":
                            break
                        k += 1
                # Handle unsigned/long multi-word primitives
                while k < n and tokens[k].val in _PRIMITIVE_TYPE_KW:
                    type_parts.append(tokens[k].val)
                    k += 1
                ptr_suffix = ""
                while k < n and tokens[k].val in ("*", "&"):
                    ptr_suffix += tokens[k].val
                    k += 1
                if k < n and tokens[k].kind == "IDENT":
                    var_tok = tokens[k]
                    nxt_val = tokens[k + 1].val if k + 1 < n else ""
                    if var_tok.val not in _NON_CALL_KEYWORDS and nxt_val in (";", "=", "(", "{"):
                        raw_qual_type = "::".join(type_parts)
                        resolved_qual_type = _resolve_alias(raw_qual_type)
                        full_type = resolved_qual_type + ptr_suffix
                        local_types[var_tok.val] = full_type
                        is_primitive = len(type_parts) == 1 and type_parts[0] in _PRIMITIVE_TYPE_KW
                        if not is_primitive and not ptr_suffix and nxt_val in ("(", "{"):
                            # Constructor call like `Widget w(7)` or `Box<int> b{c};` or `PublicDiskEngine eng(1024)`
                            cls_short = resolved_qual_type.split("::")[-1]
                            qual_cls = resolved_qual_type
                            if nxt_val == "(":
                                ctor_var_paren_indices.add(k)
                                close_p, arg_cnt, arg_types = _parse_args_slice(tokens, k + 1, local_types)
                            else:
                                arg_cnt = 0 if (k + 2 < n and tokens[k + 2].val == "}") else 1
                                arg_types = ["unknown"] * arg_cnt
                            ctor_sites.append({
                                "callee": cls_short,
                                "scope_qualifier": qual_cls if "::" in qual_cls else "",
                                "call_kind": "constructor",
                                "receiver_expr": qual_cls if "::" in qual_cls else "",
                                "receiver_bound_type": qual_cls,
                                "arg_count": arg_cnt,
                                "arg_types": arg_types,
                                "line": int(var_tok.line),
                                "is_conditional": bool(var_tok.is_conditional or (var_tok.line in pre_res.cond_lines)),
                                "is_constructor": True,
                            })
        i += 1
    return local_types, local_fn_ptrs, ctor_var_paren_indices, ctor_sites, fn_ptr_param_names


def extract_cpp_function_callsites(
    *,
    fn_obj: Any,
    cls_obj: Any,
    tree: Any,
    all_classes: Mapping[str, Any],
    pre_res: CppPreprocessResult,
    macro_map: Mapping[str, CppMacroDef],
    known_fn_targets: Mapping[str, str],
    workspace_file_ctx: Mapping[str, Any],
    rel_path: str,
    is_test_file: bool,
) -> tuple[list[dict[str, Any]], set[str]]:
    """Extract semantically rich callsites for one C++ function or method."""
    raw_body = list(getattr(fn_obj, "body_tokens", ()) or ())
    if not raw_body:
        return [], set()

    tokens, extra_prefilter, macro_tok_ids = _expand_tokens_with_macros(raw_body, macro_map, pre_res.cond_lines)

    file_ns = str(getattr(tree, "namespace", "") or "")
    fn_ns = _extract_fn_namespace(fn_obj, cls_obj, file_ns)
    out_of_line_cls = "" if cls_obj is not None else str(getattr(fn_obj, "container_name", "") or "")
    tpl_params: set[str] = set()
    if cls_obj is not None:
        tpl_params.update(pre_res.tpl_params_by_line.get(int(getattr(cls_obj, "line", 0) or 0), ()))
    fn_line = int(getattr(fn_obj, "line", 0) or 0)
    tpl_params.update(pre_res.tpl_params_by_line.get(fn_line, ()))
    tpl_params.update(getattr(fn_obj, "template_params", ()) or ())
    ret_t = str(getattr(fn_obj, "return_type", "") or "")
    for m_rt in _TPL_HEADER_RE.finditer(ret_t):
        tpl_params.update(_extract_tpl_param_names(m_rt.group(1)))

    # Collect per-file + inherited include using_decls, using_namespaces, ns_aliases, type_aliases
    fctx = workspace_file_ctx.get(rel_path, {})
    eff_ns_aliases = dict(fctx.get("effective_ns_aliases", {}))
    eff_using_decls = dict(fctx.get("effective_using_decls", {}))
    eff_using_namespaces = list(fctx.get("effective_using_namespaces", ()))
    eff_using_ns_set = set(eff_using_namespaces)
    eff_type_aliases = dict(fctx.get("effective_type_aliases", {}))

    local_types, local_fn_ptrs, ctor_paren_idxs, ctor_sites, fn_ptr_params = _scan_locals_and_ctors(
        tokens, fn_obj, cls_obj, all_classes, eff_type_aliases, pre_res, known_fn_targets
    )

    caller_cls_name = cls_obj.name if cls_obj else ""
    caller_sym_name = str(getattr(fn_obj, "name", "") or "")
    is_test_fn = bool(
        is_test_file
        or caller_sym_name.startswith("test")
        or caller_sym_name.startswith("TEST")
        or caller_sym_name == "main"
    )

    # Function-body using directives & aliases refine scope progressively by line number;
    # store only per-callsite deltas (file-inherited effective scope lives once per file).
    body_ns_aliases = [(a["line"], a["alias"], a["target"]) for a in pre_res.ns_aliases if a["brace_depth"] > 0]
    body_using_decls = [(u["line"], u["short_name"], u["target_fqn"]) for u in pre_res.using_decls if u["brace_depth"] > 0]
    body_using_ns = [(u["line"], u["target_ns"]) for u in pre_res.using_namespaces if u["brace_depth"] > 0]

    callsites: list[dict[str, Any]] = []

    def _scope_delta_for_line(ln: int) -> tuple[dict[str, str], dict[str, str], list[str]]:
        dna: dict[str, str] = {}
        for lno, al, tgt in body_ns_aliases:
            if lno <= ln and eff_ns_aliases.get(al) != tgt:
                dna[al] = tgt
        dud: dict[str, str] = {}
        for lno, sn, tf in body_using_decls:
            if lno <= ln and eff_using_decls.get(sn) != tf:
                dud[sn] = tf
        duns: list[str] = []
        for lno, tns in body_using_ns:
            if lno <= ln and tns not in eff_using_ns_set and tns not in duns:
                duns.append(tns)
        return dna, dud, duns

    def _make_callsite(
        *,
        callee_name: str,
        receiver_expr: str,
        receiver_bound_type: str | None,
        arg_count: int | None,
        arg_types: list[str],
        line_number: int,
        is_conditional: bool,
        conditional_reason: str | None,
        call_kind: str,
        dna: dict[str, str],
        dud: dict[str, str],
        duns: list[str],
        is_pointer_call: bool = False,
        is_dynamic: bool = False,
        dynamic_kind: str | None = None,
        scope_qualifier: str = "",
        is_macro_expanded: bool = False,
        is_dependent_unresolved: bool = False,
        bound_fn_target: str | None = None,
    ) -> dict[str, Any]:
        meta: dict[str, Any] = {"call_kind": call_kind}
        if is_pointer_call:
            meta["is_pointer_call"] = True
        if fn_ns and fn_ns != file_ns:
            meta["fn_namespace"] = fn_ns
        if out_of_line_cls:
            meta["out_of_line_class"] = out_of_line_cls
        if scope_qualifier and scope_qualifier != receiver_expr:
            meta["scope_qualifier"] = scope_qualifier
        if is_macro_expanded:
            meta["is_macro_expanded"] = True
        if is_dependent_unresolved:
            meta["is_dependent_unresolved"] = True
        if bound_fn_target:
            meta["bound_fn_target"] = bound_fn_target
        if dynamic_kind:
            meta["dynamic_kind"] = dynamic_kind
        if dna:
            meta["local_ns_aliases"] = dna
        if dud:
            meta["local_using_decls"] = dud
        if duns:
            meta["local_using_namespaces"] = duns
        return {
            "caller_symbol": caller_sym_name,
            "caller_container": caller_cls_name or None,
            "callee_name": callee_name,
            "receiver_expr": receiver_expr,
            "receiver_bound_type": receiver_bound_type,
            "arg_count": arg_count,
            "arg_types": arg_types,
            "line_number": line_number,
            "is_test": is_test_fn,
            "is_conditional": is_conditional,
            "conditional_reason": conditional_reason,
            "is_dynamic": is_dynamic,
            "dynamic_kind": dynamic_kind,
            "metadata": meta,
        }

    for cs in ctor_sites:
        dna, dud, duns = _scope_delta_for_line(cs["line"])
        if cs["callee"]:
            extra_prefilter.add(cs["callee"])
        callsites.append(
            _make_callsite(
                callee_name=cs["callee"],
                receiver_expr=cs["receiver_expr"],
                receiver_bound_type=cs["receiver_bound_type"],
                arg_count=cs["arg_count"],
                arg_types=cs["arg_types"],
                line_number=cs["line"],
                is_conditional=cs["is_conditional"],
                conditional_reason="preprocessor" if cs["is_conditional"] else None,
                call_kind="constructor",
                scope_qualifier=cs["scope_qualifier"],
                dna=dna,
                dud=dud,
                duns=duns,
            )
        )

    n = len(tokens)
    i = 0
    while i < n:
        tok = tokens[i]
        if tok.kind != "IDENT" or tok.val in _NON_CALL_KEYWORDS or i in ctor_paren_idxs:
            i += 1
            continue

        # Support optional explicit template args before `(`: `fn<int>(...)` or `obj.template m<T>(...)`
        call_open_idx = -1
        if i + 1 < n and tokens[i + 1].val == "(":
            call_open_idx = i + 1
        elif i + 1 < n and tokens[i + 1].val == "<":
            after_ang = _skip_angle_brackets(tokens, i + 1)
            if after_ang != -1 and after_ang < n and tokens[after_ang].val == "(":
                call_open_idx = after_ang

        if call_open_idx == -1:
            i += 1
            continue

        callee_name = tok.val
        ln = int(tok.line)
        is_macro_exp = id(tok) in macro_tok_ids
        is_cond = bool(tok.is_conditional or (ln in pre_res.cond_lines) or is_macro_exp)
        cond_reason = "macro_expansion" if is_macro_exp else ("preprocessor" if is_cond else None)
        close_idx, arg_count, arg_types = _parse_args_slice(tokens, call_open_idx, local_types)
        dna, dud, duns = _scope_delta_for_line(ln)

        # Look backward for `.`, `->`, `::`, or `new`
        prev = tokens[i - 1].val if i > 0 else ""
        # Handle `obj.template m<T>(` or `obj->template m<T>(`
        member_op_idx = -1
        if prev in (".", "->"):
            member_op_idx = i - 1
        elif prev == "template" and i >= 2 and tokens[i - 2].val in (".", "->"):
            member_op_idx = i - 2

        if member_op_idx != -1:
            # Extract receiver chain backward, stopping on all C++ binary/statement operators
            r_idx = member_op_idx - 1
            if r_idx >= 0 and tokens[r_idx].val == ")":
                # Chained temporary like `FrameCodec().encode(...)`
                open_tmp = _find_matching_delim_back(tokens, r_idx, ")", "(")
                r_idx = open_tmp - 1
            rec_parts: list[str] = []
            while r_idx >= 0:
                rv = tokens[r_idx].val
                if rv in _BINARY_OR_STMT_STOP_VALS or tokens[r_idx].kind in ("STR", "NUM"):
                    break
                if rv == "::" or tokens[r_idx].kind == "IDENT":
                    rec_parts.append(rv)
                    r_idx -= 1
                    continue
                break
            rec_expr = "".join(reversed(rec_parts)).strip(":")
            # Resolve bound type
            rec_base = rec_expr.split("::")[-1] if rec_expr else ""
            raw_bound = local_types.get(rec_expr) or local_types.get(rec_base) or ""
            if not raw_bound and rec_expr:
                # Temporary construction `wire::FrameCodec().encode()`
                raw_bound = rec_expr
            norm_raw = _norm_base_type_with_qual(raw_bound)
            base_id = norm_raw.split("::")[-1] if norm_raw else ""
            is_dep_unres = bool(base_id and base_id in tpl_params)
            extra_prefilter.add(callee_name)
            if norm_raw:
                for p in norm_raw.split("::"):
                    if p:
                        extra_prefilter.add(p)
            callsites.append(
                _make_callsite(
                    callee_name=callee_name,
                    receiver_expr=rec_expr,
                    receiver_bound_type=norm_raw or raw_bound or None,
                    arg_count=arg_count,
                    arg_types=arg_types,
                    line_number=ln,
                    is_conditional=is_cond,
                    conditional_reason=cond_reason,
                    call_kind="member",
                    is_pointer_call=prev == "->",
                    is_macro_expanded=is_macro_exp,
                    is_dependent_unresolved=is_dep_unres,
                    dna=dna,
                    dud=dud,
                    duns=duns,
                )
            )
        elif prev == "::":
            # Walk backward to collect full qualification chain `a::b::c::callee`
            q_parts: list[str] = []
            q_idx = i - 2
            while q_idx >= 0 and tokens[q_idx].kind == "IDENT":
                q_parts.append(tokens[q_idx].val)
                if q_idx - 1 >= 0 and tokens[q_idx - 1].val == "::":
                    q_idx -= 2
                else:
                    break
            scope_qual = "::".join(reversed(q_parts))
            # Check if preceded by `new` keyword -> constructor call
            kw_before = tokens[q_idx - 1].val if q_idx - 1 >= 0 else ""
            is_ctor = kw_before == "new"
            extra_prefilter.add(callee_name)
            for qp in scope_qual.split("::"):
                if qp:
                    extra_prefilter.add(qp)
            callsites.append(
                _make_callsite(
                    callee_name=callee_name,
                    receiver_expr=scope_qual,
                    receiver_bound_type=scope_qual or None,
                    arg_count=arg_count,
                    arg_types=arg_types,
                    line_number=ln,
                    is_conditional=is_cond,
                    conditional_reason=cond_reason,
                    call_kind="constructor" if is_ctor else "qualified_scope",
                    scope_qualifier=scope_qual,
                    is_macro_expanded=is_macro_exp,
                    dna=dna,
                    dud=dud,
                    duns=duns,
                )
            )
        else:
            # Unqualified call: bound function pointer, unbound fn pointer param, `new T()`, or free/method call
            if callee_name in local_fn_ptrs:
                target_fq = local_fn_ptrs[callee_name]
                short_target = target_fq.split("::")[-1]
                extra_prefilter.add(short_target)
                callsites.append(
                    _make_callsite(
                        callee_name=short_target,
                        receiver_expr=callee_name,
                        receiver_bound_type=target_fq,
                        arg_count=arg_count,
                        arg_types=arg_types,
                        line_number=ln,
                        is_conditional=is_cond,
                        conditional_reason=cond_reason,
                        call_kind="fn_ptr",
                        is_pointer_call=True,
                        is_dynamic=True,
                        dynamic_kind="bound_fn_ptr",
                        is_macro_expanded=is_macro_exp,
                        bound_fn_target=target_fq,
                        dna=dna,
                        dud=dud,
                        duns=duns,
                    )
                )
            elif callee_name in fn_ptr_params:
                callsites.append(
                    _make_callsite(
                        callee_name=callee_name,
                        receiver_expr=callee_name,
                        receiver_bound_type=None,
                        arg_count=arg_count,
                        arg_types=arg_types,
                        line_number=ln,
                        is_conditional=is_cond,
                        conditional_reason=cond_reason,
                        call_kind="fn_ptr",
                        is_pointer_call=True,
                        is_dynamic=True,
                        dynamic_kind="unbound_fn_ptr",
                        is_macro_expanded=is_macro_exp,
                        dna=dna,
                        dud=dud,
                        duns=duns,
                    )
                )
            else:
                extra_prefilter.add(callee_name)
                callsites.append(
                    _make_callsite(
                        callee_name=callee_name,
                        receiver_expr="",
                        receiver_bound_type=None,
                        arg_count=arg_count,
                        arg_types=arg_types,
                        line_number=ln,
                        is_conditional=is_cond,
                        conditional_reason=cond_reason,
                        call_kind="unqualified",
                        is_macro_expanded=is_macro_exp,
                        dna=dna,
                        dud=dud,
                        duns=duns,
                    )
                )
        i = call_open_idx + 1

    return callsites, extra_prefilter


def _find_matching_delim_back(tokens: Sequence[Any], close_idx: int, close_v: str, open_v: str) -> int:
    depth = 0
    i = close_idx
    while i >= 0:
        v = tokens[i].val
        if v == close_v:
            depth += 1
        elif v == open_v:
            depth -= 1
            if depth == 0:
                return i
        i -= 1
    return 0


def build_effective_file_scopes(
    file_pre_res: Mapping[str, CppPreprocessResult],
    file_includes: Mapping[str, Sequence[str]],
    stem_to_files: Mapping[str, Sequence[str]],
    file_type_aliases: Mapping[str, Sequence[Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Resolve transitive `#include` namespace aliases and `using` declarations per TU."""
    scopes: dict[str, dict[str, Any]] = {}
    fta = file_type_aliases or {}
    for rel_path, pre in file_pre_res.items():
        seen: set[str] = set()
        queue: list[str] = [rel_path]
        ordered_files: list[str] = []
        while queue:
            cur = queue.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            ordered_files.append(cur)
            for inc in file_includes.get(cur, ()):
                for dep in stem_to_files.get(Path(inc).stem, ()):
                    if dep not in seen:
                        queue.append(dep)

        eff_ns_aliases: dict[str, str] = {}
        eff_using_decls: dict[str, str] = {}
        eff_using_namespaces: list[str] = []
        eff_type_aliases: dict[str, str] = {}
        for rf in ordered_files:
            p = file_pre_res.get(rf)
            if p is not None:
                for al in p.ns_aliases:
                    if al["brace_depth"] <= len([s for s in al["scope_ns"].split("::") if s]):
                        key = f"{al['scope_ns']}::{al['alias']}" if al["scope_ns"] else al["alias"]
                        eff_ns_aliases[al["alias"]] = al["target"]
                        eff_ns_aliases[key] = al["target"]
                for ud in p.using_decls:
                    if ud["brace_depth"] <= len([s for s in ud["scope_ns"].split("::") if s]):
                        key = f"{ud['scope_ns']}::{ud['short_name']}" if ud["scope_ns"] else ud["short_name"]
                        eff_using_decls[key] = ud["target_fqn"]
                        if not ud["scope_ns"]:
                            eff_using_decls[ud["short_name"]] = ud["target_fqn"]
                for uns in p.using_namespaces:
                    if uns["brace_depth"] <= len([s for s in uns["scope_ns"].split("::") if s]):
                        if uns["target_ns"] not in eff_using_namespaces:
                            eff_using_namespaces.append(uns["target_ns"])
            for ta in fta.get(rf, ()):
                al_nm = str(getattr(ta, "alias", "") or "")
                tt_nm = str(getattr(ta, "target_type", "") or "")
                ta_ns = str(getattr(ta, "namespace", "") or "")
                if al_nm and tt_nm:
                    eff_type_aliases[al_nm] = tt_nm
                    if ta_ns:
                        eff_type_aliases[f"{ta_ns}::{al_nm}"] = tt_nm

        scopes[rel_path] = {
            "effective_ns_aliases": eff_ns_aliases,
            "effective_using_decls": eff_using_decls,
            "effective_using_namespaces": eff_using_namespaces,
            "effective_type_aliases": eff_type_aliases,
        }
    return scopes


def _param_type_compatible(declared_type: str, observed_type: str) -> bool:
    """Check lightweight type compatibility between a C++ parameter type and an inferred arg type."""
    if not observed_type or observed_type == "unknown":
        return True
    dec = CppSemanticAdapter._normalize_type(declared_type)
    obs = CppSemanticAdapter._normalize_type(observed_type)
    if not dec or not obs:
        return True
    if dec == obs:
        return True
    dec_low = declared_type.lower()
    obs_low = observed_type.lower()
    if obs_low == "double" and "int" in dec_low and "double" not in dec_low and "float" not in dec_low:
        return False
    if obs_low == "int" and ("double" in dec_low or "float" in dec_low) and "int" not in dec_low:
        return False
    if obs_low == "const char*" and dec_low in ("int", "double", "float", "bool"):
        return False
    if obs_low in ("int", "double", "bool") and ("string" in dec_low or "char*" in dec_low):
        return False
    return True


def _match_overload_signatures(
    sigs: Sequence[tuple[str, str, list[dict[str, Any]]]],
    arg_count: int | None,
    arg_types: Sequence[str],
) -> tuple[bool, float]:
    """Verify whether observed arguments match at least one declared/defined overload."""
    if not sigs:
        return True, 1.0
    # Deduplicate declaration + out-of-line definition signatures by (arity, param types)
    dedup: dict[tuple[tuple[int, int], tuple[str, ...]], list[dict[str, Any]]] = {}
    for _, _, params in sigs:
        is_variadic = any(
            ". . ." in str(p.get("type_str") or "") or "..." in str(p.get("type_str") or "")
            for p in params
        )
        req = len([
            p for p in params
            if not p.get("default_val")
            and ". . ." not in str(p.get("type_str") or "")
            and "..." not in str(p.get("type_str") or "")
        ])
        tot = 10**9 if is_variadic else len(params)
        sig_t = tuple(CppSemanticAdapter._normalize_type(str(p.get("type_str") or "")) for p in params)
        dedup[((req, tot), sig_t)] = params

    if arg_count is None:
        return True, 1.0

    arity_matches = [p for ((req, tot), _), p in dedup.items() if req <= arg_count <= tot]
    if not arity_matches:
        return False, 0.0
    if len(arity_matches) == 1:
        return True, 1.0

    # Disambiguate equal-arity overloads using inferred argument types when available
    type_matches = []
    for params in arity_matches:
        ok = True
        pack_idx = next(
            (i for i, p in enumerate(params) if ". . ." in str(p.get("type_str") or "") or "..." in str(p.get("type_str") or "")),
            len(params),
        )
        for idx, ob_t in enumerate(arg_types):
            if idx >= pack_idx:
                break
            if idx < len(params) and not _param_type_compatible(str(params[idx].get("type_str") or ""), ob_t):
                ok = False
                break
        if ok:
            type_matches.append(params)
    if len(type_matches) == 0:
        return False, 0.0
    # At least one overload of the queried target symbol matches arity & inferred types.
    return True, 1.0


def resolve_cpp_scope_qualifier(
    scope_qual: str,
    fn_ns: str,
    local_ns_aliases: Mapping[str, str],
) -> str:
    """Resolve a possibly aliased scope prefix (`net_v2` -> `telemetry::net`)."""
    if not scope_qual:
        return ""
    parts = scope_qual.split("::")
    head = parts[0]
    scoped_head = f"{fn_ns}::{head}" if fn_ns else head
    target = local_ns_aliases.get(scoped_head) or local_ns_aliases.get(head)
    if target:
        return "::".join([target, *parts[1:]]) if len(parts) > 1 else target
    return scope_qual


def classify_cpp_callsite_target(
    *,
    cs: Mapping[str, Any],
    target_method_sigs: Mapping[str, list[tuple[str, str, list[dict[str, Any]]]]],
    target_free_sigs: list[tuple[str, str, list[dict[str, Any]]]],
    target_types: set[str],
    target_namespaces: set[str],
    target_fqns: set[str],
    class_meta_all: Mapping[str, Mapping[str, Any]],
    is_subtype_fn: Any,
    primary_target_type: str,
    file_namespace: str,
    file_scope: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Decide whether a callsite targets the queried C++ symbol and with what confidence.

    Returns ``{"action": "skip"|"concrete"|"interface"|"bound_fn_ptr"|"unresolved", ...}``.
    """
    cs_meta = cs.get("metadata") or {}
    call_kind = str(cs_meta.get("call_kind") or "")
    callee = str(cs["callee"])
    rec_expr = str(cs["receiver_expr"] or "")
    rec_type = str(cs["receiver_bound_type"] or "")
    rec_clean = _norm_base_type_with_qual(rec_type) or (CppSemanticAdapter._normalize_type(rec_type) or "")
    rec_short = rec_clean.split("::")[-1] if rec_clean else ""
    fn_ns = str(cs_meta.get("fn_namespace") or file_namespace or "")
    fs = file_scope or {}
    base_aliases = fs.get("ns_aliases") or {}
    delta_aliases = cs_meta.get("local_ns_aliases") or {}
    local_aliases = {**base_aliases, **delta_aliases} if delta_aliases else base_aliases
    base_using_decls = fs.get("using_decls") or {}
    delta_using_decls = cs_meta.get("local_using_decls") or {}
    local_using_decls = {**base_using_decls, **delta_using_decls} if delta_using_decls else base_using_decls
    base_using_ns = fs.get("using_namespaces") or ()
    delta_using_ns = cs_meta.get("local_using_namespaces") or ()
    local_using_ns = list(base_using_ns)
    for uns_item in delta_using_ns:
        if uns_item not in local_using_ns:
            local_using_ns.append(uns_item)

    # 1. Bound function pointer call (`op(seed)` / `cb(v)`)
    if cs.get("is_dynamic") and cs_meta.get("dynamic_kind") == "bound_fn_ptr":
        btgt = str(cs_meta.get("bound_fn_target") or "")
        btgt_ns = btgt.rsplit("::", 1)[0] if "::" in btgt else ""
        if btgt in target_fqns or (
            callee == btgt.split("::")[-1]
            and (not btgt_ns or not target_namespaces or btgt_ns in target_namespaces)
        ):
            return {"action": "bound_fn_ptr", "cont_use": btgt_ns or primary_target_type, "confidence": 0.60}
        return {"action": "skip"}

    # 2. Dependent template parameter receiver (`UnknownSink*` / `UnresolvedDevice*`)
    if cs_meta.get("is_dependent_unresolved"):
        return {
            "action": "unresolved",
            "cont_use": primary_target_type,
            "confidence": 0.25,
            "reason": f"Unresolved dependent template receiver `{rec_expr or rec_short}->{callee}`",
        }

    arg_count = cs.get("arg_count")
    arg_types = list(cs.get("arg_types") or ())

    def _resolve_unqualified_class(cand_name: str) -> tuple[str, bool]:
        """Resolve an unqualified class name using caller scope; returns (resolved_name, is_ambiguous)."""
        if not cand_name or "::" in cand_name:
            return cand_name, False
        if cand_name in local_using_decls:
            return local_using_decls[cand_name], False
        resolved_alias = resolve_cpp_scope_qualifier(cand_name, fn_ns, local_aliases)
        if "::" in resolved_alias:
            return resolved_alias, False
        if fn_ns and f"{fn_ns}::{cand_name}" in class_meta_all:
            return f"{fn_ns}::{cand_name}", False
        for uns in local_using_ns:
            cand_uns = f"{uns}::{cand_name}"
            if cand_uns in class_meta_all:
                return cand_uns, False
        fqcns = list((class_meta_all.get(cand_name) or {}).get("_fqcns") or [])
        if len(fqcns) > 1:
            return cand_name, True
        return cand_name, False

    qual_target_types = sorted(tt for tt in target_types if "::" in tt)
    subtype_targets = qual_target_types if qual_target_types else sorted(target_types)

    # Helper to check target class ownership & subtype relation
    def _matches_target_class(cand: str) -> str | None:
        if not cand:
            return None
        c_short = cand.split("::")[-1]
        if "::" in cand:
            if cand in target_types:
                return c_short
            for tt in target_types:
                if tt == cand or ("::" in tt and (tt.endswith(f"::{cand}") or cand.endswith(f"::{tt}"))):
                    return tt.split("::")[-1]
            return None
        fqcns = list((class_meta_all.get(cand) or {}).get("_fqcns") or [])
        if len(fqcns) > 1:
            return None
        if cand in target_types:
            return c_short
        return None

    def _sigs_for_callee(keys: Sequence[str]) -> list[tuple[str, str, list[dict[str, Any]]]]:
        out: list[tuple[str, str, list[dict[str, Any]]]] = []
        seen_ids: set[int] = set()
        for k in keys:
            if not k or k not in target_method_sigs:
                continue
            for entry in target_method_sigs[k]:
                if entry[0] == callee and id(entry) not in seen_ids:
                    seen_ids.add(id(entry))
                    out.append(entry)
        return out

    # 3. Member call (`obj.method(...)`, `ptr->method(...)`)
    if call_kind == "member":
        # Unknown local receiver type whose variable wasn't resolved
        if not rec_clean:
            if not target_method_sigs and target_free_sigs:
                return {"action": "skip"}
            return {"action": "skip"}
        rec_resolved, rec_ambiguous = _resolve_unqualified_class(rec_clean)
        if rec_ambiguous:
            fqcns = list((class_meta_all.get(rec_short) or {}).get("_fqcns") or [])
            if rec_short in target_types or any(
                fq in target_types or any(is_subtype_fn(fq, tt) or is_subtype_fn(tt, fq) for tt in subtype_targets)
                for fq in fqcns
            ):
                return {
                    "action": "unresolved",
                    "cont_use": primary_target_type,
                    "confidence": 0.25,
                    "reason": f"Ambiguous short class receiver `{rec_short}` across multiple namespaces",
                }
            return {"action": "skip"}
        matched_t = _matches_target_class(rec_resolved)
        rec_meta = class_meta_all.get(rec_resolved) or (
            class_meta_all.get(rec_short) if "::" not in rec_resolved else {}
        ) or {}
        rec_is_iface = bool(rec_meta.get("is_interface"))
        if matched_t:
            is_iface = rec_is_iface or bool((class_meta_all.get(matched_t) or {}).get("is_interface"))
            sigs = _sigs_for_callee((rec_resolved, matched_t, rec_short))
            ok_sig, ov_conf = _match_overload_signatures(sigs, arg_count, arg_types)
            if not ok_sig:
                return {"action": "skip"}
            if is_iface:
                return {"action": "interface", "cont_use": matched_t, "iface": rec_short, "confidence": min(0.85, ov_conf)}
            return {"action": "concrete", "cont_use": matched_t, "confidence": ov_conf}
        # Interface/base receiver (`ISink*`) when querying concrete implementation (`FileSink` / `DiskEngine`)
        if rec_is_iface:
            for tt in subtype_targets:
                if is_subtype_fn(tt, rec_resolved):
                    sigs = _sigs_for_callee((tt, rec_short))
                    ok_sig, ov_conf = _match_overload_signatures(sigs, arg_count, arg_types)
                    if ok_sig:
                        return {"action": "interface", "cont_use": tt.split("::")[-1], "iface": rec_short, "confidence": min(0.85, ov_conf)}
        # Concrete subtype receiver (`FileSink*`) when querying target interface (`ISink`)
        for tt in subtype_targets:
            if is_subtype_fn(rec_resolved, tt):
                sigs = _sigs_for_callee((rec_resolved, rec_short, tt))
                ok_sig, ov_conf = _match_overload_signatures(sigs, arg_count, arg_types)
                if ok_sig:
                    return {"action": "concrete", "cont_use": tt.split("::")[-1], "confidence": ov_conf}
        # Member call on an unrelated known class (e.g. `shadow.transform_item()` or `fake->write_block()`)
        return {"action": "skip"}

    # 4. Constructor call (`TypeName w(7)` / `PublicDiskEngine eng(1024)` / `new TypeName(...)`)
    if call_kind == "constructor":
        sq = str(cs_meta.get("scope_qualifier") or rec_expr or "")
        resolved_sq = resolve_cpp_scope_qualifier(sq, fn_ns, local_aliases)
        cand_cls = f"{resolved_sq}" if resolved_sq else callee
        cand_ambig = False
        if not resolved_sq:
            cand_cls, cand_ambig = _resolve_unqualified_class(cand_cls)
        if cand_ambig:
            if callee in target_types:
                return {
                    "action": "unresolved",
                    "cont_use": primary_target_type,
                    "confidence": 0.25,
                    "reason": f"Ambiguous constructor `{callee}` across multiple namespaces",
                }
            return {"action": "skip"}
        matched_t = _matches_target_class(cand_cls) or _matches_target_class(callee if not resolved_sq else "")
        if not matched_t:
            return {"action": "skip"}
        if resolved_sq and not _matches_target_class(resolved_sq) and not any(
            tt.endswith(f"::{callee}") for tt in target_types if "::" in tt
        ):
            return {"action": "skip"}
        sigs = _sigs_for_callee((matched_t, callee))
        if sigs:
            ok_sig, ov_conf = _match_overload_signatures(sigs, arg_count, arg_types)
            if not ok_sig:
                return {"action": "skip"}
            return {"action": "concrete", "cont_use": matched_t, "confidence": ov_conf}
        return {"action": "concrete", "cont_use": matched_t, "confidence": 1.0}

    # 5. Qualified scope call (`ns::sym(...)`, `alias::sym(...)`, `Class::static_m(...)`)
    if call_kind == "qualified_scope":
        sq = str(cs_meta.get("scope_qualifier") or rec_expr or "")
        resolved_sq = resolve_cpp_scope_qualifier(sq, fn_ns, local_aliases)
        # First check `using api::emit_event;` re-export aliases (`resolved_sq::callee` -> `target_fqn`)
        reexport_key = f"{resolved_sq}::{callee}" if resolved_sq else callee
        mapped_fqn = local_using_decls.get(reexport_key)
        if mapped_fqn:
            if mapped_fqn in target_fqns or any(t.endswith(f"::{mapped_fqn}") for t in target_fqns):
                ok_sig, ov_conf = _match_overload_signatures(target_free_sigs, arg_count, arg_types)
                if ok_sig:
                    return {"action": "concrete", "cont_use": mapped_fqn.rsplit("::", 1)[0], "confidence": ov_conf}
            return {"action": "skip"}

        # Check static class method call: `FakeWidget::default_budget()` vs `telemetry::Widget::default_budget()`
        matched_cls = _matches_target_class(resolved_sq)
        if matched_cls and target_method_sigs:
            sigs = _sigs_for_callee((matched_cls, matched_cls.split("::")[-1]))
            ok_sig, ov_conf = _match_overload_signatures(sigs, arg_count, arg_types)
            if ok_sig:
                return {"action": "concrete", "cont_use": matched_cls, "confidence": ov_conf}
            return {"action": "skip"}

        # Check free-function namespace match (`storage::record_metric`, `telemetry::net::send_packet`)
        if target_free_sigs and resolved_sq in target_namespaces:
            ok_sig, ov_conf = _match_overload_signatures(target_free_sigs, arg_count, arg_types)
            if ok_sig:
                return {"action": "concrete", "cont_use": resolved_sq, "confidence": ov_conf}
            return {"action": "skip"}
        if target_free_sigs and fn_ns:
            prefixed_sq = f"{fn_ns}::{resolved_sq}"
            if prefixed_sq in target_namespaces:
                ok_sig, ov_conf = _match_overload_signatures(target_free_sigs, arg_count, arg_types)
                if ok_sig:
                    return {"action": "concrete", "cont_use": prefixed_sq, "confidence": ov_conf}
        return {"action": "skip"}

    # 6. Unqualified call (`callee(...)`) — resolve via caller class, using decls, using namespaces, or enclosing namespace
    caller_cls = str(cs.get("caller_container") or "")
    out_of_line_cls = str(cs_meta.get("out_of_line_class") or "")
    effective_caller_cls = caller_cls or out_of_line_cls
    if effective_caller_cls:
        eff_cls_resolved, eff_cls_ambig = _resolve_unqualified_class(effective_caller_cls)
        if not eff_cls_ambig:
            matched_caller_cls = _matches_target_class(eff_cls_resolved) or (
                next(
                    (tt.split("::")[-1] for tt in subtype_targets if is_subtype_fn(eff_cls_resolved, tt)),
                    None,
                )
            )
            if matched_caller_cls and target_method_sigs:
                sigs = _sigs_for_callee((eff_cls_resolved, matched_caller_cls))
                ok_sig, ov_conf = _match_overload_signatures(sigs, arg_count, arg_types)
                if ok_sig:
                    return {"action": "concrete", "cont_use": matched_caller_cls, "confidence": ov_conf}

    # Check if unqualified call hits an unqualified class method on an unrelated caller's own class
    if effective_caller_cls and effective_caller_cls not in target_types:
        if any(m[0] == callee for m in target_method_sigs.get(effective_caller_cls, ())) or any(
            m == callee for m in class_meta_all.get(effective_caller_cls, {}).get("method_names", ())
        ):
            return {"action": "skip"}

    # Unqualified method call when caller is free function or out-of-line method: check `class_methods` match?
    # Note: out-of-line `FileSink::write_record` calling `emit_event(...)` has `fn_ns = telemetry`!
    if target_free_sigs:
        # a) Explicit `using ns::callee;` in current scope or function body
        scoped_ud = f"{fn_ns}::{callee}" if fn_ns else callee
        ud_target = local_using_decls.get(scoped_ud) or local_using_decls.get(callee)
        if ud_target:
            if ud_target in target_fqns:
                ok_sig, ov_conf = _match_overload_signatures(target_free_sigs, arg_count, arg_types)
                return {"action": "concrete", "cont_use": ud_target.rsplit("::", 1)[0], "confidence": ov_conf} if ok_sig else {"action": "skip"}
            return {"action": "skip"}
        # b) Same namespace or enclosing namespace chain (`telemetry::net` -> checks `telemetry::net`, `telemetry`)
        if fn_ns:
            ns_parts = fn_ns.split("::")
            for end in range(len(ns_parts), 0, -1):
                cand_ns = "::".join(ns_parts[:end])
                if cand_ns in target_namespaces:
                    ok_sig, ov_conf = _match_overload_signatures(target_free_sigs, arg_count, arg_types)
                    return {"action": "concrete", "cont_use": cand_ns, "confidence": ov_conf} if ok_sig else {"action": "skip"}
        # c) Active `using namespace ...;`
        for uns in local_using_ns:
            if uns in target_namespaces:
                ok_sig, ov_conf = _match_overload_signatures(target_free_sigs, arg_count, arg_types)
                return {"action": "concrete", "cont_use": uns, "confidence": ov_conf} if ok_sig else {"action": "skip"}
        # d) Target itself lives in global namespace ("global" or "")
        if "" in target_namespaces or "global" in target_namespaces:
            ok_sig, ov_conf = _match_overload_signatures(target_free_sigs, arg_count, arg_types)
            return {"action": "concrete", "cont_use": "global", "confidence": ov_conf} if ok_sig else {"action": "skip"}

    # Fallback ONLY for legacy callsites lacking `call_kind` metadata (safety net)
    if not call_kind and target_method_sigs and (not target_namespaces or fn_ns in target_namespaces):
        sigs = _sigs_for_callee((primary_target_type,))
        ok_sig, ov_conf = _match_overload_signatures(sigs, arg_count, arg_types)
        if ok_sig and (caller_cls or out_of_line_cls or not rec_expr):
            return {"action": "concrete", "cont_use": primary_target_type, "confidence": ov_conf}

    return {"action": "skip"}
