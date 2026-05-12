# Pi Lite Kernel Invariants

This document defines the invariantsal constraints for Pi Lite's D2 evolution.
It is the reference for changes that affect persistence, replay, integrity_monitoring,
compaction, repair, introspection, or semantic authority.

D2 is survivability infrastructure for a causally verifiable semantic state
machine. Its purpose is to prevent invisible degradation by making divergence
observable, repair supervised, compaction pressure-aware, and adaptation
inspectable.

## Mission

Pi Lite must preserve continuity of trustworthy semantic state over time.

The D2 runtime is not judged by semantic sophistication alone. It is judged by
whether it can keep its state reproducible, explainable, observable, and
operator-trustworthy under continuous codebase churn.

## Invariantsal Invariants

### 1. No Silent Divergence

Silent divergence is worse than crashes.

Every persisted semantic state must be independently reconstructable and
comparable. If the active graph, replayed delta chain, Merkle lineage, or
shadow reconstruction disagrees, the runtime must surface the inconsistency as
an observable divergence event.

Required properties:

- Semantic state has an independently reproducible reconstruction path.
- IntegrityMonitoring checks compare active state against shadow reconstruction.
- Merkle roots and subtree identities are suitable for drift localization.
- Divergence emits enough evidence to inspect what was expected, what was
  observed, and where the mismatch begins.

Forbidden failure mode:

- The runtime continues serving apparently authoritative semantic state after
  internal reconstruction can no longer reproduce it.

### 2. No Autonomous Repair Publication

Detection is allowed. Localization is allowed. Replay simulation is allowed.
Repair proposal generation is allowed.

Autonomous repair publication is forbidden in D2.

Any repair that mutates published semantic authority requires explicit operator
approval. The runtime may prepare a candidate reconstruction, estimate cost,
score confidence, and explain ancestry, but it must not publish the repair as
truth without supervision.

Required properties:

- Repair proposals are queued separately from published state.
- MCP repair tools expose proposals as operator decisions, not autopilot paths.
- Proposal output includes affected subtree, replay cost, confidence, ancestry,
  and expected publication effect.
- Declined or deferred proposals remain auditable.

Forbidden failure mode:

- The substrate rewrites its own semantic truth into internal consistency
  without external approval.

### 3. Pressure-Based Compaction

Compaction must be governed by operational pressure, not arbitrary generation
counts.

The runtime should compact when replay economics, entropy, amplification, or
latency indicate that continuity is becoming expensive or fragile.

Required pressure signals:

- Replay reconstruction latency.
- Delta chain length and cumulative replay cost.
- Subtree churn entropy.
- CAS reuse ratio.
- Read, write, and space amplification.
- Divergence frequency and integrity_monitoring confidence.

Required properties:

- Compaction decisions emit the pressure inputs that caused them.
- Time-based or count-based thresholds may exist only as fallback guardrails.
- The runtime can explain why compaction happened now instead of later.
- The operator can inspect degradation trends before compaction becomes urgent.

Forbidden failure mode:

- The runtime waits for a fixed counter while replay latency or semantic entropy
  has already crossed a dangerous threshold.

### 4. No Opaque Adaptation

Every adaptive behavior must remain explainable and inspectable.

This includes repair proposals, compaction decisions, replay reconstruction,
credibility shifts, suppression escalation, subtree eviction, deduplication
choices, and authority changes.

Required properties:

- Adaptation emits structured telemetry with reason, inputs, decision, and
  effect.
- Operator tools can inspect historical adaptation events.
- Confidence changes and suppression decisions are attributable to concrete
  evidence.
- The runtime can explain why its behavior differs from a previous generation.

Forbidden failure mode:

- The system adapts internally while operators can no longer reconstruct why it
  behaves differently than it did before.

## Operational Laws

### IntegrityMonitoring Principle

Silent divergence is worse than crashes. Observable inconsistency is the
substrate's insurance policy. Every authority-bearing layer should have an
independent verifier that reconstructs truth and compares it with published
state. If Pi Lite can detect divergence, it can recover from it. If it cannot
detect divergence, it is operating blind.

### Supervised Publication Principle

Publication is an authority boundary. D2 may propose reconstructed truth, but
only an operator may promote a repair proposal into published authority.

### Structural Observability Principle

Observability is part of correctness. Runtime health, replay timelines,
Merkle ancestry, divergence traces, truth pressure, and compaction pressure are
not debugging garnish. They are how the kernel communicates its operational
state.

### Replay Economics Principle

Replay cost is a first-class health signal. A delta chain that is correct but
too expensive to reconstruct is operationally degraded. Compaction strategy must
track the economics of maintaining truth.

## Truth Pressure Telemetry

Any operation that verifies, reconstructs, deduplicates, repairs, or compacts
semantic state should emit a truth pressure event.

Core event sources:

- IntegrityMonitoring shadow-index checks.
- Delta replay reconstruction.
- Merkle verification.
- CAS deduplication lookups.
- Repair simulation.
- Compaction policy evaluation.

Useful event fields:

- `operation`
- `generation_id`
- `symbol_id` or subtree identifier
- `latency_ms`
- `depth`
- `reuse_count`
- `replay_cost_ms`
- `confidence`
- `entropy`
- `amplification`
- `decision`
- `reason`

Truth pressure exists to answer: is the kernel approaching instability before
it fails?

## Introspection Guarantees

Operator-facing introspection is mandatory for D2.

The MCP and dashboard surface should support:

- Symbol evolution timelines.
- Replay timelines.
- Divergence traces showing expected versus observed state.
- Merkle ancestry maps for reused subtrees.
- Compaction pressure reports.
- Truth pressure reports.
- Repair proposal inspection and approval history.

The `inspect_state` family of tools is architectural infrastructure. It is the
operator's window into the kernel's belief system.

## Rejection Test

Any D2 change should be rejected or deferred unless it improves at least one of:

- Survivability.
- Observability.
- Trust continuity.
- Replay economics.
- Supervised recoverability.

Semantic cleverness is not enough. D2 exists to prevent invisible degradation.
