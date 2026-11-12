"""Optional, default-off SCIP/compiler-evidence reconciliation for UnifiedImpactEngine (Stage H2 PoC).

Controlled strictly by ``PI_LITE_SCIP_ENABLED=1`` (default off: ``0``).
Reuses the certified ``scip_codec``, ``scip_importer``, and ``scip_reconciler`` stack
without creating a duplicate SCIP decoder or graph store.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from ..models import (
    ConfidenceTier,
    EdgeRelationship,
    ImpactSeverity,
    ImpactWarning,
    ResolutionEvidence,
    UnifiedImpactQuery,
    UnifiedImpactReport,
)

CLANG18_BRIDGE_PROVIDER = "pi-lite-clang18-ast-bridge"
SCIP_CLANG_PROVIDER = "scip-clang"
SCIP_TS_PROVIDER = "scip-typescript"
DEFAULT_SCIP_DB_REL = ".pi_lite/scip_bridge.db"
DEFAULT_SCIP_TS_DB_REL = ".pi_lite/scip_ts_bridge.db"
_SCIP_DISAMBIG_RE = re.compile(r"\([0-9a-fA-F]+\)\.?$")

# File-extension sets for per-language dispatch
_CPP_EXTENSIONS = frozenset({".cpp", ".cc", ".cxx", ".c", ".hpp", ".hh", ".h", ".hxx"})
_TS_EXTENSIONS = frozenset({".ts", ".tsx", ".mts", ".cts"})

# Default isolated npm prefix for scip-typescript (never touches system/global npm)
_SCIP_TS_NPM_PREFIX = Path.home() / ".local" / "npm-scip-ts"


def is_scip_evidence_enabled() -> bool:
    """Return True only when explicit opt-in ``PI_LITE_SCIP_ENABLED`` is enabled."""
    return os.environ.get("PI_LITE_SCIP_ENABLED", "0").strip().lower() in ("1", "true", "yes")


def compute_build_config_fingerprint(
    workspace_root: Path | str,
    *,
    compdb_path: Path | str | None = None,
    compiler_version: str = "",
    extra_defines: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Compute a deterministic fingerprint of semantic C/C++ build configuration inputs."""
    root = Path(workspace_root).resolve()
    cc_path = Path(compdb_path).resolve() if compdb_path else (root / "compile_commands.json")
    try:
        compdb_rel = cc_path.relative_to(root).as_posix()
    except ValueError:
        compdb_rel = str(cc_path)

    compdb_present = cc_path.is_file()
    compdb_sha256 = ""
    norm_entries: list[dict[str, Any]] = []
    if compdb_present:
        raw_bytes = cc_path.read_bytes()
        compdb_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        try:
            parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            if isinstance(parsed, list):
                for ent in parsed:
                    if not isinstance(ent, dict):
                        continue
                    raw_args = ent.get("arguments")
                    if isinstance(raw_args, list):
                        tokens = [str(a) for a in raw_args]
                    elif isinstance(ent.get("command"), str):
                        tokens = shlex.split(ent["command"])
                    else:
                        tokens = []
                    norm_entries.append({
                        "file": _normalize_rel(str(ent.get("file", "")), root),
                        "directory": _normalize_rel(str(ent.get("directory", "")), root),
                        "arguments": tokens,
                    })
                norm_entries.sort(key=lambda e: (e["file"], e["directory"], tuple(e["arguments"])))
        except Exception:
            norm_entries = []

    eff_compiler_ver = os.environ.get("PI_LITE_COMPILER_VERSION_OVERRIDE") or str(compiler_version or "")
    norm_defines = sorted({str(d) for d in extra_defines if d})
    payload = {
        "compdb_present": compdb_present,
        "compdb_rel_path": compdb_rel,
        "compdb_sha256": compdb_sha256,
        "compiler_version": eff_compiler_ver,
        "extra_defines": norm_defines,
        "entries": norm_entries,
    }
    cfg_sha256 = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "build_config_sha256": cfg_sha256,
        "compdb_present": compdb_present,
        "compdb_rel_path": compdb_rel,
        "compdb_sha256": compdb_sha256,
        "compiler_version": eff_compiler_ver,
        "extra_defines": norm_defines,
        "tu_count": len(norm_entries),
    }


def _normalize_rel(path: str, workspace_root: Path) -> str:
    p = Path(path)
    if p.is_absolute():
        try:
            return p.resolve().relative_to(workspace_root.resolve()).as_posix()
        except ValueError:
            return p.as_posix()
    return path.replace("\\", "/").lstrip("./")


def _extract_loc(node: dict[str, Any], default_line: int = 1) -> tuple[int, int, str | None, int]:
    for key in ("loc",):
        loc = node.get(key) or {}
        if isinstance(loc, dict):
            exp = loc.get("expansionLoc")
            if isinstance(exp, dict) and ("line" in exp or "col" in exp):
                return int(exp.get("line") or default_line), int(exp.get("col") or 1), exp.get("file"), int(exp.get("tokLen") or 0)
            if "line" in loc or "col" in loc:
                return int(loc.get("line") or default_line), int(loc.get("col") or 1), loc.get("file"), int(loc.get("tokLen") or 0)
    rb = (node.get("range") or {}).get("begin") or {}
    if isinstance(rb, dict):
        exp = rb.get("expansionLoc")
        if isinstance(exp, dict) and ("line" in exp or "col" in exp):
            return int(exp.get("line") or default_line), int(exp.get("col") or 1), exp.get("file"), int(exp.get("tokLen") or 0)
        if "line" in rb or "col" in rb:
            return int(rb.get("line") or default_line), int(rb.get("col") or 1), rb.get("file"), int(rb.get("tokLen") or 0)
    return default_line, 1, None, 0


