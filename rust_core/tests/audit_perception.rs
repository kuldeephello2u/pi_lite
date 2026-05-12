use pi_core_lite::adapters::rust::RustAdapter;
use pi_core_lite::adapters::LanguageAdapter;
use tree_sitter::Parser;

#[test]
fn test_rust_perception_accuracy() {
    let adapter = RustAdapter;
    let src = r#"
        pub struct Config { id: u64 }
        
        impl Config {
            pub fn get_id(&self) -> u64 { self.id }
        }
        
        pub enum Mode { Start, Stop }
        
        trait Life { fn run(&self); }
        
        /// @pi-contract out api::start
        pub fn start_system(c: Config) {}
    "#;

    // 1. Define expectations
    let expected_symbols = vec!["Config", "get_id", "Mode", "Life", "start_system"];

    // 2. Perform extraction
    let mut parser = Parser::new();
    parser
        .set_language(&adapter.tree_sitter_language())
        .unwrap();
    let tree = parser.parse(src, None).unwrap();
    let actual_symbols = adapter.extract_symbols(&tree, src, "audit.rs");

    // 3. Measure accuracy
    let mut matched = 0;
    for expected in &expected_symbols {
        if actual_symbols.iter().any(|s| s.name == *expected) {
            matched += 1;
        } else {
            println!("[Audit] MISSING symbol: {}", expected);
        }
    }

    let accuracy = (matched as f32) / (expected_symbols.len() as f32);
    println!(
        "[Audit] Perception Accuracy (Rust): {:.2}%",
        accuracy * 100.0
    );

    assert!(
        accuracy >= 0.8,
        "Perception accuracy dropped below 80% (Actual: {:.2}%)",
        accuracy * 100.0
    );
}
