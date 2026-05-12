use pi_core_lite::adapters::rust::RustAdapter;
use pi_core_lite::adapters::LanguageAdapter;
use tree_sitter::Parser;

#[test]
fn test_rust_symbol_extraction_stability() {
    let adapter = RustAdapter;
    let src = r#"
        pub struct User { id: u64 }
        
        /// @pi-contract out api::login
        pub fn login(u: User) -> bool { true }
    "#;

    let mut parser = Parser::new();
    parser
        .set_language(&adapter.tree_sitter_language())
        .unwrap();
    let tree = parser.parse(src, None).unwrap();

    let symbols = adapter.extract_symbols(&tree, src, "test.rs");

    assert!(
        symbols.len() >= 2,
        "Expected at least 2 symbols (User and login)"
    );

    let login_sym = symbols
        .iter()
        .find(|s| s.name == "login")
        .expect("Login symbol not found");
    assert_eq!(login_sym.kind, pi_shared::SymbolKind::Function);

    let user_sym = symbols
        .iter()
        .find(|s| s.name == "User")
        .expect("User symbol not found");
    assert_eq!(user_sym.kind, pi_shared::SymbolKind::Struct);

    println!(
        "[Parser-Test] Extraction Stable: {} symbols found",
        symbols.len()
    );
}

#[test]
fn test_rust_contract_inference() {
    let adapter = RustAdapter;
    let src = r#"
        /// @pi-contract out api::login
        pub fn login() {}
        
        pub fn api_get_status() {}
    "#;

    let mut parser = Parser::new();
    parser
        .set_language(&adapter.tree_sitter_language())
        .unwrap();
    let tree = parser.parse(src, None).unwrap();

    let contracts = adapter.extract_contracts(&tree, src, "test.rs");

    assert!(contracts.len() >= 2, "Expected at least 2 contracts");

    // Explicit
    let explicit = contracts
        .iter()
        .find(|c| c.id.symbol_id == "api::login")
        .expect("Explicit contract not found");
    assert_eq!(explicit.schema_source, pi_shared::SchemaSource::Annotated);

    // Inferred
    let inferred = contracts
        .iter()
        .find(|c| c.id.symbol_id.contains("api_get_status"))
        .expect("Inferred contract not found");
    assert_eq!(inferred.schema_source, pi_shared::SchemaSource::Inferred);
}

#[test]
fn test_rust_stable_path_identity() {
    let adapter = RustAdapter;
    let src1 = r#"
        pub struct User { id: u64 }
        pub fn login(u: User) -> bool { true }
    "#;
    let src2 = r#"
        // Content shift at the top
        // More comments...
        pub struct User { id: u64 }
        pub fn login(u: User) -> bool { true }
    "#;

    let mut parser = Parser::new();
    parser
        .set_language(&adapter.tree_sitter_language())
        .unwrap();

    let tree1 = parser.parse(src1, None).unwrap();
    let chunks1 = adapter.extract_chunks(&tree1, src1, "test.rs");

    let tree2 = parser.parse(src2, None).unwrap();
    let chunks2 = adapter.extract_chunks(&tree2, src2, "test.rs");

    let login_chunk1 = chunks1
        .iter()
        .find(|c| c.name == "login")
        .expect("login chunk 1 not found");
    let login_chunk2 = chunks2
        .iter()
        .find(|c| c.name == "login")
        .expect("login chunk 2 not found");

    // [V2.4] Assert StablePath is identical across content shifts
    assert_eq!(
        login_chunk1.id, login_chunk2.id,
        "StablePath must be identical across content shifts"
    );
    assert!(
        login_chunk1.id.contains("Fn:login"),
        "ID should contain hierarchical path"
    );

    // Assert Range is different (to prove it actually shifted physically)
    assert_ne!(
        login_chunk1.range.start, login_chunk2.range.start,
        "Physical range must have shifted"
    );

    println!(
        "[Parser-Test] StablePath Identity Verified: {}",
        login_chunk1.id
    );
}