def _collect_clang_ast_facts(
    node: Any,
    *,
    workspace_root: Path,
    current_rel: str,
    scope_stack: tuple[str, ...],
    enclosing_fn: str | None,
    defs: dict[str, tuple[str, int, int, str]],
    decl_id_to_qual: dict[str, str],
    occs_by_file: dict[str, list[Any]],
    state: dict[str, int],
    in_call_callee: bool = False,
) -> None:
    if not isinstance(node, dict):
        return

    from ...semantic_index.scip_codec import ScipOccurrence, ScipRange, ScipSymbolRole

    kind = node.get("kind", "")
    loc_line, loc_col, loc_file, tok_len = _extract_loc(node, state["line"])
    state["line"] = loc_line
    if loc_file:
        norm = _normalize_rel(loc_file, workspace_root)
        if norm.startswith("/") or norm.startswith("usr/") or norm.startswith(".."):
            return
        current_rel = norm

    # Track namespace / class / struct / function scopes
    if kind == "NamespaceDecl":
        name = node.get("name") or ""
        new_scope = scope_stack + ((name,) if name else ())
        for ch in node.get("inner") or ():
            _collect_clang_ast_facts(
                ch,
                workspace_root=workspace_root,
                current_rel=current_rel,
                scope_stack=new_scope,
                enclosing_fn=enclosing_fn,
                defs=defs,
                decl_id_to_qual=decl_id_to_qual,
                occs_by_file=occs_by_file,
                state=state,
            )
        return

    if kind in ("CXXRecordDecl", "ClassTemplateSpecializationDecl"):
        name = node.get("name") or ""
        new_scope = scope_stack + ((name,) if name else ())
        for ch in node.get("inner") or ():
            _collect_clang_ast_facts(
                ch,
                workspace_root=workspace_root,
                current_rel=current_rel,
                scope_stack=new_scope,
                enclosing_fn=enclosing_fn,
                defs=defs,
                decl_id_to_qual=decl_id_to_qual,
                occs_by_file=occs_by_file,
                state=state,
            )
        return

    if kind in ("FunctionDecl", "CXXMethodDecl", "FunctionTemplateDecl"):
        if node.get("isImplicit"):
            return
        name = node.get("name") or ""
        qual = "::".join((*scope_stack, name)) if name else ""
        if qual and node.get("id"):
            decl_id_to_qual[str(node["id"])] = qual
        r_end = ((node.get("range") or {}).get("end") or {})
        end_line = int(r_end.get("line") or loc_line)
        if qual and not current_rel.startswith("/") and not current_rel.startswith("usr/"):
            scip_sym = f"cxx . local {qual.replace('::', '/')}()."
            defs.setdefault(scip_sym, (current_rel, max(0, loc_line - 1), max(0, loc_col - 1), qual))
            occs_by_file.setdefault(current_rel, []).append(
                ScipOccurrence(
                    range=ScipRange(
                        start_line=max(0, loc_line - 1),
                        start_char=max(0, loc_col - 1),
                        end_line=max(0, loc_line - 1),
                        end_char=max(0, loc_col - 1) + max(1, len(name)),
                    ),
                    symbol=scip_sym,
                    symbol_roles=int(ScipSymbolRole.DEFINITION),
                    enclosing_range=ScipRange(
                        start_line=max(0, loc_line - 1),
                        start_char=0,
                        end_line=max(0, end_line - 1),
                        end_char=120,
                    ),
                )
            )
        next_fn = qual or enclosing_fn
        for ch in node.get("inner") or ():
            _collect_clang_ast_facts(
                ch,
                workspace_root=workspace_root,
                current_rel=current_rel,
                scope_stack=scope_stack,
                enclosing_fn=next_fn,
                defs=defs,
                decl_id_to_qual=decl_id_to_qual,
                occs_by_file=occs_by_file,
                state=state,
            )
        return

    if kind in ("CallExpr", "CXXMemberCallExpr"):
        inner = node.get("inner") or []
        if inner:
            # First child is the callee expression
            _collect_clang_ast_facts(
                inner[0],
                workspace_root=workspace_root,
                current_rel=current_rel,
                scope_stack=scope_stack,
                enclosing_fn=enclosing_fn,
                defs=defs,
                decl_id_to_qual=decl_id_to_qual,
                occs_by_file=occs_by_file,
                state=state,
                in_call_callee=True,
            )
            for arg in inner[1:]:
                _collect_clang_ast_facts(
                    arg,
                    workspace_root=workspace_root,
                    current_rel=current_rel,
                    scope_stack=scope_stack,
                    enclosing_fn=enclosing_fn,
                    defs=defs,
                    decl_id_to_qual=decl_id_to_qual,
                    occs_by_file=occs_by_file,
                state=state,
                    in_call_callee=False,
                )
        return

    if kind in ("MemberExpr", "DeclRefExpr", "UnresolvedLookupExpr"):
        ref_decl = node.get("referencedDecl") or {}
        ref_name = ref_decl.get("name") or node.get("name") or ""
        if kind == "MemberExpr" and ref_name.startswith("."):
            ref_name = ref_name.lstrip(".")
        ref_id = str(ref_decl.get("id") or "")
        qual_name = decl_id_to_qual.get(ref_id) or ref_decl.get("qualifiedName") or ""
        if not qual_name and ref_name:
            inner = node.get("inner") or []
            base_type = ""
            if kind == "MemberExpr" and inner:
                base_qt = ((inner[0].get("type") or {}).get("qualType")) or ""
                base_type = base_qt.replace("const ", "").replace("&", "").replace("*", "").strip()
            if base_type and "::" in base_type:
                qual_name = f"{base_type}::{ref_name}"
            else:
                qual_name = ref_name
        if qual_name and not current_rel.startswith("/") and not current_rel.startswith("usr/"):
            scip_sym = f"cxx . local {qual_name.replace('::', '/')}()."
            re_node = (node.get("range") or {}).get("end") or {}
            end_line_0 = max(0, int(re_node.get("line") or loc_line) - 1)
            end_col_0 = int(re_node.get("col") or loc_col) - 1 + int(re_node.get("tokLen") or len(ref_name or qual_name))
            start_line_0 = max(0, loc_line - 1)
            start_col_0 = max(0, loc_col - 1)
            if end_line_0 != start_line_0 or end_col_0 <= start_col_0:
                end_line_0 = start_line_0
                end_col_0 = start_col_0 + (tok_len if tok_len > 0 else max(1, len(ref_name or qual_name)))
            occs_by_file.setdefault(current_rel, []).append(
                ScipOccurrence(
                    range=ScipRange(
                        start_line=start_line_0,
                        start_char=start_col_0,
                        end_line=end_line_0,
                        end_char=end_col_0,
                    ),
                    symbol=scip_sym,
                    symbol_roles=0,
                    syntax_kind=0,
                )
            )

    for ch in node.get("inner") or ():
        _collect_clang_ast_facts(
            ch,
            workspace_root=workspace_root,
            current_rel=current_rel,
            scope_stack=scope_stack,
            enclosing_fn=enclosing_fn,
            defs=defs,
            decl_id_to_qual=decl_id_to_qual,
            occs_by_file=occs_by_file,
            state=state,
            in_call_callee=in_call_callee and kind in ("ImplicitCastExpr", "ParenExpr", "ExprWithCleanups"),
        )


