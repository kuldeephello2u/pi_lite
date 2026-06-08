use pi_core_lite::graph::{EdgeKind, EdgeMetadata, GraphEngine, InvalidationReason};
use tempfile::tempdir;

#[test]
fn test_symbol_id_stability() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    let id1 = engine.get_or_create_node("test_symbol");
    let id2 = engine.get_or_create_node("test_symbol");

    assert_eq!(id1, id2, "Symbol lookup must be idempotent");
    assert_eq!(engine.node_count(), 1);

    let resolved = engine.resolve_node(id1).expect("Should resolve");
    assert_eq!(resolved, "test_symbol");
}

#[test]
fn test_edge_deduplication() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    let n1 = engine.get_or_create_node("A");
    let n2 = engine.get_or_create_node("B");

    let meta = EdgeMetadata::new(EdgeKind::Call, 1.0);
    engine.add_edge_dedup(n1, n2, meta.clone());
    engine.add_edge_dedup(n1, n2, meta.clone());

    assert_eq!(
        engine.get_edge_count(),
        1,
        "Redundant edges must be deduplicated"
    );
}

#[test]
fn test_snapshot_reload_equivalence() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    // Populate engine
    let n1 = engine.get_or_create_node("A");
    let n2 = engine.get_or_create_node("B");
    engine.add_edge_dedup(n1, n2, EdgeMetadata::new(EdgeKind::Call, 1.0));

    // Save
    engine.save_checkpoint().expect("Save failed");

    // Create new engine and load
    let mut engine2 = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());
    engine2.load_checkpoint().expect("Load failed");

    assert_eq!(engine.node_count(), engine2.node_count());
    assert_eq!(engine.get_edge_count(), engine2.get_edge_count());
    assert_eq!(engine.symbol_table_len(), engine2.symbol_table_len());

    let res1 = engine2.resolve_node(n1).unwrap();
    let res2 = engine2.resolve_node(n2).unwrap();
    assert_eq!(res1, "A");
    assert_eq!(res2, "B");
}

#[test]
fn test_incremental_invalidation_cleanliness() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    let file_path = "test.rs";
    let file_key = GraphEngine::canonical_file_key(&root.path().join(file_path));

    // Simulate ownership
    let _n1 = engine.get_or_create_node("symbol_a");
    engine
        .file_symbols
        .insert(file_key.clone(), vec!["symbol_a".to_string()]);

    assert_eq!(engine.node_count(), 1);

    // Invalidate
    engine.invalidate_file_exact(
        root.path().join(file_path).to_str().unwrap(),
        InvalidationReason::FileChanged,
    );

    assert_eq!(
        engine.node_count(),
        0,
        "Node should be removed when file is invalidated"
    );
    assert!(
        engine.file_symbols.get(&file_key).is_none(),
        "Ownership record should be cleared"
    );
}

#[test]
fn test_symbol_to_file_rebuild_correctness() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    engine.file_symbols.insert("file_a.rs".to_string(), vec!["symbol_a".to_string()]);
    engine.file_symbols.insert("file_b.rs".to_string(), vec!["symbol_b".to_string()]);

    engine.rebuild_symbol_to_file_index();

    assert_eq!(engine.symbol_to_file.get("symbol_a").unwrap(), "file_a.rs");
    assert_eq!(engine.symbol_to_file.get("symbol_b").unwrap(), "file_b.rs");
}

#[test]
fn test_symbol_to_file_duplicate_determinism() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    engine.file_symbols.insert("file_b.rs".to_string(), vec!["symbol_dup".to_string()]);
    engine.file_symbols.insert("file_a.rs".to_string(), vec!["symbol_dup".to_string()]);

    engine.rebuild_symbol_to_file_index();

    assert_eq!(engine.symbol_to_file.get("symbol_dup").unwrap(), "file_a.rs");
}

#[test]
fn test_symbol_to_file_incremental_updates() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    let file_path = root.path().join("test_file.rs");
    let file_path_str = file_path.to_str().unwrap();
    let file_key = GraphEngine::canonical_file_key(&file_path);

    engine.file_symbols.insert(file_key.clone(), vec!["symbol_x".to_string()]);
    engine.rebuild_symbol_to_file_index();

    assert_eq!(engine.symbol_to_file.get("symbol_x").unwrap(), &file_key);

    engine.invalidate_file_exact(file_path_str, InvalidationReason::FileChanged);

    assert!(engine.symbol_to_file.get("symbol_x").is_none(), "Mapping must be cleared on file invalidation");
}

#[test]
fn test_snapshot_restore_rebuilds_symbol_to_file() {
    let root = tempdir().unwrap();
    let data = tempdir().unwrap();
    let mut engine = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());

    engine.file_symbols.insert("file_z.rs".to_string(), vec!["symbol_z".to_string()]);
    engine.rebuild_symbol_to_file_index();
    
    engine.save_checkpoint().expect("Save checkpoint failed");

    let mut engine2 = GraphEngine::new(root.path().to_path_buf(), data.path().to_path_buf());
    assert!(engine2.symbol_to_file.get("symbol_z").is_none());
    
    engine2.load_checkpoint().expect("Load checkpoint failed");
    assert_eq!(engine2.symbol_to_file.get("symbol_z").unwrap(), "file_z.rs");
}

