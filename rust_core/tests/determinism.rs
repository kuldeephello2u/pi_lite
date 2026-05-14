use std::path::PathBuf;

use petgraph::Direction;
use pi_core_lite::graph::{EdgeKind, EdgeMetadata, GraphEngine};
use pi_core_lite::query::query_budget::QueryBudget;

fn engine_with_basic_graph() -> GraphEngine {
    let root = PathBuf::from(".");
    let mut engine = GraphEngine::new(root.clone(), root);

    let a = engine.get_or_create_node("svc.a");
    let b = engine.get_or_create_node("svc.b");
    let c = engine.get_or_create_node("svc.c");

    engine.add_edge_dedup(a, b, EdgeMetadata::new(EdgeKind::Call, 1.0));
    engine.add_edge_dedup(b, c, EdgeMetadata::new(EdgeKind::Call, 1.0));

    engine
}

#[test]
fn trace_order_is_stable_for_same_graph_and_budget() {
    let engine = engine_with_basic_graph();
    let mut budget = QueryBudget::default();
    budget.max_depth = 4;
    budget.max_nodes = 16;
    budget.max_expansions = 16;

    let first = engine.get_trace_readonly("svc.a".to_string(), &budget);
    let second = engine.get_trace_readonly("svc.a".to_string(), &budget);

    assert_eq!(first, second);
    assert_eq!(first, vec!["svc.a".to_string(), "svc.b".to_string(), "svc.c".to_string()]);
}

#[test]
fn dependency_neighbors_are_stable() {
    let engine = engine_with_basic_graph();

    let outgoing = engine.get_neighbors("svc.a", EdgeKind::Call, Direction::Outgoing);
    let incoming = engine.get_neighbors("svc.c", EdgeKind::Call, Direction::Incoming);

    assert_eq!(outgoing, vec!["svc.b".to_string()]);
    assert_eq!(incoming, vec!["svc.b".to_string()]);
}

#[test]
fn inspect_file_readonly_is_repeatable() {
    let temp = tempfile::tempdir().expect("tempdir");
    let file = temp.path().join("service.py");
    std::fs::write(&file, "def a():\n    b()\n").expect("fixture write");

    let mut engine = GraphEngine::new(temp.path().to_path_buf(), temp.path().to_path_buf());
    let file_key = GraphEngine::canonical_file_key(&file);
    engine.file_symbols.insert(file_key, vec!["svc.a".to_string()]);

    let a = engine.get_or_create_node("svc.a");
    let b = engine.get_or_create_node("svc.b");
    engine.add_edge_dedup(a, b, EdgeMetadata::new(EdgeKind::Call, 1.0));

    let first = engine.inspect_file_readonly(file.to_string_lossy().as_ref());
    let second = engine.inspect_file_readonly(file.to_string_lossy().as_ref());

    assert_eq!(first, second);
    assert_eq!(first["symbols"][0], "svc.a");
    assert_eq!(first["outgoing_calls"][0]["callee"], "svc.b");
}
