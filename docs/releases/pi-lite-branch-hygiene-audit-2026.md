# Pi Lite: Branch Hygiene Audit (May 2026)

This audit classifies the current branches in the Pi Lite repository to identify stale or merged candidates for archival.

## Status: Merged / Stale (0 Ahead of main)
These branches have no new commits relative to the current `main` and are candidates for archival/deletion.

- `audit/observability-dashboard-recovery`
- `feature/graph-scale-optimizations`
- `feature/incremental-graph-state`
- `feature/microservice-topology`
- `local/release-v0.4`
- `local/test-adapters-registry`
- `local/test-impact-cache`
- `local/test-invalidation-engine`
- `local/test-security-topology`
- `local/test-telemetry`
- `origin/hardening/invariant-scale-corruption`
- `origin/restore/adapters-registry`
- `origin/restore/impact-cache`
- `origin/restore/invalidation-engine`
- `origin/restore/security-topology`
- `origin/restore/telemetry`

## Status: Diverged / Active Reference
These branches contain commits not yet in `main` but are significantly behind in other areas.

- **`feature/agent-observability-dashboard`**: Ahead 22, Behind 178. Contains the full original dashboard work, most of which was cherry-picked into `main`.
- **`integration/microservice-topology`**: Ahead 1, Behind 224.
- **`local/test-production-hardening`**: Ahead 1, Behind 192.
- **`origin/restore/legacy-reconciliation`**: Ahead 1, Behind 220. (Source of `docs/legacy_feature_reconciliation.md`).

## Recommendation
- Do not delete any branches yet.
- Keep `feature/agent-observability-dashboard` as the primary reference for legacy UI work.
- Use `main` as the only source for production deployment.
