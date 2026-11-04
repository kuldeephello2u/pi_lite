"""
Tests for search_graph qualified-name pattern matching (Issue 2).

Validates:
1. CertifiedStateBundle.* matches qualified methods and class.
2. CertifiedStateBundle.verify_integrity matches exact method.
3. verify_integrity preserves existing name search.
4. Same class name in different packages (no cross-package leakage).
5. label="Method" returns methods only.
6. No matching qualified name returns genuine empty result (no BM25 fallback).
7. Result limits and truncation (has_more).
8. Deterministic result ordering.
9. FastMCP tool handler search_graph integration.
"""

import json
import pytest
from pathlib import Path

from mcp_server.cbm_client import CBMClient
from mcp_server.server import search_graph

WS = "/home/kuldeep/Desktop/code/listing_engine"
PROJECT_ID = "home-kuldeep-Desktop-code-listing_engine"
DB_PATH = Path.home() / ".cache" / "codebase-memory-mcp" / f"{PROJECT_ID}.db"

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="Live CBM database required for search_graph tests")


@pytest.mark.asyncio
async def test_search_graph_dotted_class_wildcard():
    client = CBMClient()
    res = await client.execute("search_graph", {
        "name_pattern": "CertifiedStateBundle.*",
        "workspace": WS,
    })
    assert res.get("total") >= 12
    results = res.get("results", [])
    names = [r["name"] for r in results]
    assert "CertifiedStateBundle" in names
    assert "verify_integrity" in names
    assert "_hash_payload" in names
    # Verify all qualified names contain CertifiedStateBundle
    for r in results:
        assert "CertifiedStateBundle" in r["qualified_name"]


@pytest.mark.asyncio
async def test_search_graph_exact_method_qualified():
    client = CBMClient()
    res = await client.execute("search_graph", {
        "name_pattern": "CertifiedStateBundle.verify_integrity",
        "workspace": WS,
    })
    assert res.get("total") == 1
    results = res.get("results", [])
    assert results[0]["name"] == "verify_integrity"
    assert "CertifiedStateBundle.verify_integrity" in results[0]["qualified_name"]
    assert results[0]["file_path"] == "catalog/regulatory/certified_state.py"


@pytest.mark.asyncio
async def test_search_graph_preserves_simple_name_search():
    client = CBMClient()
    # verify_integrity without dot should use standard CBM name_pattern matching
    res = await client.execute("search_graph", {
        "name_pattern": "^verify_integrity$",
        "workspace": WS,
    })
    assert res.get("total") >= 5
    results = res.get("results", [])
    for r in results:
        assert r["name"] == "verify_integrity"


@pytest.mark.asyncio
async def test_search_graph_no_cross_package_leakage():
    client = CBMClient()
    # Search for ListingStatus specifically in catalog.core.models
    res_core = await client.execute("search_graph", {
        "name_pattern": "catalog.core.models.ListingStatus.*",
        "workspace": WS,
    })
    assert res_core.get("total") >= 1
    for r in res_core.get("results", []):
        assert "catalog.core.models.ListingStatus" in r["qualified_name"]
        assert "catalog.history.models" not in r["qualified_name"]

    # Search for ListingStatus specifically in catalog.history.models
    res_hist = await client.execute("search_graph", {
        "name_pattern": "catalog.history.models.ListingStatus.*",
        "workspace": WS,
    })
    assert res_hist.get("total") >= 1
    for r in res_hist.get("results", []):
        assert "catalog.history.models.ListingStatus" in r["qualified_name"]
        assert "catalog.core.models" not in r["qualified_name"]


@pytest.mark.asyncio
async def test_search_graph_label_filtering_method_only():
    client = CBMClient()
    res = await client.execute("search_graph", {
        "name_pattern": "CertifiedStateBundle.*",
        "label": "Method",
        "workspace": WS,
    })
    assert res.get("total") == 11
    results = res.get("results", [])
    # Class node must NOT be in results when label="Method"
    assert "CertifiedStateBundle" not in [r["name"] for r in results]
    for r in results:
        assert r["label"] == "Method"


@pytest.mark.asyncio
async def test_search_graph_non_existent_returns_empty_without_bm25():
    client = CBMClient()
    res = await client.execute("search_graph", {
        "name_pattern": "NonExistentClassXYZ123.*",
        "workspace": WS,
    })
    # Must return genuine empty result, never hallucinated BM25 fuzzy matches
    assert res.get("total") == 0
    assert res.get("results") == []
    assert res.get("has_more") is False


@pytest.mark.asyncio
async def test_search_graph_limit_and_truncation():
    client = CBMClient()
    limit = 5
    res = await client.execute("search_graph", {
        "name_pattern": "CertifiedStateBundle.*",
        "limit": limit,
        "workspace": WS,
    })
    assert res.get("total") == limit
    assert len(res.get("results", [])) == limit
    assert res.get("has_more") is True


@pytest.mark.asyncio
async def test_search_graph_deterministic_ordering():
    client = CBMClient()
    res1 = await client.execute("search_graph", {
        "name_pattern": "CertifiedStateBundle.*",
        "workspace": WS,
    })
    res2 = await client.execute("search_graph", {
        "name_pattern": "CertifiedStateBundle.*",
        "workspace": WS,
    })
    names1 = [r["name"] for r in res1.get("results", [])]
    names2 = [r["name"] for r in res2.get("results", [])]
    assert names1 == names2


@pytest.mark.asyncio
async def test_search_graph_mcp_server_tool_handler():
    # Test via FastMCP server wrapper
    raw_res = await search_graph(name_pattern="CertifiedStateBundle.verify_integrity")
    parsed = json.loads(raw_res)
    assert parsed["insight"]["risk"] == "low"
    data = parsed["data"]
    assert data["total"] == 1
    assert data["results"][0]["name"] == "verify_integrity"


@pytest.mark.asyncio
async def test_search_graph_regex_metacharacters():
    """Verify regex metacharacters in class/pattern do not cause syntax errors or unintended matching."""
    client = CBMClient()
    for pat in ["Foo(Bar).*", "Dict[str, int].get", "A+B.c", "Invalid?Pattern.*"]:
        res = await client.execute("search_graph", {
            "name_pattern": pat,
            "workspace": WS,
        })
        assert isinstance(res, dict)
        assert res.get("total") == 0
        assert res.get("results") == []