def build_clang18_scip_db(
    workspace_root: Path | str,
    *,
    db_path: Path | str | None = None,
    extra_defines: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Run local Clang 18 AST dump into ``scip_codec`` and import into ``ScipBridgeStore``.

    Note: Explicitly tags metadata as ``pi-lite-clang18-ast-bridge`` (not ``scip-clang``).
    Returns status metadata; never raises on missing ``clang++`` or compilation failure.
    """
    from ...semantic_index.fingerprint import capture_source_snapshot
    from ...semantic_index.scip_codec import (
        ScipDocument,
        ScipIndex,
        ScipMetadata,
        ScipOccurrence,
        ScipRange,
        ScipSymbolInformation,
        ScipSymbolRole,
        encode_scip_index,
    )
    from ...semantic_index.scip_importer import ScipBridgeStore, ScipBundleImporter

    t0 = time.perf_counter()
    root = Path(workspace_root).resolve()
    clangxx = shutil.which("clang++")
    if not clangxx:
        return {"status": "MISSING_TOOLCHAIN", "reason": "clang++ not found on PATH"}

    cc_file = root / "compile_commands.json"
    tu_commands: list[tuple[Path, list[str]]] = []
    if cc_file.is_file():
        try:
            entries = json.loads(cc_file.read_text(encoding="utf-8"))
            for ent in entries:
                f_path = Path(ent.get("file", ""))
                if not f_path.is_absolute():
                    f_path = (root / f_path).resolve()
                raw_args = list(ent.get("arguments") or [])
                if raw_args and not raw_args[0].startswith("-"):
                    raw_args = raw_args[1:]
                args = [
                    a for a in raw_args
                    if a != "-c" and not a.endswith((".cpp", ".cc", ".cxx", ".c"))
                ]
                tu_commands.append((f_path, args))
        except Exception as err:
            return {"status": "INVALID_COMPILE_DB", "reason": str(err)}
    else:
        inc_dir = root / "include"
        base_flags = ["-std=c++17"]
        if inc_dir.is_dir():
            base_flags.extend(["-I", str(inc_dir)])
        for d in extra_defines:
            base_flags.extend(["-D", d])
        for cpp_file in sorted(root.rglob("*.cpp")):
            tu_commands.append((cpp_file, list(base_flags)))

    if not tu_commands:
        return {"status": "NO_CPP_TRANSLATION_UNITS", "reason": "No C++ files found"}

    snap = capture_source_snapshot(root, allow_non_git_walk=True)
    defs: dict[str, tuple[str, int, int, str]] = {}
    decl_id_to_qual: dict[str, str] = {}
    occs_by_file: dict[str, list[ScipOccurrence]] = {}
    clang_subprocess_ms = 0.0

    for tu_path, flags in tu_commands:
        rel_tu = _normalize_rel(str(tu_path), root)
        cmd = [clangxx, *flags, "-fsyntax-only", "-Xclang", "-ast-dump=json", str(tu_path)]
        t_c0 = time.perf_counter()
        proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=30)
        clang_subprocess_ms += (time.perf_counter() - t_c0) * 1000.0
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"status": "CLANG_AST_FAILED", "reason": proc.stderr.strip()[:300]}
        ast_root = json.loads(proc.stdout)
        _collect_clang_ast_facts(
            ast_root,
            workspace_root=root,
            current_rel=rel_tu,
            scope_stack=(),
            enclosing_fn=None,
            defs=defs,
            decl_id_to_qual=decl_id_to_qual,
            occs_by_file=occs_by_file,
            state={"line": 1},
        )

    import resource
    clang_peak_rss_mb = round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0, 2)
    t_imp0 = time.perf_counter()

    docs: list[ScipDocument] = []
    all_files = sorted(set(occs_by_file.keys()))
    for rel in all_files:
        file_syms: list[ScipSymbolInformation] = []
        for sym, (d_rel, _, _, qual) in defs.items():
            if d_rel == rel:
                file_syms.append(ScipSymbolInformation(symbol=sym, display_name=qual, kind=17))
        doc_text = (root / rel).read_text(encoding="utf-8") if (root / rel).is_file() else ""
        docs.append(
            ScipDocument(
                relative_path=rel,
                language="cpp",
                occurrences=tuple(occs_by_file.get(rel, [])),
                symbols=tuple(file_syms),
                text=doc_text,
                has_text=bool(doc_text),
            )
        )

    idx = ScipIndex(
        metadata=ScipMetadata(
            version=0,
            tool_name=CLANG18_BRIDGE_PROVIDER,
            tool_version="18.1.3",
            project_root=root.as_uri(),
        ),
        documents=tuple(docs),
    )
    build_cfg = compute_build_config_fingerprint(
        root,
        compdb_path=cc_file if cc_file.is_file() else None,
        compiler_version="18.1.3",
        extra_defines=extra_defines,
    )
    scip_bytes = encode_scip_index(idx)
    target_db = Path(db_path) if db_path else (root / DEFAULT_SCIP_DB_REL)
    store = ScipBridgeStore(target_db)
    importer = ScipBundleImporter(store)
    imp = importer.import_scip_bytes(
        root,
        scip_bytes,
        expected_snapshot=snap,
        require_complete_provenance=True,
        require_project_root=True,
        require_authoritative_source=True,
        build_config_metadata=build_cfg,
    )
    return {
        "status": "OK",
        "provider": CLANG18_BRIDGE_PROVIDER,
        "db_path": str(target_db),
        "build_config_sha256": build_cfg["build_config_sha256"],
        "tu_count": len(tu_commands),
        "definitions": len(defs),
        "occurrences_imported": getattr(imp, "occurrences_count", 0),
        "clang_subprocess_ms": round(clang_subprocess_ms, 2),
        "clang_peak_rss_mb": clang_peak_rss_mb,
        "scip_encode_import_ms": round((time.perf_counter() - t_imp0) * 1000.0, 2),
        "build_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _find_scip_clang() -> str | None:
    found = shutil.which("scip-clang")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "scip-clang"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def build_scip_clang_db(
    workspace_root: Path | str,
    *,
    compdb_path: Path | str | None = None,
    db_path: Path | str | None = None,
    jobs: int = 4,
) -> dict[str, Any]:
    """Run genuine ``scip-clang`` against a ``compile_commands.json`` and import into ``ScipBridgeStore``.

    Reuses ``ScipBundleImporter`` and ``ScipBridgeStore`` without creating a second SCIP stack.
    Returns status metadata; never raises on missing binary or indexer failure.
    """
    import resource
    from ...semantic_index.fingerprint import capture_source_snapshot
    from ...semantic_index.scip_importer import ScipBridgeStore, ScipBundleImporter

    t0 = time.perf_counter()
    root = Path(workspace_root).resolve()
    scip_clang_bin = _find_scip_clang()
    if not scip_clang_bin:
        return {"status": "MISSING_TOOLCHAIN", "reason": "scip-clang not found on PATH or ~/.local/bin"}

    cc_file = Path(compdb_path).resolve() if compdb_path else (root / "compile_commands.json")
    if not cc_file.is_file():
        return {"status": "MISSING_COMPILE_DB", "reason": f"compile_commands.json not found at {cc_file}"}

    snap = capture_source_snapshot(root, allow_non_git_walk=True)
    target_db = Path(db_path) if db_path else (root / DEFAULT_SCIP_DB_REL)

    with tempfile.TemporaryDirectory() as td:
        out_scip = Path(td) / "index.scip"
        cmd = [
            scip_clang_bin,
            f"--compdb-path={cc_file}",
            f"--index-output-path={out_scip}",
            f"--jobs={max(1, int(jobs))}",
            "--no-progress-report",
        ]
        t_c0 = time.perf_counter()
        proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=180)
        scip_clang_ms = (time.perf_counter() - t_c0) * 1000.0
        peak_rss_mb = round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0, 2)
        if proc.returncode != 0 or not out_scip.is_file():
            return {
                "status": "SCIP_CLANG_FAILED",
                "reason": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:400],
                "scip_clang_ms": round(scip_clang_ms, 2),
            }
        scip_bytes = out_scip.read_bytes()

    build_cfg = compute_build_config_fingerprint(
        root,
        compdb_path=cc_file,
        compiler_version="0.4.1",
    )
    t_imp0 = time.perf_counter()
    store = ScipBridgeStore(target_db)
    importer = ScipBundleImporter(store)
    imp = importer.import_scip_bytes(
        root,
        scip_bytes,
        expected_snapshot=snap,
        require_complete_provenance=False,
        require_project_root=True,
        require_authoritative_source=True,
        build_config_metadata=build_cfg,
    )
    scip_import_ms = (time.perf_counter() - t_imp0) * 1000.0
    return {
        "status": "OK",
        "provider": getattr(imp, "provider_name", SCIP_CLANG_PROVIDER),
        "provider_version": getattr(imp, "provider_version", ""),
        "provenance_completeness": getattr(imp, "provenance_completeness", ""),
        "db_path": str(target_db),
        "build_config_sha256": build_cfg["build_config_sha256"],
        "scip_bytes": len(scip_bytes),
        "indexed_docs_count": getattr(imp, "indexed_docs_count", 0),
        "symbols_count": getattr(imp, "symbols_count", 0),
        "occurrences_imported": getattr(imp, "occurrences_count", 0),
        "edges_imported": getattr(imp, "edges_count", 0),
        "scip_clang_ms": round(scip_clang_ms, 2),
        "scip_import_ms": round(scip_import_ms, 2),
        "peak_rss_mb": peak_rss_mb,
        "build_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def compute_ts_build_config_fingerprint(
    workspace_root: Path | str,
    *,
    tsconfig_path: Path | str | None = None,
    ts_version: str = "",
) -> dict[str, Any]:
    """Compute a deterministic fingerprint of TypeScript build configuration inputs.

    Hashes ``tsconfig.json`` (and any referenced ``extends`` chain, up to depth 8),
    the resolved ``ts_version``, and ``package.json`` (if present) so that changes
    to compiler options, path aliases, or the TypeScript package version invalidate
    previously built SCIP indexes.
    """
    root = Path(workspace_root).resolve()
    tc_path = Path(tsconfig_path).resolve() if tsconfig_path else (root / "tsconfig.json")
    try:
        tsconfig_rel = tc_path.relative_to(root).as_posix()
    except ValueError:
        tsconfig_rel = str(tc_path)

    tsconfig_present = tc_path.is_file()
    tsconfig_sha256 = ""
    extends_chain: list[str] = []

    if tsconfig_present:
        tsconfig_sha256 = hashlib.sha256(tc_path.read_bytes()).hexdigest()
        # Walk extends chain (up to depth 8) to include inherited config hashes
        seen_tsc: set[str] = {str(tc_path)}
        queue = [tc_path]
        depth = 0
        while queue and depth < 8:
            cur = queue.pop(0)
            depth += 1
            try:
                raw = json.loads(cur.read_bytes().decode("utf-8", errors="replace"))
                extends_val = raw.get("extends")
                if isinstance(extends_val, str):
                    ext_path = (cur.parent / extends_val).resolve()
                    if str(ext_path) not in seen_tsc and ext_path.is_file():
                        seen_tsc.add(str(ext_path))
                        extends_chain.append(hashlib.sha256(ext_path.read_bytes()).hexdigest())
                        queue.append(ext_path)
            except Exception:
                pass

    # Include package.json and lockfiles (package-lock.json, pnpm-lock.yaml, yarn.lock)
    pkg_sha256 = ""
    lockfile_sha256 = ""
    lockfile_name = ""
    pkg_path = root / "package.json"
    if pkg_path.is_file():
        pkg_sha256 = hashlib.sha256(pkg_path.read_bytes()).hexdigest()

    for lock_cand in ("package-lock.json", "pnpm-lock.yaml", "yarn.lock"):
        lp = root / lock_cand
        if lp.is_file():
            lockfile_sha256 = hashlib.sha256(lp.read_bytes()).hexdigest()
            lockfile_name = lock_cand
            break

    # Conservative check: detect project references or custom paths that require monorepo resolution
    has_unsupported_project_references = False
    if tsconfig_present:
        try:
            raw_tc = json.loads(tc_path.read_bytes().decode("utf-8", errors="replace"))
            if isinstance(raw_tc, dict) and bool(raw_tc.get("references")):
                has_unsupported_project_references = True
        except Exception:
            pass

    eff_ts_version = os.environ.get("PI_LITE_TS_VERSION_OVERRIDE") or str(ts_version or "")
    payload = {
        "tsconfig_rel_path": tsconfig_rel,
        "tsconfig_present": tsconfig_present,
        "tsconfig_sha256": tsconfig_sha256,
        "extends_chain_sha256s": extends_chain,
        "pkg_sha256": pkg_sha256,
        "lockfile_name": lockfile_name,
        "lockfile_sha256": lockfile_sha256,
        "has_project_references": has_unsupported_project_references,
        "ts_version": eff_ts_version,
    }
    cfg_sha256 = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "build_config_sha256": cfg_sha256,
        "tsconfig_rel_path": tsconfig_rel,
        "tsconfig_present": tsconfig_present,
        "tsconfig_sha256": tsconfig_sha256,
        "extends_chain_sha256s": extends_chain,
        "pkg_sha256": pkg_sha256,
        "lockfile_name": lockfile_name,
        "lockfile_sha256": lockfile_sha256,
        "has_project_references": has_unsupported_project_references,
        "ts_version": eff_ts_version,
        "config_type": "typescript",
    }


def _find_scip_typescript() -> str | None:
    """Locate the ``scip-typescript`` binary.

    Search order:
    1. ``PI_LITE_SCIP_TS_BIN`` env-var override (for CI / hermetic test envs).
    2. Isolated npm prefix ``~/.local/npm-scip-ts/node_modules/.bin/scip-typescript``.
    3. ``PATH`` (system/user global install, last resort).
    """
    override = os.environ.get("PI_LITE_SCIP_TS_BIN", "").strip()
    if override and Path(override).is_file() and os.access(override, os.X_OK):
        return override
    isolated = _SCIP_TS_NPM_PREFIX / "node_modules" / ".bin" / "scip-typescript"
    if isolated.is_file() and os.access(isolated, os.X_OK):
        return str(isolated)
    found = shutil.which("scip-typescript")
    return found if found else None


def build_scip_typescript_db(
    workspace_root: Path | str,
    *,
    tsconfig_path: Path | str | None = None,
    db_path: Path | str | None = None,
    ts_version: str = "0.6.2",
) -> dict[str, Any]:
    """Run ``scip-typescript index`` and import the result into a ``ScipBridgeStore``.

    Uses the isolated ``~/.local/npm-scip-ts`` prefix by default; never touches the
    shared global npm environment.  Reuses ``ScipBundleImporter`` and ``ScipBridgeStore``
    without creating a second SCIP stack.

    CLI syntax (verified against scip-typescript 0.6.2)::

        scip-typescript index --cwd <workspace_root> --output <out.scip> --no-progress-bar

    Returns status metadata; never raises on missing binary or indexer failure.
    """
    import resource as _resource
    from ...semantic_index.fingerprint import capture_source_snapshot
    from ...semantic_index.scip_importer import ScipBridgeStore, ScipBundleImporter

    t0 = time.perf_counter()
    root = Path(workspace_root).resolve()
    scip_ts_bin = _find_scip_typescript()
    if not scip_ts_bin:
        return {
            "status": "MISSING_TOOLCHAIN",
            "reason": "scip-typescript not found. Install via: npm install --prefix ~/.local/npm-scip-ts @sourcegraph/scip-typescript@0.6.2",
        }

    tc_file = Path(tsconfig_path).resolve() if tsconfig_path else (root / "tsconfig.json")
    if not tc_file.is_file():
        return {"status": "MISSING_TSCONFIG", "reason": f"tsconfig.json not found at {tc_file}"}

    snap = capture_source_snapshot(root, allow_non_git_walk=True)
    target_db = Path(db_path) if db_path else (root / DEFAULT_SCIP_TS_DB_REL)
    target_db.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        out_scip = Path(td) / "index.scip"
        cmd = [
            scip_ts_bin,
            "index",
            "--cwd", str(root),
            "--output", str(out_scip),
            "--no-progress-bar",
        ]
        t_c0 = time.perf_counter()
        proc = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=300)
        scip_ts_ms = (time.perf_counter() - t_c0) * 1000.0
        peak_rss_mb = round(_resource.getrusage(_resource.RUSAGE_CHILDREN).ru_maxrss / 1024.0, 2)
        if proc.returncode != 0 or not out_scip.is_file():
            return {
                "status": "SCIP_TS_FAILED",
                "reason": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:400],
                "scip_ts_ms": round(scip_ts_ms, 2),
            }
        scip_bytes = out_scip.read_bytes()

    build_cfg = compute_ts_build_config_fingerprint(
        root,
        tsconfig_path=tc_file,
        ts_version=ts_version,
    )
    t_imp0 = time.perf_counter()
    store = ScipBridgeStore(target_db)
    importer = ScipBundleImporter(store)
    imp = importer.import_scip_bytes(
        root,
        scip_bytes,
        expected_snapshot=snap,
        require_complete_provenance=False,
        require_project_root=True,
        require_authoritative_source=True,
        build_config_metadata=build_cfg,
    )
    scip_import_ms = (time.perf_counter() - t_imp0) * 1000.0
    return {
        "status": "OK",
        "provider": SCIP_TS_PROVIDER,
        "provider_version": ts_version,
        "provenance_completeness": getattr(imp, "provenance_completeness", ""),
        "db_path": str(target_db),
        "build_config_sha256": build_cfg["build_config_sha256"],
        "tsconfig_sha256": build_cfg["tsconfig_sha256"],
        "scip_bytes": len(scip_bytes),
        "indexed_docs_count": getattr(imp, "indexed_docs_count", 0),
        "symbols_count": getattr(imp, "symbols_count", 0),
        "occurrences_imported": getattr(imp, "occurrences_count", 0),
        "edges_imported": getattr(imp, "edges_count", 0),
        "scip_ts_ms": round(scip_ts_ms, 2),
        "scip_import_ms": round(scip_import_ms, 2),
        "peak_rss_mb": peak_rss_mb,
        "build_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _symbol_leaf(sym: str) -> str:
    if sym.startswith("file:"):
        return ""
    clean = sym.replace("().", "").replace("`", "").strip()
    clean = _SCIP_DISAMBIG_RE.sub("", clean).rstrip(".")
    if " " in clean:
        clean = clean.split()[-1]
    if "::" in clean:
        clean = clean.split("::")[-1]
    if "#" in clean:
        clean = clean.rstrip("#")
        if "#" in clean:
            clean = clean.split("#")[-1]
    if "/" in clean:
        clean = clean.split("/")[-1]
    return clean.split(".")[-1]


def _query_language(query: UnifiedImpactQuery) -> str:
    """Infer primary language from query files: 'typescript', 'cpp', or 'unknown'."""
    ts_count = sum(1 for f in (query.files or []) if Path(f).suffix in _TS_EXTENSIONS)
    cpp_count = sum(1 for f in (query.files or []) if Path(f).suffix in _CPP_EXTENSIONS)
    if ts_count > 0 and ts_count >= cpp_count:
        return "typescript"
    if cpp_count > 0:
        return "cpp"
    return "unknown"


def apply_scip_evidence(report: UnifiedImpactReport, query: UnifiedImpactQuery) -> None:
    """Reconcile ``UnifiedImpactReport`` against the SCIP bridge DB in-place (fail-closed).

    Language dispatch:
    - TypeScript/TSX queries → ``DEFAULT_SCIP_TS_DB_REL`` (``.pi_lite/scip_ts_bridge.db``),
      freshness via ``compute_ts_build_config_fingerprint``.
    - C/C++ queries → ``DEFAULT_SCIP_DB_REL`` (``.pi_lite/scip_bridge.db``),
      freshness via ``compute_build_config_fingerprint`` (unchanged).
    - ``PI_LITE_SCIP_DB_PATH`` overrides both paths when explicitly set.
    """
    from ...semantic_index.scip_importer import IndexCorruptionError, ScipBridgeStore

    root = Path(query.workspace_root).resolve()
    lang = _query_language(query)

    # Explicit override wins for both languages; otherwise language-dispatch the default DB
    env_override = os.environ.get("PI_LITE_SCIP_DB_PATH", "").strip()
    if env_override:
        db_path = Path(env_override)
    elif lang == "typescript":
        db_path = root / DEFAULT_SCIP_TS_DB_REL
    else:
        db_path = root / DEFAULT_SCIP_DB_REL

    if not db_path.is_file():
        report.warnings.append(
            ImpactWarning(
                code="SCIP_EVIDENCE_UNAVAILABLE",
                message=f"SCIP bridge DB not found at {db_path}; serving unverified native baseline.",
                severity="info",
            ).to_dict()
        )
        report.metrics["scip_reconciliation"] = {
            "status": "UNAVAILABLE",
            "fallback": "NATIVE_ONLY",
            "fallback_honesty": {
                "scip_verified": False,
                "native_heuristics_unverified": True,
                "coverage_limitation": "Compiler-backed SCIP evidence unavailable; native relationships are heuristic/AST-only.",
            },
        }
        return

    try:
        active_provider = ""
        stored_build_cfg: dict[str, Any] | None = None
        try:
            import sqlite3
            with sqlite3.connect(db_path) as conn:
                row = conn.execute(
                    """
                    SELECT g.provider_name, g.metadata_json
                    FROM scip_generations g
                    JOIN active_scip_generation a ON a.generation_id = g.generation_id
                    LIMIT 1
                    """
                ).fetchone()
                if row:
                    if row[0]:
                        active_provider = str(row[0])
                    if row[1]:
                        meta_obj = json.loads(str(row[1]))
                        if isinstance(meta_obj, dict) and isinstance(meta_obj.get("build_config"), dict):
                            stored_build_cfg = meta_obj["build_config"]
        except Exception:
            active_provider = ""
            stored_build_cfg = None

        if stored_build_cfg is not None:
            stored_sha = str(stored_build_cfg.get("build_config_sha256") or "")
            # Language-dispatch: TypeScript uses tsconfig fingerprint; C++ uses compdb fingerprint
            if stored_build_cfg.get("config_type") == "typescript":
                tsconfig_rel = str(stored_build_cfg.get("tsconfig_rel_path") or "tsconfig.json")
                tc_cand = Path(tsconfig_rel)
                if not tc_cand.is_absolute():
                    tc_cand = root / tc_cand
                live_cfg = compute_ts_build_config_fingerprint(
                    root,
                    tsconfig_path=tc_cand,
                    ts_version=str(stored_build_cfg.get("ts_version") or ""),
                )
            else:
                compdb_rel = str(stored_build_cfg.get("compdb_rel_path") or "compile_commands.json")
                cc_cand = Path(compdb_rel)
                if not cc_cand.is_absolute():
                    cc_cand = root / cc_cand
                live_cfg = compute_build_config_fingerprint(
                    root,
                    compdb_path=cc_cand,
                    compiler_version=str(stored_build_cfg.get("compiler_version") or ""),
                    extra_defines=tuple(stored_build_cfg.get("extra_defines") or ()),
                )
            live_sha = str(live_cfg.get("build_config_sha256") or "")
            if not stored_sha or live_sha != stored_sha:
                reason = f"BUILD_CONFIG_MISMATCH:expected={stored_sha[:12]}:actual={live_sha[:12]}"
                report.warnings.append(
                    ImpactWarning(
                        code="SCIP_EVIDENCE_BUILD_CONFIG_STALE",
                        message=f"SCIP bridge rejected ({reason}); serving unverified native baseline.",
                        severity="warning",
                    ).to_dict()
                )
                report.metrics["scip_reconciliation"] = {
                    "status": "REJECTED_BUILD_CONFIG_STALE",
                    "reason": reason,
                    "fallback": "NATIVE_ONLY_BUILD_CONFIG_STALE",
                    "fallback_honesty": {
                        "scip_verified": False,
                        "native_heuristics_unverified": True,
                        "coverage_limitation": "Compilation configuration changed since SCIP index build; serving unverified native baseline.",
                    },
                }
                return

        store = ScipBridgeStore(db_path)
        scip_res = store.query_target(
            root,
            query.files,
            query.symbols,
            verify_freshness=True,
            require_complete_provenance=(active_provider not in (SCIP_CLANG_PROVIDER, SCIP_TS_PROVIDER)),
        )
    except IndexCorruptionError as err:
        report.warnings.append(
            ImpactWarning(
                code="SCIP_EVIDENCE_CORRUPT_FALLBACK",
                message=f"SCIP bridge DB failed integrity check ({err}); serving unverified native baseline.",
                severity="warning",
            ).to_dict()
        )
        report.metrics["scip_reconciliation"] = {
            "status": "CORRUPT_FALLBACK",
            "reason": str(err),
            "fallback_honesty": {
                "scip_verified": False,
                "native_heuristics_unverified": True,
                "coverage_limitation": "SCIP DB corrupt; native fallback is not compiler-verified.",
            },
        }
        return
    except Exception as err:
        report.warnings.append(
            ImpactWarning(
                code="SCIP_EVIDENCE_ERROR_FALLBACK",
                message=f"SCIP bridge query failed ({err}); serving unverified native baseline.",
                severity="warning",
            ).to_dict()
        )
        report.metrics["scip_reconciliation"] = {
            "status": "ERROR_FALLBACK",
            "reason": str(err),
            "fallback_honesty": {
                "scip_verified": False,
                "native_heuristics_unverified": True,
                "coverage_limitation": "SCIP query errored; native fallback is not compiler-verified.",
            },
        }
        return

    if scip_res.status != "OK":
        report.warnings.append(
            ImpactWarning(
                code="SCIP_EVIDENCE_STALE_FALLBACK",
                message=f"SCIP bridge rejected ({scip_res.status}: {scip_res.reason}); serving unverified native baseline.",
                severity="warning",
            ).to_dict()
        )
        report.metrics["scip_reconciliation"] = {
            "status": scip_res.status,
            "reason": scip_res.reason,
            "fallback": "NATIVE_ONLY_SCIP_STALE",
            "fallback_honesty": {
                "scip_verified": False,
                "native_heuristics_unverified": True,
                "coverage_limitation": "SCIP index stale or unproven; native fallback is not compiler-verified.",
            },
        }
        return

    # Index SCIP call & reference evidence by (src_rel_path, src_leaf)
    scip_call_keys: set[tuple[str, str]] = set()
    scip_all_edges: list[dict[str, Any]] = []
    seen_scip_edge_keys: set[tuple[str, str, str, int]] = set()
    for edge in scip_res.edges:
        raw_kind = str(getattr(edge, "raw_kind", ""))
        if raw_kind == "scip_implementation":
            continue
        src_file = str(getattr(edge, "src_rel_path", ""))
        src_sym = str(getattr(edge, "src_symbol", ""))
        dst_sym = str(getattr(edge, "dst_symbol", ""))
        rel = str(getattr(edge, "relationship", ""))
        line = int(getattr(edge, "start_line", -1) or -1)
        leaf = _symbol_leaf(src_sym.replace("/", "::"))
        if not leaf:
            continue
        if rel in ("calls", "covers_test", "dispatches_indirect"):
            scip_call_keys.add((src_file, leaf))
        ek = (src_file, leaf, dst_sym, line)
        if ek not in seen_scip_edge_keys:
            seen_scip_edge_keys.add(ek)
            scip_all_edges.append({
                "src_file": src_file,
                "src_sym": src_sym,
                "src_leaf": leaf,
                "dst_sym": dst_sym,
                "rel": rel,
                "line": line,
            })

    # 1. Reconcile native calls: corroborate static calls, preserve virtual dispatch, demote true namespace conflicts
    conflicts: list[dict[str, Any]] = []
    virtual_preserved: list[dict[str, Any]] = []
    corroborated = 0
    existing_keys: set[tuple[str, str]] = set()
    filtered_callers: list[str] = []

    # Check active generation for target symbol identities declared in query.files & decoy-namespace calls
    decoy_callers: set[tuple[str, str]] = set()
    target_dst_names = sorted({ _symbol_leaf(str(s)) for s in query.symbols if s })
    if target_dst_names:
        try:
            import sqlite3
            placeholders = ",".join("?" for _ in target_dst_names)
            like_clauses = " OR ".join("e.dst_name LIKE ? ESCAPE '\\'" for _ in target_dst_names)
            like_params = [
                f"{name.replace(chr(92), chr(92)*2).replace('%', chr(92)+'%').replace('_', chr(92)+'_')}(%"
                for name in target_dst_names
            ]
            norm_qfiles = sorted({_normalize_rel(f, root) for f in query.files if f})
            target_scip_syms: set[str] = set()
            with sqlite3.connect(db_path) as conn:
                if norm_qfiles:
                    q_placeholders = ",".join("?" for _ in norm_qfiles)
                    occ_rows = conn.execute(
                        f"""
                        SELECT DISTINCT o.symbol
                        FROM scip_occurrences o
                        JOIN active_scip_generation a ON a.generation_id = o.generation_id
                        WHERE o.rel_path IN ({q_placeholders})
                          AND o.symbol NOT LIKE 'local %'
                        """,
                        tuple(norm_qfiles),
                    ).fetchall()
                    for (o_sym,) in occ_rows:
                        if _symbol_leaf(str(o_sym).replace("/", "::")) in query.symbols:
                            target_scip_syms.add(str(o_sym))
                rows = conn.execute(
                    f"""
                    SELECT e.src_rel_path, e.src_symbol, e.dst_rel_path, e.dst_symbol, e.relationship, e.raw_kind, e.start_line
                    FROM scip_edges e
                    JOIN active_scip_generation a ON a.generation_id = e.generation_id
                    WHERE (e.dst_name IN ({placeholders}) OR {like_clauses})
                      AND e.relationship IN ('calls', 'covers_test', 'dispatches_indirect', 'references_symbol')
                    """,
                    (*target_dst_names, *like_params),
                ).fetchall()
                for r_src_rel, r_src_sym, r_dst_rel, r_dst_sym, r_rel, r_raw_kind, r_line in rows:
                    if str(r_raw_kind) == "scip_implementation":
                        continue
                    r_leaf = _symbol_leaf(str(r_src_sym).replace("/", "::"))
                    if not r_leaf:
                        continue
                    r_dst_leaf = _symbol_leaf(str(r_dst_sym).replace("/", "::"))
                    if r_dst_leaf not in query.symbols:
                        continue
                    if target_scip_syms and str(r_dst_sym) in target_scip_syms:
                        if str(r_rel) in ("calls", "covers_test", "dispatches_indirect"):
                            scip_call_keys.add((str(r_src_rel), r_leaf))
                            ek = (str(r_src_rel), r_leaf, str(r_dst_sym), int(r_line or -1))
                            if ek not in seen_scip_edge_keys:
                                seen_scip_edge_keys.add(ek)
                                scip_all_edges.append({
                                    "src_file": str(r_src_rel),
                                    "src_sym": str(r_src_sym),
                                    "src_leaf": r_leaf,
                                    "dst_sym": str(r_dst_sym),
                                    "rel": str(r_rel),
                                    "line": int(r_line or -1),
                                })
                    elif (target_scip_syms and str(r_dst_sym) not in target_scip_syms) or (
                        r_dst_rel and r_dst_rel not in norm_qfiles
                    ):
                        decoy_callers.add((str(r_src_rel), r_leaf))
        except Exception:
            pass

    for edge in report.graph_edges:
        rel = edge.get("relationship", "")
        if rel not in ("calls", "covers_test", "dispatches_indirect"):
            continue
        src = str(edge.get("source", ""))
        src_sym_part, _, src_file_part = src.partition("@")
        src_leaf = _symbol_leaf(src_sym_part.replace("symbol:", ""))
        src_rel = _normalize_rel(src_file_part, root) if src_file_part else ""
        key = (src_rel, src_leaf)
        existing_keys.add(key)

        if key in scip_call_keys:
            corroborated += 1
            attrs = dict(edge.get("attributes") or {})
            attrs["scip_corroborated"] = True
            attrs["scip_provider"] = scip_res.provider_name
            edge["attributes"] = attrs
            filtered_callers.append(src)
        elif key in decoy_callers:
            # True namespace/header collision (e.g. sandbox_audio::BiquadFilter in dsp_decoy.hpp)
            edge["tier"] = ConfidenceTier.UNRESOLVED.value
            edge["confidence"] = 0.20
            edge["resolution_evidence"] = ResolutionEvidence.UNKNOWN.value
            edge["classification"] = "conflicting_namespace_or_symbol"
            attrs = dict(edge.get("attributes") or {})
            attrs["scip_conflict"] = "COMPILER_IDENTITY_MISMATCH"
            attrs["scip_provider"] = scip_res.provider_name
            edge["attributes"] = attrs
            conflicts.append({"source": src, "target": edge.get("target"), "reason": "COMPILER_IDENTITY_MISMATCH"})
            report.unresolved_callsites.append({
                "source": src,
                "target": edge.get("target"),
                "reason": "Demoted by compiler-derived evidence: namespace/symbol identity mismatch.",
            })
        elif Path(src_rel).suffix in _CPP_EXTENSIONS:
            # Possible virtual / smart-pointer / template dispatch not statically bound to derived class
            edge["relationship"] = EdgeRelationship.DISPATCHES_INDIRECT.value
            edge["tier"] = ConfidenceTier.CONFIRMED_TRANSITIVE.value
            edge["confidence"] = min(float(edge.get("confidence", 0.85)), 0.85)
            edge["classification"] = "possible_virtual_dispatch"
            attrs = dict(edge.get("attributes") or {})
            attrs["dispatch_kind"] = "virtual_or_indirect_possible"
            attrs["scip_provider"] = scip_res.provider_name
            edge["attributes"] = attrs
            virtual_preserved.append({"source": src, "target": edge.get("target"), "classification": "possible_virtual_dispatch"})
            filtered_callers.append(src)

    # 2. Add compiler-verified calls/tests missed by native heuristics
    scip_only_added = 0
    for se in scip_all_edges:
        key = (se["src_file"], se["src_leaf"])
        if se["rel"] not in ("calls", "covers_test", "dispatches_indirect"):
            continue
        if key in existing_keys:
            continue
        src_id = f"symbol:{se['src_leaf']}@{se['src_file']}"
        dst_id = f"symbol:{_symbol_leaf(se['dst_sym'])}@{query.files[0] if query.files else ''}"
        is_test = se["rel"] == "covers_test" or se["src_file"].startswith("tests/")
        rel_val = EdgeRelationship.COVERS_TEST.value if is_test else se["rel"]
        cls_val = "test_coverage" if is_test else ("indirect_dispatch" if se["rel"] == "dispatches_indirect" else "direct_call")
        report.graph_edges.append({
            "source": src_id,
            "target": dst_id,
            "relationship": rel_val,
            "confidence": 0.95,
            "tier": ConfidenceTier.CONFIRMED_DIRECT.value,
            "severity": ImpactSeverity.HIGH.value,
            "evidence": f"Compiler AST ({scip_res.provider_name}) verified call at {se['src_file']}:{se['line']}",
            "classification": cls_val,
            "hop_distance": 1,
            "resolution_evidence": ResolutionEvidence.STATIC_RESOLVED.value,
            "is_conditional": False,
            "attributes": {
                "line_number": se["line"],
                "scip_provider": scip_res.provider_name,
                "scip_provenance": scip_res.provenance_completeness,
            },
        })
        scip_only_added += 1
        if is_test:
            tests = list(report.impacted_code.get("tests_affected") or [])
            if src_id not in tests:
                tests.append(src_id)
            report.impacted_code["tests_affected"] = tests
        else:
            filtered_callers.append(src_id)

    if conflicts or scip_only_added:
        report.impacted_code["direct_callers"] = sorted(set(filtered_callers))
        if conflicts:
            report.warnings.append(
                ImpactWarning(
                    code="SCIP_NAMESPACE_OR_SYMBOL_CONFLICT",
                    message=f"Demoted {len(conflicts)} native call(s) contradicted by compiler symbol identity.",
                    severity="warning",
                ).to_dict()
            )

    report.metrics["scip_reconciliation"] = {
        "status": "OK",
        "provider": scip_res.provider_name,
        "provider_version": scip_res.provider_version,
        "provenance": scip_res.provenance_completeness,
        "corroborated_count": corroborated,
        "virtual_dispatch_preserved_count": len(virtual_preserved),
        "virtual_dispatch_preserved": virtual_preserved,
        "scip_only_added": scip_only_added,
        "conflicts_demoted": len(conflicts),
        "conflicts": conflicts,
    }
