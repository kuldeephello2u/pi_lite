"""Tests for BoundedCppTreeCache correctness, invalidation, concurrency, memory bounds, and semantic parity."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import subprocess

from mcp_server.impact.languages.cpp import (
    _CPP_TREE_CACHE,
    BoundedCppTreeCache,
    CppFileTree,
    CppSemanticAdapter,
)


def _write_sample_repo(root: Path, fn_name: str = "draw") -> tuple[Path, Path]:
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
    src.write_text(
        '#include "widget.hpp"\n'
        f"void {fn_name}(ui::Widget& w) {{\n"
        "    w.render();\n"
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


def test_cpp_tree_cache_invalidates_on_same_size_restored_mtime(tmp_path: Path) -> None:
    """Rewriting a file with identical byte size and restoring its original mtime must still miss."""
    _CPP_TREE_CACHE.clear()
    _, src = _write_sample_repo(tmp_path, fn_name="draw_aaa")
    orig_stat = src.stat()
    orig_size = orig_stat.st_size

    a1 = CppSemanticAdapter()
    t1 = a1._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
    assert [f.name for f in t1.free_functions] == ["draw_aaa"]

    # Rewrite with different identifier of exact same length, then restore original mtime_ns
    src.write_text(
        '#include "widget.hpp"\n'
        "void draw_bbb(ui::Widget& w) {\n"
        "    w.render();\n"
        "}\n",
        encoding="utf-8",
    )
    assert src.stat().st_size == orig_size
    os.utime(src, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
    assert src.stat().st_mtime_ns == orig_stat.st_mtime_ns

    a2 = CppSemanticAdapter()
    t2 = a2._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
    assert [f.name for f in t2.free_functions] == ["draw_bbb"]


def test_cpp_tree_cache_invalidates_on_atomic_replace(tmp_path: Path) -> None:
    """Atomic os.replace() with new content must invalidate and reparse."""
    _CPP_TREE_CACHE.clear()
    _, src = _write_sample_repo(tmp_path, fn_name="draw_old")

    a1 = CppSemanticAdapter()
    t1 = a1._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
    assert [f.name for f in t1.free_functions] == ["draw_old"]

    staging = tmp_path / "src" / "widget.cpp.tmp"
    staging.write_text(
        '#include "widget.hpp"\n'
        "void draw_new_atomic(ui::Widget& w) {\n"
        "    w.render();\n"
        "}\n",
        encoding="utf-8",
    )
    os.replace(staging, src)

    a2 = CppSemanticAdapter()
    t2 = a2._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
    assert [f.name for f in t2.free_functions] == ["draw_new_atomic"]


def test_cpp_tree_cache_git_checkout_and_worktree_isolation(tmp_path: Path) -> None:
    """Git checkout revision changes and separate worktrees must never cross-contaminate."""
    _CPP_TREE_CACHE.clear()
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True, capture_output=True)

    f = repo / "app.cpp"
    f.write_text("void rev_one() {}\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.cpp"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "rev1"], cwd=repo, check=True, capture_output=True)
    rev1 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()

    f.write_text("void rev_two() {}\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.cpp"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "rev2"], cwd=repo, check=True, capture_output=True)

    # Separate worktree on rev1
    wt2 = tmp_path / "wt_rev1"
    subprocess.run(["git", "worktree", "add", str(wt2), rev1], cwd=repo, check=True, capture_output=True)

    a_main = CppSemanticAdapter()
    t_main = a_main._get_or_parse_tree(repo / "app.cpp", "app.cpp", repo)
    a_wt = CppSemanticAdapter()
    t_wt = a_wt._get_or_parse_tree(wt2 / "app.cpp", "app.cpp", wt2)
    assert [fn.name for fn in t_main.free_functions] == ["rev_two"]
    assert [fn.name for fn in t_wt.free_functions] == ["rev_one"]

    # Checkout rev1 in primary repo
    subprocess.run(["git", "checkout", rev1], cwd=repo, check=True, capture_output=True)
    a_main_after = CppSemanticAdapter()
    t_main_after = a_main_after._get_or_parse_tree(repo / "app.cpp", "app.cpp", repo)
    assert [fn.name for fn in t_main_after.free_functions] == ["rev_one"]


def test_cpp_tree_cache_invalidates_on_defines_and_macro_context(tmp_path: Path) -> None:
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

    # Macro namespace context change
    ns_src = tmp_path / "ns.cpp"
    ns_src.write_text("MY_NS_BEGIN\nvoid ns_fn() {}\nMY_NS_END\n", encoding="utf-8")
    a3 = CppSemanticAdapter()
    t3 = a3._get_or_parse_tree(ns_src, "ns.cpp", tmp_path)
    assert t3.free_functions[0].qualified_name == "ns_fn"

    a4 = CppSemanticAdapter()
    a4._project_macro_open_ns["MY_NS_BEGIN"] = ["custom_ns"]
    a4._project_macro_close_ns["MY_NS_END"] = 1
    t4 = a4._get_or_parse_tree(ns_src, "ns.cpp", tmp_path)
    assert t4.free_functions[0].qualified_name == "custom_ns::ns_fn"


def test_cpp_tree_cache_concurrent_queries_and_edits(tmp_path: Path) -> None:
    """Concurrent readers and file mutations must not corrupt cache state or raise."""
    _CPP_TREE_CACHE.clear()
    hdr, src = _write_sample_repo(tmp_path, fn_name="conc_0")

    def reader(idx: int) -> list[str]:
        adapter = CppSemanticAdapter()
        tree = adapter._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
        return [f.name for f in tree.free_functions]

    def writer(idx: int) -> None:
        tmp_f = tmp_path / "src" / f"widget.cpp.tmp.{idx}"
        tmp_f.write_text(
            '#include "widget.hpp"\n'
            f"void conc_{idx}(ui::Widget& w) {{\n"
            "    w.render();\n"
            "}\n",
            encoding="utf-8",
        )
        os.replace(tmp_f, src)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = []
        for i in range(40):
            futs.append(pool.submit(reader, i))
            if i % 5 == 0:
                futs.append(pool.submit(writer, i))
        for fut in futs:
            res = fut.result()
            if res is not None:
                assert len(res) == 1 and res[0].startswith("conc_")

    # Final read after all writers complete must reflect current disk content
    final_expected = "conc_35"
    adapter_final = CppSemanticAdapter()
    t_final = adapter_final._get_or_parse_tree(src, "src/widget.cpp", tmp_path)
    assert [f.name for f in t_final.free_functions] == [final_expected]


def test_cpp_tree_cache_lru_and_byte_bounds(tmp_path: Path) -> None:
    cache = BoundedCppTreeCache(maxsize=2, max_bytes=4096, max_entry_bytes=2048, multiplier=1)
    dummy = CppFileTree(file_rel="a.cpp")
    k1 = BoundedCppTreeCache.make_key(tmp_path / "a.cpp", "a.cpp", hashlib.sha256(b"1").digest(), None, {}, {})
    k2 = BoundedCppTreeCache.make_key(tmp_path / "b.cpp", "b.cpp", hashlib.sha256(b"2").digest(), None, {}, {})
    k3 = BoundedCppTreeCache.make_key(tmp_path / "c.cpp", "c.cpp", hashlib.sha256(b"3").digest(), None, {}, {})
    k_big = BoundedCppTreeCache.make_key(tmp_path / "big.cpp", "big.cpp", hashlib.sha256(b"big").digest(), None, {}, {})

    cache.put(k1, dummy, {"M": ["ns1"]}, {"E": 1}, source_bytes_len=1024)
    cache.put(k2, dummy, {}, {}, source_bytes_len=1024)
    got1 = cache.get(k1)  # refresh k1
    assert got1 is not None
    # Mutating returned macro dict must not mutate cached copy
    got1[1]["M"].append("mutated")
    assert cache.get(k1)[1]["M"] == ["ns1"]

    cache.put(k3, dummy, {}, {}, source_bytes_len=1024)  # evicts k2
    assert cache.get(k2) is None
    assert cache.get(k1) is not None
    assert cache.get(k3) is not None
    assert cache.stats["evictions"] == 1
    assert cache.stats["bytes_used"] <= 4096

    # Oversized entry must be rejected without evicting existing entries
    cache.put(k_big, dummy, {}, {}, source_bytes_len=4096)
    assert cache.get(k_big) is None
    assert cache.stats["oversized_rejections"] == 1
