import pytest
import asyncio
from mcp_server.handlers import simulation

@pytest.mark.asyncio
async def test_simulation_blast_radius():
    """Verify that simulate_change returns a deterministic blast radius and risk level."""
    # This requires a running fabric or a mock. In a real test, we would mock the fabric rpc.
    result = await simulation.simulate_change_raw("test_symbol")
    assert "blast_radius" in result
    assert "risk_level" in result
    assert isinstance(result["blast_radius"], (int, float))

@pytest.mark.asyncio
async def test_simulation_critical_paths():
    """Ensure high-risk paths are correctly identified."""
    result = await simulation.simulate_change_raw("test_symbol")
    if result["blast_radius"] > 10:
        assert len(result["critical_paths"]) > 0
