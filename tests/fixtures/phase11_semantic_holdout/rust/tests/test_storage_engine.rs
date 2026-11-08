use phase11_semantic_holdout_rust::engine::storage::MemoryEngine;
use phase11_semantic_holdout_rust::engine::sync::{DatabaseSync, sync_generic, sync_dyn};
use phase11_semantic_holdout_rust::flush_storage;

#[test]
fn test_direct_sync() {
    let mut engine = MemoryEngine::new(1024);
    let mut sync = DatabaseSync::new(&mut engine);
    let res = sync.sync_now().unwrap();
    assert_eq!(res, 1024);
}

#[test]
fn test_generic_and_dyn_dispatch() {
    let mut engine = MemoryEngine::new(512);
    assert_eq!(sync_generic(&mut engine).unwrap(), 512);

    let mut engine2 = MemoryEngine::new(256);
    assert_eq!(sync_dyn(&mut engine2).unwrap(), 256);
}

#[test]
fn test_macro_flush() {
    let mut engine = MemoryEngine::new(128);
    let res = flush_storage!(engine).unwrap();
    assert_eq!(res, 128);
}
