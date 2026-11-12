"""Tests for BoundedCppTreeCache correctness, invalidation, eviction, and semantic parity."""
from __future__ import annotations

import os
from pathlib import Path
import time

from mcp_server.impact.languages.cpp import (
    _CPP_TREE_CACHE,
    BoundedCppTreeCache,
    CppFileTree,
    CppSemanticAdapter,
)


def _write_sample_repo(root: Path, include_extra_call: bool = False) -> tuple[Path, Path]:
    hdr = root / "include" / "widget.hpp"
    src = root / "src" / "widget.cpp"
    hdr.parent.mkdir(parents=True, exist_ok=True)
    src.parent.mkdir(parents=True, exist_ok=True)
    hdr.write_text(
        "namespace ui {\n"
        "class Widget {\n"
        "public:\n"
        "    void render();\n"
        "};\n"
        "}\n",
        encoding="utf-8",
    )
    extra = "    w.render();\n" if include_extra_call else ""
    src.write_text(
        '#include "widget.hpp"\n'
        "void draw(ui::Widget& w) {\n"
        "    w.render();\n"
        f"{extra}"
        "}\n",
        encoding="utf-8",
    )
    return hdr, src


def test_cpp_tree_cache_hit_and_semantic_parity(tmp_path: Path) -> None:
    _CPP_TREE_CACHE.clear()
    hdr, _ = _write_sample_repo(tmp_path)

    a1 = CppSemanticAdapter()
    ents1, targets1, types1, methods1 = a1.extract_definitions(hdr, "include/widget.hpp", ["render"])
    cands1, _, _ = a1.discover_candidates(tmp_path, set(targets1), {"widget"}, types1, {hdr})
    res1 = a1.analyze_candidates(cands1 | {hdr}, tmp_path, set(targets1), types1, {"widget"}, "include/widget.hpp", methods1)
    misses_after_first = _CPP_TREE_CACHE.stats["misses"]
    assert misses_after_first >= 2

    a2 = CppSemanticAdapter()
    ents2, targets2, types2, methods2 = a2.extract_definitions(hdr, "include/widget.hpp", ["render"])
    cands2, _, _ = a2.discover_candidates(tmp_path, set(targets2), {"widget"}, types2, {hdr})
    res2 = a2.analyze_candidates(cands2 | {hdr}, tmp_path, set(targets2), types2, {"widget"}, "include/widget.hpp", methods2)
    stats = _CPP_TREE_CACHE.stats
    assert stats["hits"] >= 2
    assert stats["misses"] == misses_after_first
    assert [e.id for e in ents1] == [e.id for e in ents2]
    assert sorted(res1.direct_callers) == sorted(res2.direct_callers)
    assert len(res1.edges) == len(res2.edges)


def test_cpp_tree_cache_invalidates_on_file_edit(tmp_path: Path) -> None:
    _CPP_TREE_CACHE.clear()
    hdr, src = _write_sample_repo(tmp_path)

    a1 = CppSemanticAdapter()
    t1 = a1._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
    assert "draw" in [f.name for f in t1.free_functions]

    # Edit file and bump mtime_ns deterministically
    src.write_text(
        '#include "widget.hpp"\n'
        "void draw_v2(ui::Widget& w) {\n"
        "    w.render();\n"
        "}\n",
        encoding="utf-8",
    )
    st = src.stat()
    os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

    a2 = CppSemanticAdapter()
    t2 = a2._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
    assert "draw_v2" in [f.name for f in t2.free_functions]
    assert "draw" not in [f.name for f in t2.free_functions]


def test_cpp_tree_cache_invalidates_on_defines_change(tmp_path: Path) -> None:
    _CPP_TREE_CACHE.clear()
    src = tmp_path / "cond.cpp"
    src.write_text(
        "#ifdef ENABLE_V2\n"
        "void v2_fn() {}\n"
        "#else\n"
        "void v1_fn() {}\n"
        "#endif\n",
        encoding="utf-8",
    )

    a1 = CppSemanticAdapter()
    t1 = a1._get_or_parse_tree(src, "cond.cpp", tmp_path, defines={})
    assert [f.name for f in t1.free_functions] == ["v1_fn"]

    a2 = CppSemanticAdapter()
    t2 = a2._get_or_parse_tree(src, "cond.cpp", tmp_path, defines={"ENABLE_V2": "1"})
    assert [f.name for f in t2.free_functions] == ["v2_fn"]


def test_cpp_tree_cache_lru_eviction(tmp_path: Path) -> None:
    cache = BoundedCppTreeCache(maxsize=2)
    dummy = CppFileTree(file_rel="a.cpp")
    k1 = BoundedCppTreeCache.make_key(tmp_path / "a.cpp", 1, 10, None, {}, {})
    k2 = BoundedCppTreeCache.make_key(tmp_path / "b.cpp", 2, 10, None, {}, {})
    k3 = BoundedCppTreeCache.make_key(tmp_path / "c.cpp", 3, 10, None, {}, {})

    cache.put(k1, dummy, {}, {})
    cache.put(k2, dummy, {}, {})
    assert cache.get(k1) is not None  # refresh k1
    cache.put(k3, dummy, {}, {})       # evicts k2

    assert cache.get(k2) is None
    assert cache.get(k1) is not None
    assert cache.get(k3) is not None
    assert cache.stats["evictions"] == 1

