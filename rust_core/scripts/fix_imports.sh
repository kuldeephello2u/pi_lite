#!/bin/bash
# Fix PI Lite internal imports for v4.8 reorganization

REPLACEMENTS=(
    "governance:governance_engine governance_types governance_ledger governance_config judgment judgment_engine decision decision_engine decision_ledger"
    "substrates:predictor gating_controller causal_engine graph_integrity confidence confidence_engine root_cause adaptive_controller adaptive_coordinator"
    "stability:federated_types smoother persistence plugin_system federation federated_bus federated_debt federated_engine federated_worker gossip_queue peer_state"
    "reputation:actor_engine actor_trust"
    "economics:debt_engine test_economic_hardened"
    "topology_mod:topology graph_engine intent_graph intent_registry indexer inference ml_intent_shadow"
    "policy_mod:policy_engine policy_dsl policy_compiler policy_optimizer policy"
    "simulation_mod:attack_sim chaos_simulator simulation replay benchmark"
    "infra:metrics dashboard worker session_store registry reporting state_collector agent_loop builders snapshot_builder ssa_builder"
    "analysis:autonomy_engine coordination_engine coordination_layer cross_system_layer execution_engine flow_ranker safety_layer shadow_evaluator stability_layer symbolic_executor trace_engine logic_math logic_context logic_engine dataflow_graph ir_dataflow ip_engine emission_engine predictive_engine ranking rate_limiter rule_auditor fast_path context_engine federated_trust mutation"
)

for entry in "${REPLACEMENTS[@]}"; do
    domain="${entry%%:*}"
    modules="${entry#*:}"
    for mod in $modules; do
        echo "Fixing $mod -> $domain::$mod"
        # Use a regex that matches crate::engine::mod but NOT crate::engine::domain::mod
        # This prevents double-replacing.
        # We look for crate::engine::mod followed by :: or ; or { or space.
        sed -i "s|crate::engine::$mod\([:; {]\)|crate::engine::$domain::$mod\1|g" src/**/*.rs
    done
done
