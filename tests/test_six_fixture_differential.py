"""tests/test_six_fixture_differential.py: Test for the six canonical cross-language fixtures."""
from __future__ import annotations

import pytest
from scripts.verify_six_fixture_canonical_differential import (
    EXPECTED_SINGLE_FILE_FIXTURES,
    ARCHETYPE_FIXTURES,
    verify_single_file_fixture,
    verify_archetype_fixture,
)


@pytest.mark.parametrize("name", list(EXPECTED_SINGLE_FILE_FIXTURES.keys()))
def test_single_file_language_fixtures(name: str):
    cfg = EXPECTED_SINGLE_FILE_FIXTURES[name]
    res = verify_single_file_fixture(name, cfg)
    assert res["exact_match"] is True
    assert res["f1_score"] == 1.0
    assert len(res["false_positives"]) == 0
    assert len(res["false_negatives"]) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("cfg", ARCHETYPE_FIXTURES, ids=[c["id"] for c in ARCHETYPE_FIXTURES])
async def test_archetype_fixtures(cfg):
    res = await verify_archetype_fixture(cfg)
    assert res["exact_match"] is True
    assert res["services_f1"] == 1.0
    assert res["routes_f1"] == 1.0
    assert res["db_macro_f1"] == 1.0
    assert res["event_fanout_f1"] in (1.0, None)

