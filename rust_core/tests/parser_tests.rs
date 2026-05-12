use pi_core_lite::indexing::parsers::rust::RustAdapter;
use pi_core_lite::indexing::parsers::LanguageAdapter;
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
