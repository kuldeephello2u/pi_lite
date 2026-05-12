#!/usr/bin/env bash
# PI Lite Architecture Mapper (v4.9)

OUT="architecture.mmd"

echo "graph TD" > $OUT
echo "  subgraph Core" >> $OUT
echo "    governance[Governance Engine]" >> $OUT
echo "    policy[Policy VM]" >> $OUT
echo "  end" >> $OUT

echo "  subgraph Signals" >> $OUT
echo "    reputation[Reputation Domain]" >> $OUT
echo "    economics[Economics Domain]" >> $OUT
echo "    substrates[Substrates Domain]" >> $OUT
echo "  end" >> $OUT

echo "  subgraph Foundation" >> $OUT
echo "    stability[Stability/Persistence]" >> $OUT
echo "    infra[Infra/Telemetry]" >> $OUT
echo "    topology[Topology Domain]" >> $OUT
echo "  end" >> $OUT

# Connections
echo "  governance --> policy" >> $OUT
echo "  governance --> substrates" >> $OUT
echo "  governance --> reputation" >> $OUT
echo "  governance --> economics" >> $OUT
echo "  governance --> stability" >> $OUT

echo "  reputation --> infra" >> $OUT
echo "  economics --> infra" >> $OUT
echo "  substrates --> infra" >> $OUT
echo "  stability --> infra" >> $OUT

echo "  topology --> infra" >> $OUT

# Style
echo "  style governance fill:#f9f,stroke:#333,stroke-width:4px" >> $OUT
echo "  style policy fill:#bbf,stroke:#333,stroke-width:2px" >> $OUT

echo "Architecture map generated in $OUT"

# Boundary Enforcement Check
echo "Checking domain boundaries..."

# Rule: Reputation should NOT import Governance Engine
if grep -r "use crate::engine::governance::governance_engine" src/engine/reputation > /dev/null; then
    echo "❌ ARCHITECTURE VIOLATION: Reputation domain imports Governance Engine."
    exit 1
fi

# Rule: Economics should NOT import Governance Engine
if grep -r "use crate::engine::governance::governance_engine" src/engine/economics > /dev/null; then
    echo "❌ ARCHITECTURE VIOLATION: Economics domain imports Governance Engine."
    exit 1
fi

echo "✅ Domain boundaries verified."
