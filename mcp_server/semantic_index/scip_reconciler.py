"""scip_reconciler.py: Isolated Semantic Evidence Reconciliation Layer (Phase 12C.4).

Reconciles semantic evidence between Pi Lite's native Whole-Graph index and the
isolated SCIP bridge store (`12c.scip_bridge.v1`) into five explicit, lossless buckets:
``CORROBORATED``, ``PI_LITE_ONLY``, ``SCIP_ONLY``, ``CONFLICTING``, and
``UNRESOLVED_OR_DYNAMIC``.

Guarantees:
- Never auto-promotes dynamic/heuristic/unresolved candidates even if both providers
  mention the same symbol.
- Never performs silent max-confidence conflict resolution; preserves BOTH provider
  records verbatim inside ``conflicts``.
- Gracefully falls back to Pi Lite native-only results when SCIP data is unavailable,
  stale, or violates provenance rules.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import re
import time
from pathlib import Path
from typing import Any, Optional, Sequence

from .reconstruction import IndexedReconstructionResult, ReconstructionStatus
from .scip_codec import parse_scip_symbol_descriptor
from .scip_importer import ScipBridgeStore, ScipEvidenceEdge, ScipQueryResult


class ReconciliationState(str, Enum):
    CORROBORATED = "CORROBORATED"
    PI_LITE_ONLY = "PI_LITE_ONLY"
    SCIP_ONLY = "SCIP_ONLY"
    CONFLICTING = "CONFLICTING"
    UNRESOLVED_OR_DYNAMIC = "UNRESOLVED_OR_DYNAMIC"


class ReconciliationMode(str, Enum):
    HYBRID_RECONCILED = "HYBRID_RECONCILED"
    NATIVE_ONLY_SCIP_UNAVAILABLE = "NATIVE_ONLY_SCIP_UNAVAILABLE"
    NATIVE_ONLY_SCIP_STALE = "NATIVE_ONLY_SCIP_STALE"
    NATIVE_ONLY_SCIP_REJECTED_PROVENANCE = "NATIVE_ONLY_SCIP_REJECTED_PROVENANCE"
    NATIVE_ONLY_SCIP_UNPROVEN = "NATIVE_ONLY_SCIP_UNPROVEN"
    REJECTED_MIXED_GENERATIONS = "REJECTED_MIXED_GENERATIONS"
    SCIP_ONLY_NATIVE_REJECTED = "SCIP_ONLY_NATIVE_REJECTED"
    UNAVAILABLE = "UNAVAILABLE"


_DYNAMIC_EDGE_CLASSES: frozenset[str] = frozenset({
    "macro_definition_candidate",
    "dynamic_dispatch_candidate",
    "dynamic_import_candidate",
    "dynamic_reflection_candidate",
    "reflection_call_candidate",
    "heuristic_call_candidate",
    "conditional_target_candidate",
    "unresolved_receiver_candidate",
    "heuristic",
})


@dataclass(frozen=True)
class NormalizedEvidenceRecord:
    provider: str  # "pi_lite" | "scip"
    src_rel_path: str
    src_symbol: str
    src_caller_leaf: str
    dst_symbol: str
    dst_rel_path: str
    category: str  # direct_call | test_call | indirect_dispatch | import_export | type_reference | symbol_reference | dynamic_candidate
    raw_relationship: str
    raw_kind: str
    confidence: float
    line: int = -1
    provenance: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReconciledConflict:
    conflict_key: str
    src_rel_path: str
    src_caller_leaf: str
    conflict_reason: str
    resolution_policy: str
    pi_lite_record: NormalizedEvidenceRecord
    scip_record: NormalizedEvidenceRecord

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflict_key": self.conflict_key,
            "src_rel_path": self.src_rel_path,
            "src_caller_leaf": self.src_caller_leaf,
            "conflict_reason": self.conflict_reason,
            "resolution_policy": self.resolution_policy,
            "pi_lite_record": self.pi_lite_record.to_dict(),
            "scip_record": self.scip_record.to_dict(),
        }


@dataclass(frozen=True)
class CorroboratedEvidence:
    match_key: str
    src_rel_path: str
    category: str
    pi_lite_record: NormalizedEvidenceRecord
    scip_record: NormalizedEvidenceRecord

    def to_dict(self) -> dict[str, Any]:
        return {
            "match_key": self.match_key,
            "src_rel_path": self.src_rel_path,
            "category": self.category,
            "pi_lite_record": self.pi_lite_record.to_dict(),
            "scip_record": self.scip_record.to_dict(),
        }


@dataclass(frozen=True)
class ReconciledReport:
    mode: str
    pi_lite_status: str
    pi_lite_reason: str
    scip_status: str
    scip_reason: str
    target_files: tuple[str, ...]
    target_symbols: tuple[str, ...]
    corroborated: tuple[CorroboratedEvidence, ...] = ()
    pi_lite_only: tuple[NormalizedEvidenceRecord, ...] = ()
    scip_only: tuple[NormalizedEvidenceRecord, ...] = ()
    conflicts: tuple[ReconciledConflict, ...] = ()
    unresolved_or_dynamic: tuple[NormalizedEvidenceRecord, ...] = ()
    scip_provider: str = ""
    scip_provider_version: str = ""
    scip_provenance_completeness: str = ""
    reconcile_ms: float = 0.0
    total_ms: float = 0.0

    def all_verified_source_files_by_category(self) -> dict[str, set[str]]:
        """Project verified non-dynamic, non-conflicting category sets by source file."""
        out: dict[str, set[str]] = {
            "direct_call": set(),
            "test_call": set(),
            "indirect_dispatch": set(),
            "import_export": set(),
            "type_reference": set(),
            "symbol_reference": set(),
            "dynamic_candidate": set(),
        }
        for c in self.corroborated:
            if c.category in out:
                out[c.category].add(c.src_rel_path)
        for rec in self.pi_lite_only:
            if rec.category in out:
                out[rec.category].add(rec.src_rel_path)
        for rec in self.scip_only:
            if rec.category in out:
                out[rec.category].add(rec.src_rel_path)
        for dyn in self.unresolved_or_dynamic:
            out["dynamic_candidate"].add(dyn.src_rel_path)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "pi_lite_status": self.pi_lite_status,
            "pi_lite_reason": self.pi_lite_reason,
            "scip_status": self.scip_status,
            "scip_reason": self.scip_reason,
            "target_files": list(self.target_files),
            "target_symbols": list(self.target_symbols),
            "scip_provider": self.scip_provider,
            "scip_provider_version": self.scip_provider_version,
            "scip_provenance_completeness": self.scip_provenance_completeness,
            "counts": {
                "corroborated": len(self.corroborated),
                "pi_lite_only": len(self.pi_lite_only),
                "scip_only": len(self.scip_only),
                "conflicts": len(self.conflicts),
                "unresolved_or_dynamic": len(self.unresolved_or_dynamic),
            },
            "corroborated": [x.to_dict() for x in self.corroborated],
            "pi_lite_only": [x.to_dict() for x in self.pi_lite_only],
            "scip_only": [x.to_dict() for x in self.scip_only],
            "conflicts": [x.to_dict() for x in self.conflicts],
            "unresolved_or_dynamic": [x.to_dict() for x in self.unresolved_or_dynamic],
            "reconcile_ms": self.reconcile_ms,
            "total_ms": self.total_ms,
        }


def _extract_pi_lite_src_file_and_leaf(src: str) -> tuple[str, str]:
    if "@" in src:
        sym_part, file_part = src.split("@", 1)
        if sym_part.startswith("symbol:"):
            sym_part = sym_part[7:]
        leaf = sym_part.split(".")[-1].split("::")[-1].strip("()")
        return (file_part, leaf)
    if src.startswith("file:"):
        return (src[5:], "")
    if "::" in src:
        file_part, sym_part = src.split("::", 1)
        if sym_part.startswith("symbol:"):
            sym_part = sym_part[7:]
        leaf = sym_part.split(".")[-1].strip("()")
        return (file_part, leaf)
    return (src, "")


def _extract_scip_caller_leaf(src_symbol: str) -> str:
    if not src_symbol or src_symbol.startswith("file:"):
        return ""
    parsed = parse_scip_symbol_descriptor(src_symbol)
    if parsed.suffix == "/":
        return ""
    return parsed.name.strip("()")


def _normalize_pi_lite_evidence(res: IndexedReconstructionResult) -> tuple[list[NormalizedEvidenceRecord], list[NormalizedEvidenceRecord]]:
    """Split Pi Lite reconstruction output into verified vs unresolved/dynamic records."""
    if res.status != ReconstructionStatus.RECONSTRUCTED.value or res.report is None:
        return ([], [])

    verified: list[NormalizedEvidenceRecord] = []
    dynamic: list[NormalizedEvidenceRecord] = []
    seen_dyn_keys: set[tuple[str, str, str]] = set()

    for e in res.report.graph_edges or []:
        rel = str(e.get("relationship", ""))
        if rel == "implements":
            continue
        cls = str(e.get("classification", ""))
        src = str(e.get("source", ""))
        dst = str(e.get("target", ""))
        conf = float(e.get("confidence", 0.0))
        src_file, leaf = _extract_pi_lite_src_file_and_leaf(src)
        if not src_file:
            continue

        attrs = e.get("attributes") or {}
        raw_line = e.get("line", attrs.get("line_number", -1))
        line = int(raw_line) if isinstance(raw_line, int) else -1
        if rel == "connects_to" and (cls in _DYNAMIC_EDGE_CLASSES or conf < 0.7):
            category = "dynamic_candidate"
        elif rel == "calls":
            category = "import_export" if cls == "importer" else "direct_call"
        elif rel == "covers_test":
            category = "test_call"
        elif rel == "dispatches_indirect":
            category = "indirect_dispatch"
        elif rel == "exposes_package":
            category = "import_export"
        elif rel in ("references_type", "uses_type"):
            category = "type_reference"
        else:
            category = "symbol_reference"

        rec = NormalizedEvidenceRecord(
            provider="pi_lite",
            src_rel_path=src_file,
            src_symbol=src,
            src_caller_leaf=leaf,
            dst_symbol=dst,
            dst_rel_path="",
            category=category,
            raw_relationship=rel,
            raw_kind=cls or rel,
            confidence=conf,
            line=line,
            provenance={"source": src, "classification": cls},
        )
        if category == "dynamic_candidate":
            dk = (src_file, leaf, cls or rel)
            if dk not in seen_dyn_keys:
                seen_dyn_keys.add(dk)
                dynamic.append(rec)
        else:
            verified.append(rec)

    for h in res.report.impacted_code.get("heuristic_candidates", []):
        hf = str(h).split(" ", 1)[0].split("::", 1)[0]
        if not hf:
            continue
        dk = (hf, "", "heuristic_candidates")
        if dk not in seen_dyn_keys:
            seen_dyn_keys.add(dk)
            dynamic.append(
                NormalizedEvidenceRecord(
                    provider="pi_lite",
                    src_rel_path=hf,
                    src_symbol=str(h),
                    src_caller_leaf="",
                    dst_symbol="",
                    dst_rel_path="",
                    category="dynamic_candidate",
                    raw_relationship="heuristic_candidate",
                    raw_kind="heuristic_candidates",
                    confidence=0.4,
                    line=-1,
                    provenance={"raw_entry": str(h)},
                )
            )

    return (verified, dynamic)


def _normalize_scip_evidence(
    scip_res: ScipQueryResult,
) -> tuple[list[NormalizedEvidenceRecord], list[NormalizedEvidenceRecord]]:
    if scip_res.status != "OK":
        return ([], [])
    verified: list[NormalizedEvidenceRecord] = []
    uncertain: list[NormalizedEvidenceRecord] = []
    for e in scip_res.edges:
        is_uncertain = (
            e.confidence < 0.7
            or "ambiguous" in e.raw_kind.lower()
            or "dynamic" in e.raw_kind.lower()
            or "unresolved" in e.raw_kind.lower()
        )
        cat_map = {
            "calls": "direct_call",
            "covers_test": "test_call",
            "dispatches_indirect": "indirect_dispatch",
            "exposes_package": "import_export",
            "references_type": "type_reference",
            "references_symbol": "symbol_reference",
        }
        cat = "dynamic_candidate" if is_uncertain else cat_map.get(e.relationship, "symbol_reference")
        rec = NormalizedEvidenceRecord(
            provider="scip",
            src_rel_path=e.src_rel_path,
            src_symbol=e.src_symbol,
            src_caller_leaf=_extract_scip_caller_leaf(e.src_symbol),
            dst_symbol=e.dst_symbol,
            dst_rel_path=e.dst_rel_path,
            category=cat,
            raw_relationship=e.relationship,
            raw_kind=e.raw_kind,
            confidence=e.confidence,
            line=e.start_line,
            provenance=dict(e.provenance),
        )
        if is_uncertain:
            uncertain.append(rec)
        else:
            verified.append(rec)
    return (verified, uncertain)


_CONFLICT_CATEGORY_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("direct_call", "symbol_reference"),
    ("direct_call", "type_reference"),
    ("direct_call", "import_export"),
    ("direct_call", "indirect_dispatch"),
    ("test_call", "symbol_reference"),
    ("test_call", "type_reference"),
    ("test_call", "import_export"),
})


def _are_categories_conflicting(cat_a: str, cat_b: str) -> bool:
    if cat_a == cat_b:
        return False
    return (cat_a, cat_b) in _CONFLICT_CATEGORY_PAIRS or (cat_b, cat_a) in _CONFLICT_CATEGORY_PAIRS


def _collapse_file_category_records(records: Sequence[NormalizedEvidenceRecord]) -> list[NormalizedEvidenceRecord]:
    """Deduplicate identical (file, caller_leaf, category) emissions per provider cleanly."""
    best: dict[tuple[str, str, str], NormalizedEvidenceRecord] = {}
    for r in records:
        key = (r.src_rel_path, r.src_caller_leaf.lower(), r.category)
        cur = best.get(key)
        if cur is None or r.confidence > cur.confidence:
            best[key] = r
    return [best[k] for k in sorted(best)]


def reconcile_evidence(
    pi_lite_res: Optional[IndexedReconstructionResult],
    scip_res: Optional[ScipQueryResult],
    *,
    target_files: Sequence[str] = (),
    target_symbols: Sequence[str] = (),
) -> ReconciledReport:
    """Reconcile already-fetched Pi Lite and SCIP query results deterministically."""
    t0 = time.perf_counter()
    norm_files = tuple(sorted({Path(f).as_posix().lstrip("./") for f in target_files if f}))
    norm_syms = tuple(s for s in target_symbols if s)

    pi_status = pi_lite_res.status if pi_lite_res is not None else "UNAVAILABLE"
    pi_reason = pi_lite_res.reason if pi_lite_res is not None else "NATIVE_NOT_EXECUTED"
    scip_status = scip_res.status if scip_res is not None else "UNAVAILABLE"
    scip_reason = scip_res.reason if scip_res is not None else "SCIP_STORE_NOT_CONFIGURED"

    pi_ok = pi_lite_res is not None and pi_lite_res.status == ReconstructionStatus.RECONSTRUCTED.value
    scip_ok = (
        scip_res is not None
        and scip_res.status == "OK"
        and bool(getattr(scip_res, "is_authoritative", True))
    )

    if not pi_ok and not scip_ok:
        return ReconciledReport(
            mode=ReconciliationMode.UNAVAILABLE.value,
            pi_lite_status=pi_status,
            pi_lite_reason=pi_reason,
            scip_status=scip_status,
            scip_reason=scip_reason,
            target_files=norm_files,
            target_symbols=norm_syms,
            scip_provider=scip_res.provider_name if scip_res else "",
            scip_provider_version=scip_res.provider_version if scip_res else "",
            scip_provenance_completeness=scip_res.provenance_completeness if scip_res else "",
            reconcile_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    # Reject mixed native/SCIP source snapshots when both report distinct non-empty hashes
    if pi_ok and scip_ok:
        pi_snap = getattr(pi_lite_res, "source_snapshot_hash", "") or ""
        scip_snap = getattr(scip_res, "source_snapshot_hash", "") or ""
        if pi_snap and scip_snap and pi_snap != scip_snap:
            return ReconciledReport(
                mode=ReconciliationMode.REJECTED_MIXED_GENERATIONS.value,
                pi_lite_status=pi_status,
                pi_lite_reason=pi_reason,
                scip_status="REJECTED_MIXED_GENERATIONS",
                scip_reason=f"SNAPSHOT_HASH_MISMATCH:pi_lite={pi_snap}:scip={scip_snap}",
                target_files=norm_files,
                target_symbols=norm_syms,
                scip_provider=scip_res.provider_name if scip_res else "",
                scip_provider_version=scip_res.provider_version if scip_res else "",
                scip_provenance_completeness=scip_res.provenance_completeness if scip_res else "",
                reconcile_ms=round((time.perf_counter() - t0) * 1000.0, 3),
            )

    pi_verified_raw, pi_dynamic = _normalize_pi_lite_evidence(pi_lite_res) if pi_ok else ([], [])
    pi_verified = _collapse_file_category_records(pi_verified_raw)
    scip_verified_raw, scip_dynamic = _normalize_scip_evidence(scip_res) if scip_ok else ([], [])
    scip_verified = _collapse_file_category_records(scip_verified_raw)

    if not scip_ok:
        if scip_status == "UNAVAILABLE":
            mode = ReconciliationMode.NATIVE_ONLY_SCIP_UNAVAILABLE.value
        elif scip_status == "REJECTED_STALE":
            mode = ReconciliationMode.NATIVE_ONLY_SCIP_STALE.value
        elif scip_status == "REJECTED_PARTIAL_PROVENANCE":
            mode = ReconciliationMode.NATIVE_ONLY_SCIP_REJECTED_PROVENANCE.value
        elif scip_status in ("REJECTED_UNPROVEN_SOURCE", "OK_UNVERIFIED") or (
            scip_res is not None and not getattr(scip_res, "is_authoritative", True)
        ):
            mode = ReconciliationMode.NATIVE_ONLY_SCIP_UNPROVEN.value
        else:
            mode = ReconciliationMode.NATIVE_ONLY_SCIP_UNAVAILABLE.value
        return ReconciledReport(
            mode=mode,
            pi_lite_status=pi_status,
            pi_lite_reason=pi_reason,
            scip_status=scip_status,
            scip_reason=scip_reason,
            target_files=norm_files,
            target_symbols=norm_syms,
            pi_lite_only=tuple(pi_verified),
            unresolved_or_dynamic=tuple(pi_dynamic),
            scip_provider=scip_res.provider_name if scip_res else "",
            scip_provider_version=scip_res.provider_version if scip_res else "",
            scip_provenance_completeness=scip_res.provenance_completeness if scip_res else "",
            reconcile_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    if not pi_ok:
        return ReconciledReport(
            mode=ReconciliationMode.SCIP_ONLY_NATIVE_REJECTED.value,
            pi_lite_status=pi_status,
            pi_lite_reason=pi_reason,
            scip_status=scip_status,
            scip_reason=scip_reason,
            target_files=norm_files,
            target_symbols=norm_syms,
            scip_only=tuple(scip_verified),
            unresolved_or_dynamic=tuple(scip_dynamic),
            scip_provider=scip_res.provider_name if scip_res else "",
            scip_provider_version=scip_res.provider_version if scip_res else "",
            scip_provenance_completeness=scip_res.provenance_completeness if scip_res else "",
            reconcile_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )

    # Track matched indices across both verified lists
    matched_pi: set[int] = set()
    matched_scip: set[int] = set()
    corroborated: list[CorroboratedEvidence] = []
    conflicts: list[ReconciledConflict] = []

    # Pre-check Dynamic / Conditional vs SCIP Static Call conflicts:
    # When Pi Lite explicitly flagged a caller as conditional/dynamic (e.g. mutable/overridden receiver)
    # and SCIP resolves only a declared static type into an active call, preserve BOTH sides in `conflicts`
    # instead of silently promoting SCIP into uncontested `scip_only`.
    for dr in pi_dynamic:
        d_leaf = dr.src_caller_leaf.lower()
        if not d_leaf:
            continue
        for j, sr in enumerate(scip_verified):
            if j in matched_scip:
                continue
            if dr.src_rel_path != sr.src_rel_path:
                continue
            if sr.category not in ("direct_call", "test_call", "indirect_dispatch"):
                continue
            s_leaf = sr.src_caller_leaf.lower()
            if s_leaf and d_leaf == s_leaf:
                matched_scip.add(j)
                conflicts.append(
                    ReconciledConflict(
                        conflict_key=f"{dr.src_rel_path}|{d_leaf}|dynamic_vs_{sr.category}",
                        src_rel_path=dr.src_rel_path,
                        src_caller_leaf=dr.src_caller_leaf or sr.src_caller_leaf,
                        conflict_reason=f"STATIC_CALL_VS_DYNAMIC_OR_CONDITIONAL_CANDIDATE:pi_lite={dr.raw_kind}:scip={sr.category}",
                        resolution_policy="EXPLICIT_REVIEW_REQUIRED_NO_SILENT_OVERWRITE",
                        pi_lite_record=dr,
                        scip_record=sr,
                    )
                )
                break

    # Pass 1: Exact category + caller leaf match (or compatible wildcard caller leaf) within same file
    for i, pr in enumerate(pi_verified):
        if i in matched_pi:
            continue
        p_leaf = pr.src_caller_leaf.lower()
        for j, sr in enumerate(scip_verified):
            if j in matched_scip:
                continue
            if pr.src_rel_path != sr.src_rel_path or pr.category != sr.category:
                continue
            s_leaf = sr.src_caller_leaf.lower()
            if p_leaf == s_leaf or not p_leaf or not s_leaf:
                matched_pi.add(i)
                matched_scip.add(j)
                corroborated.append(
                    CorroboratedEvidence(
                        match_key=f"{pr.src_rel_path}|{p_leaf or s_leaf or '*'}|{pr.category}",
                        src_rel_path=pr.src_rel_path,
                        category=pr.category,
                        pi_lite_record=pr,
                        scip_record=sr,
                    )
                )
                break

    # Pass 2: Same file + matching caller leaf (or explicit same-line collision) with conflicting categories
    for i, pr in enumerate(pi_verified):
        if i in matched_pi:
            continue
        p_leaf = pr.src_caller_leaf.lower()
        for j, sr in enumerate(scip_verified):
            if j in matched_scip:
                continue
            if pr.src_rel_path != sr.src_rel_path:
                continue
            if not _are_categories_conflicting(pr.category, sr.category):
                continue
            s_leaf = sr.src_caller_leaf.lower()
            same_caller = bool(p_leaf and s_leaf and p_leaf == s_leaf)
            same_line = pr.line >= 0 and sr.line >= 0 and abs(pr.line - sr.line) <= 1
            if same_caller or same_line:
                matched_pi.add(i)
                matched_scip.add(j)
                conflicts.append(
                    ReconciledConflict(
                        conflict_key=f"{pr.src_rel_path}|{p_leaf or s_leaf or pr.line}",
                        src_rel_path=pr.src_rel_path,
                        src_caller_leaf=pr.src_caller_leaf or sr.src_caller_leaf,
                        conflict_reason=f"CATEGORY_DISAGREEMENT:pi_lite={pr.category}:scip={sr.category}",
                        resolution_policy="EXPLICIT_REVIEW_REQUIRED_NO_SILENT_OVERWRITE",
                        pi_lite_record=pr,
                        scip_record=sr,
                    )
                )
                break

    pi_only = tuple(pr for i, pr in enumerate(pi_verified) if i not in matched_pi)
    scip_only = tuple(sr for j, sr in enumerate(scip_verified) if j not in matched_scip)

    return ReconciledReport(
        mode=ReconciliationMode.HYBRID_RECONCILED.value,
        pi_lite_status=pi_status,
        pi_lite_reason=pi_reason,
        scip_status=scip_status,
        scip_reason=scip_reason,
        target_files=norm_files,
        target_symbols=norm_syms,
        corroborated=tuple(corroborated),
        pi_lite_only=pi_only,
        scip_only=scip_only,
        conflicts=tuple(conflicts),
        unresolved_or_dynamic=tuple(pi_dynamic + scip_dynamic),
        scip_provider=scip_res.provider_name if scip_res else "",
        scip_provider_version=scip_res.provider_version if scip_res else "",
        scip_provenance_completeness=scip_res.provenance_completeness if scip_res else "",
        reconcile_ms=round((time.perf_counter() - t0) * 1000.0, 3),
    )


class ReconciledQueryEngine:
    """Queries injected native reconstruction engine and SCIP Bridge store with fail-safe fallback."""

    def __init__(
        self,
        native_query_engine: Any,
        scip_store: Optional[ScipBridgeStore] = None,
    ) -> None:
        self.native_query_engine = native_query_engine
        self.scip_store = scip_store

    def query(
        self,
        workspace_root: Path | str,
        target_files: Sequence[str],
        target_symbols: Sequence[str] = (),
        *,
        verify_scip_freshness: bool = True,
        require_complete_scip_provenance: bool = False,
        allow_unproven_scip: bool = False,
    ) -> ReconciledReport:
        t0 = time.perf_counter()
        pi_res = self.native_query_engine.query(workspace_root, target_files, target_symbols)
        scip_res: Optional[ScipQueryResult] = None
        if self.scip_store is not None:
            scip_res = self.scip_store.query_target(
                workspace_root,
                target_files,
                target_symbols,
                verify_freshness=verify_scip_freshness,
                require_complete_provenance=require_complete_scip_provenance,
                allow_unproven=allow_unproven_scip,
            )
        rec = reconcile_evidence(
            pi_res,
            scip_res,
            target_files=target_files,
            target_symbols=target_symbols,
        )
        return ReconciledReport(
            mode=rec.mode,
            pi_lite_status=rec.pi_lite_status,
            pi_lite_reason=rec.pi_lite_reason,
            scip_status=rec.scip_status,
            scip_reason=rec.scip_reason,
            target_files=rec.target_files,
            target_symbols=rec.target_symbols,
            corroborated=rec.corroborated,
            pi_lite_only=rec.pi_lite_only,
            scip_only=rec.scip_only,
            conflicts=rec.conflicts,
            unresolved_or_dynamic=rec.unresolved_or_dynamic,
            scip_provider=rec.scip_provider,
            scip_provider_version=rec.scip_provider_version,
            scip_provenance_completeness=rec.scip_provenance_completeness,
            reconcile_ms=rec.reconcile_ms,
            total_ms=round((time.perf_counter() - t0) * 1000.0, 3),
        )
