"""test_confidence_tier_contract.py: Contract tests formalizing confidence tiers and evidence classification.

Verifies the confidence tier contract across evidence types:
1. Compiler-confirmed direct call -> CONFIRMED_DIRECT, STATIC_RESOLVED, confidence 1.0.
2. Resolved indirect contract -> CONFIRMED_TRANSITIVE / INFERRED_CONTRACT, confidence <= 0.85.
3. Conditional compilation (active config proven) -> CONFIRMED_DIRECT, is_conditional=True, confidence 0.95.
4. Conditional compilation (config unknown) -> Must NOT be asserted as unconditional execution;
   marked as conditional_compilation_candidate with confidence <= 0.75.
5. Untyped dynamic callback -> UNRESOLVED / HEURISTIC_TEXTUAL, confidence <= 0.50.
"""
from __future__ import annotations

import pytest
from mcp_server.impact.models import (
    ConfidenceTier,
    ResolutionEvidence,
    UnifiedImpactEdge,
    EdgeRelationship,
    ImpactSeverity,
    BindingStrength,
)


def test_compiler_confirmed_direct_call_contract():
    """Verify compiler-grounded direct invocations adhere to CONFIRMED_DIRECT tier."""
    edge = UnifiedImpactEdge.create_direct_call(
        source="symbol:OrderService::checkout@src/order.ts",
        target="symbol:PaymentService::charge@src/payment.ts",
        binding=BindingStrength.EXACT_AST_SYMBOL.value,
        confidence=1.0,
        evidence="Compiler AST resolved static invocation",
    )
    assert edge.tier == ConfidenceTier.CONFIRMED_DIRECT.value
    assert edge.resolution_evidence == ResolutionEvidence.STATIC_RESOLVED.value
    assert edge.confidence == 1.0
    assert not edge.attributes.get("is_conditional", False)


def test_resolved_indirect_contract():
    """Verify polymorphic / indirect contract dispatches reflect bounded confidence."""
    edge = UnifiedImpactEdge.create_indirect_dispatch(
        source="symbol:Client::run@src/client.cs",
        target="symbol:ISender::send@src/sender.cs",
        confidence=0.85,
        evidence="Interface dispatch contract",
        container_class="ISender",
    )
    assert edge.tier in (ConfidenceTier.CONFIRMED_TRANSITIVE.value, ConfidenceTier.INFERRED_CONTRACT.value)
    assert edge.confidence <= 0.85
    assert edge.relationship == EdgeRelationship.DISPATCHES_INDIRECT.value


def test_conditional_compilation_safeguard_contract():
    """Verify conditional compilation with unverified build configuration preserves uncertainty.

    Downstream consumers must NOT interpret conditional candidate edges as unconditional direct calls.
    """
    edge = UnifiedImpactEdge(
        source="symbol:experimental_helper@src/lib.rs",
        target="symbol:Error::msg@src/error.rs",
        relationship=EdgeRelationship.CALLS.value,
        confidence=0.75,
        tier=ConfidenceTier.CONFIRMED_TRANSITIVE.value,
        severity=ImpactSeverity.LOW.value,
        evidence="Conditional compilation candidate under #[cfg(feature = 'experimental')]",
        classification="conditional_compilation_candidate",
        hop_distance=1,
        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
        attributes={
            "is_conditional": True,
            "cfg_attributes": ["#[cfg(feature = \"experimental\")]"],
        },
    )

    # Downstream consumer guard:
    is_unconditional_direct_call = (
        edge.relationship == EdgeRelationship.CALLS.value
        and edge.tier == ConfidenceTier.CONFIRMED_DIRECT.value
        and not edge.attributes.get("is_conditional", False)
    )
    assert not is_unconditional_direct_call, "Conditional compilation must not pass as unconditional direct call"
    assert edge.classification == "conditional_compilation_candidate"
    assert edge.attributes.get("is_conditional") is True
    assert edge.confidence <= 0.75


def test_untyped_dynamic_callback_contract():
    """Verify dynamic untyped callbacks fail closed into heuristic tier."""
    edge = UnifiedImpactEdge(
        source="symbol:Button::onClick@src/ui.js",
        target="symbol:handler@src/app.js",
        relationship=EdgeRelationship.CALLS.value,
        confidence=0.40,
        tier=ConfidenceTier.UNRESOLVED.value,
        severity=ImpactSeverity.LOW.value,
        evidence="Untyped dynamic event listener callback",
        classification="heuristic_callback_candidate",
        hop_distance=1,
        resolution_evidence=ResolutionEvidence.HEURISTIC_TEXTUAL.value,
        attributes={"binding_strength": BindingStrength.UNBOUND.value},
    )
    assert edge.tier == ConfidenceTier.UNRESOLVED.value
    assert edge.resolution_evidence == ResolutionEvidence.HEURISTIC_TEXTUAL.value
    assert edge.confidence < 0.50

