"""Independent Clang AST JSON call-graph extractor for dev/audit verification.

Used ONLY in benchmark/test ground-truth auditing (zero production runtime dependency).
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any


def _node_line(node: dict[str, Any], default_line: int = 0) -> int:
    loc = node.get("loc") or {}
    if isinstance(loc, dict):
        if "expansionLoc" in loc and isinstance(loc["expansionLoc"], dict) and "line" in loc["expansionLoc"]:
            return int(loc["expansionLoc"]["line"])
        if "line" in loc:
            return int(loc["line"])
    rng = node.get("range") or {}
    if isinstance(rng, dict):
        beg = rng.get("begin") or {}
        if isinstance(beg, dict):
            if "expansionLoc" in beg and isinstance(beg["expansionLoc"], dict) and "line" in beg["expansionLoc"]:
                return int(beg["expansionLoc"]["line"])
            if "line" in beg:
                return int(beg["line"])
    return default_line


def _extract_loc_file(node: dict[str, Any], inherited_file: str) -> str:
    loc = node.get("loc") or {}
    if isinstance(loc, dict):
        if "expansionLoc" in loc and isinstance(loc["expansionLoc"], dict) and "file" in loc["expansionLoc"]:
            return str(loc["expansionLoc"]["file"])
        if "file" in loc:
            return str(loc["file"])
    rng = node.get("range") or {}
    if isinstance(rng, dict):
        beg = rng.get("begin") or {}
        if isinstance(beg, dict):
            if "expansionLoc" in beg and isinstance(beg["expansionLoc"], dict) and "file" in beg["expansionLoc"]:
                return str(beg["expansionLoc"]["file"])
            if "file" in beg:
                return str(beg["file"])
    return inherited_file


def _rel_if_in_corpus(file_str: str, corpus_dir: Path) -> str | None:
    if not file_str:
        return None
    try:
        p = Path(file_str)
        if not p.is_absolute():
            p = (corpus_dir / p).resolve()
        else:
            p = p.resolve()
        return p.relative_to(corpus_dir.resolve()).as_posix()
    except Exception:
        return None


def extract_clang_ast_calls(
    corpus_dir: Path,
    *,
    include_dirs: tuple[str, ...] = ("include",),
    extra_defines: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Run clang++ JSON AST dump across C++ TUs and collect compiler-resolved call relationships."""
    clang = shutil.which("clang++")
    if not clang:
        return {"available": False, "reason": "clang++ not found", "calls": []}

    corpus_resolved = corpus_dir.resolve()
    tu_files = sorted(
        [str(p.relative_to(corpus_resolved)) for p in (corpus_resolved / "src").glob("*.cpp")]
        + [str(p.relative_to(corpus_resolved)) for p in (corpus_resolved / "tests").glob("*.cpp")]
    )
    inc_flags = [f"-I{inc}" for inc in include_dirs if (corpus_resolved / inc).exists()]
    def_flags = [f"-D{d}" for d in extra_defines]

    decl_fqn: dict[str, dict[str, str]] = {}
    calls: list[dict[str, Any]] = []
    errors: list[str] = []

    def _index_decls(node: dict[str, Any], ns_parts: list[str], cur_file: str) -> None:
        node_file = _extract_loc_file(node, cur_file)
        kind = str(node.get("kind") or "")
        next_ns = list(ns_parts)
        if kind == "NamespaceDecl" and node.get("name"):
            next_ns.append(str(node["name"]))
        elif kind in ("CXXRecordDecl", "ClassTemplateDecl") and node.get("name"):
            next_ns.append(str(node["name"]))
        elif kind in ("FunctionDecl", "CXXMethodDecl", "CXXConstructorDecl", "CXXDestructorDecl", "FunctionTemplateDecl"):
            nm = str(node.get("name") or "")
            did = str(node.get("id") or "")
            if nm and did:
                fqn = "::".join([*ns_parts, nm]) if ns_parts else nm
                rel = _rel_if_in_corpus(node_file, corpus_resolved)
                decl_fqn[did] = {
                    "name": nm,
                    "fqn": fqn,
                    "kind": kind,
                    "file": rel or "",
                    "type": str((node.get("type") or {}).get("qualType") or ""),
                }
        for child in node.get("inner", ()):
            if isinstance(child, dict):
                _index_decls(child, next_ns, node_file)

    def _find_callee_ref(call_node: dict[str, Any]) -> tuple[str | None, str | None, str]:
        ckind = str(call_node.get("kind") or "")
        if ckind == "CXXConstructExpr":
            qt = str((call_node.get("type") or {}).get("qualType") or "")
            base = qt.split("<")[0].strip()
            short = base.split("::")[-1]
            cfile = ""
            for dm in decl_fqn.values():
                if dm.get("name") == short and dm.get("kind") == "CXXConstructorDecl" and dm.get("file"):
                    cfile = dm["file"]
                    break
            return base, short, cfile
        inner = call_node.get("inner") or []
        if not inner:
            return None, None, ""
        first = inner[0]
        q: list[dict[str, Any]] = [first] if isinstance(first, dict) else []
        while q:
            cur = q.pop(0)
            k = str(cur.get("kind") or "")
            if k == "MemberExpr":
                rd = cur.get("referencedMemberDecl") or cur.get("referencedDecl") or ""
                rd_id = rd if isinstance(rd, str) else (str(rd.get("id") or "") if isinstance(rd, dict) else "")
                if rd_id and rd_id in decl_fqn:
                    meta = decl_fqn[rd_id]
                    return meta["fqn"], meta["name"], meta.get("file", "")
                nm = str(cur.get("name") or "").lstrip("->.")
                if isinstance(rd, dict) and rd.get("name"):
                    return str(rd["name"]), str(rd["name"]), ""
                return nm or None, nm or None, ""
            if k == "DeclRefExpr":
                rd = cur.get("referencedDecl") or {}
                if isinstance(rd, dict):
                    did = str(rd.get("id") or "")
                    if did in decl_fqn:
                        meta = decl_fqn[did]
                        return meta["fqn"], meta["name"], meta.get("file", "")
                    if rd.get("kind") in ("ParmVarDecl", "VarDecl"):
                        return f"<var:{rd.get('name')}>", str(rd.get("name") or ""), ""
                    if rd.get("name"):
                        return str(rd["name"]), str(rd["name"]), ""
            if k in ("ImplicitCastExpr", "ParenExpr", "MaterializeTemporaryExpr", "CXXBindTemporaryExpr"):
                for c in cur.get("inner", ()):
                    if isinstance(c, dict):
                        q.append(c)
        return None, None, ""

    def _walk_calls(
        node: dict[str, Any],
        tu_rel: str,
        cur_file: str,
        cur_fn_fqn: str | None,
        cur_fn_in_corpus: bool,
        cur_line: int,
        in_template_pattern: bool = False,
        is_direct_callee: bool = False,
    ) -> None:
        node_file = _extract_loc_file(node, cur_file)
        line_now = _node_line(node, cur_line)
        kind = str(node.get("kind") or "")
        next_in_tpl = in_template_pattern or (kind in ("FunctionTemplateDecl", "ClassTemplateDecl"))
        next_fn = cur_fn_fqn
        next_fn_in_corpus = cur_fn_in_corpus
        if kind in ("FunctionDecl", "CXXMethodDecl", "CXXConstructorDecl", "CXXDestructorDecl"):
            has_body = any(isinstance(c, dict) and c.get("kind") == "CompoundStmt" for c in node.get("inner", ()))
            if has_body:
                did = str(node.get("id") or "")
                dmeta = decl_fqn.get(did, {})
                next_fn = dmeta.get("fqn") or str(node.get("name") or cur_fn_fqn)
                next_fn_in_corpus = bool(dmeta.get("file")) and not str(next_fn or "").startswith("std::")
        rel_here = _rel_if_in_corpus(node_file, corpus_resolved)
        if next_fn and next_fn_in_corpus and rel_here == tu_rel:
            if kind in ("CallExpr", "CXXMemberCallExpr", "CXXConstructExpr"):
                callee_fqn, callee_name, callee_file = _find_callee_ref(node)
                if callee_fqn and callee_name and not callee_name.startswith("_") and not callee_fqn.startswith(("std::", "const std::")):
                    calls.append({
                        "tu_file": tu_rel,
                        "caller_fqn": next_fn,
                        "callee_fqn": callee_fqn,
                        "callee_name": callee_name,
                        "callee_file": callee_file,
                        "ast_kind": kind,
                        "line": line_now,
                        "in_template": next_in_tpl,
                    })
            elif kind == "DeclRefExpr" and not is_direct_callee:
                rd = node.get("referencedDecl") or {}
                if isinstance(rd, dict) and rd.get("kind") == "FunctionDecl":
                    did = str(rd.get("id") or "")
                    if did in decl_fqn and decl_fqn[did]["file"]:
                        meta = decl_fqn[did]
                        calls.append({
                            "tu_file": tu_rel,
                            "caller_fqn": next_fn,
                            "callee_fqn": meta["fqn"],
                            "callee_name": meta["name"],
                            "callee_file": meta.get("file", ""),
                            "ast_kind": "FunctionDeclRef",
                            "line": line_now,
                            "in_template": next_in_tpl,
                        })
        for idx, child in enumerate(node.get("inner", ())):
            if isinstance(child, dict):
                child_is_callee = (
                    (kind in ("CallExpr", "CXXMemberCallExpr") and idx == 0)
                    or (is_direct_callee and kind in ("ImplicitCastExpr", "ParenExpr", "MaterializeTemporaryExpr", "CXXBindTemporaryExpr"))
                )
                _walk_calls(child, tu_rel, node_file, next_fn, next_fn_in_corpus, line_now, next_in_tpl, child_is_callee)

    for tu in tu_files:
        proc = subprocess.run(
            [clang, "-std=c++17", "-Xclang", "-ast-dump=json", "-fsyntax-only", *inc_flags, *def_flags, tu],
            cwd=str(corpus_resolved),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            errors.append(f"{tu}: exit={proc.returncode} {proc.stderr[:200]}")
            continue
        ast = json.loads(proc.stdout)
        _index_decls(ast, [], str(corpus_resolved / tu))
        _walk_calls(ast, tu, str(corpus_resolved / tu), None, False, 0, False)

    return {
        "available": True,
        "compiler": clang,
        "tu_count": len(tu_files),
        "errors": errors,
        "calls": calls,
    }

