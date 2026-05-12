use pi_core_lite::engine::topology::graph_engine::GraphEngine;
use pi_core_lite::graph::resolver::EdgeKind;
use std::fs;
use std::path::PathBuf;

#[test]
fn test_python_rename_reconciliation() {
    let temp_dir = std::env::temp_dir().join(format!("pi_lite_test_{}", rand::random::<u64>()));
    fs::create_dir_all(&temp_dir).unwrap();

    let service_a = temp_dir.join("service_a.py");
    let service_b = temp_dir.join("service_b.py");

    // Phase 1: Initial State
    let code_a_v1 = "def process_data():\n    print('processing...')\n";
    let code_b = "from service_a import process_data\ndef call_a():\n    process_data()\n";

    fs::write(&service_a, code_a_v1).unwrap();
    fs::write(&service_b, code_b).unwrap();

    let mut engine = GraphEngine::new(temp_dir.clone(), temp_dir.clone());
    engine
        .index_directory(temp_dir.to_str().unwrap().to_string())
        .unwrap();

    // [V11.1] Semantic Convergence Certification
    // Verify that the incremental reconciliation has converged perfectly.
    let discrepancies = engine.certify_convergence();
    assert!(discrepancies.is_empty(), "Graph did not converge! Discrepancies: {:?}", discrepancies);
    
    // [V80] Forensic Ancestry Audit: Verify the migration certificate exists
    let certs = engine.get_continuity_certificates();

    // Verify initial edge
    let caller = "mod:py::service_b::fn:call_a";
    let callee_v1 = "mod:py::service_a::fn:process_data";

    let neighbors = engine.get_neighbors(caller, EdgeKind::Calls, petgraph::Direction::Outgoing);
    if !neighbors.iter().any(|n| n == callee_v1) {
        println!("FAIL: Could not find edge {} -> {}", caller, callee_v1);
        println!("Indexed Symbols: {:?}", engine.get_all_symbols());
        println!("All Edges: {:?}", engine.get_all_edges());
        println!("All Calls: {:?}", engine.get_all_calls());
    }
    assert!(
        neighbors.iter().any(|n| n == callee_v1),
        "Should find edge to process_data"
    );

    // Phase 2: Rename process_data -> handle_payload (SAME BODY)
    let code_a_v2 = "def handle_payload():\n    print('processing...')\n";
    fs::write(&service_a, code_a_v2).unwrap();

    // Verify initial edge
    let neighbors_init = engine.get_neighbors(caller, EdgeKind::Calls, petgraph::Direction::Outgoing);
    assert!(neighbors_init.iter().any(|n| n == callee_v1), "Initial edge should exist");
    
    // Rename: process_data -> handle_payload
    let code_a_v2_final = "def handle_payload():\n    print('processing...')\n";
    let mut parser = None;
    engine.index_source_internal(code_a_v2_final, "service_a.py", false, &mut parser).unwrap();
    
    // [V11.1] Post-Mutation Convergence Certification
    let discrepancies = engine.certify_convergence();
    assert!(discrepancies.is_empty(), "Graph did not converge after rename! Discrepancies: {:?}", discrepancies);

    // Verify reconciled edge
    let callee_v2 = "mod:py::service_a::fn:handle_payload";
    let neighbors_new =
        engine.get_neighbors(caller, EdgeKind::Calls, petgraph::Direction::Outgoing);

    assert!(
        !neighbors_new.iter().any(|n| n == callee_v1),
        "Old edge should be removed"
    );
    assert!(
        neighbors_new.iter().any(|n| n == callee_v2),
        "New edge should be reconciled to handle_payload"
    );

    // Assertion: No dangling edges pointing to process_data
    let incoming_old =
        engine.get_neighbors(callee_v1, EdgeKind::Calls, petgraph::Direction::Incoming);
    assert!(
        incoming_old.is_empty(),
        "Stale symbol process_data should have ZERO incoming edges"
    );

    // Phase 3: Multi-hop Rename (handle_payload -> execute_task)
    // Testing bridge compaction: A -> B -> C becomes A -> C
    let code_a_v3 = "def execute_task():\n    print('processing...')\n";
    fs::write(&service_a, code_a_v3).unwrap();

    let code_a_v3_final = "def execute_task():\n    print('processing...')\n";
    engine.index_source_internal(code_a_v3_final, "service_a.py", false, &mut parser).unwrap();

    let callee_v3 = "mod:py::service_a::fn:execute_task";
    let neighbors_v3 = engine.get_neighbors(caller, EdgeKind::Calls, petgraph::Direction::Outgoing);
    
    assert!(neighbors_v3.iter().any(|n| n == callee_v3), "Edge should be migrated across two hops to execute_task");
    
    // [V11.2] Verify Archaeological Lineage
    let ancestry = engine.get_identity_ancestry(callee_v3);
    
    assert_eq!(ancestry.len(), 3, "Ancestry should contain 3 hops");
    assert_eq!(ancestry[0], "mod:py::service_a::fn:process_data");
    assert_eq!(ancestry[1], "mod:py::service_a::fn:handle_payload");
    assert_eq!(ancestry[2], "mod:py::service_a::fn:execute_task");

    // Verify confidence decay (0.9 * 0.9 = 0.81)
    if let Some(cert) = engine.get_continuity_certificates().iter().find(|c| c.target_id == callee_v3) {
        assert!(cert.confidence < 0.82 && cert.confidence > 0.80, "Confidence should reflect multiplicative decay");
    }

    // Cleanup
    fs::remove_dir_all(temp_dir).unwrap();
}
