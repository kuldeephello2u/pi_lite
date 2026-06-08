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

#[test]
fn test_dart_riverpod_provider_extraction_stability() {
    use pi_core_lite::indexing::parsers::dart::DartAdapter;
    use pi_core_lite::indexing::parsers::LanguageAdapter;
    let adapter = DartAdapter;
    
    // File 1: provider.dart
    let provider_src = r#"
        final authProvider = Provider<AuthService>((ref) => AuthService());
    "#;
    
    // File 2: consumer.dart
    let consumer_src = r#"
        class MyWidget extends ConsumerWidget {
          @override
          Widget build(BuildContext context, WidgetRef ref) {
            final auth = ref.watch(authProvider);
            return Container();
          }
        }
    "#;
    
    let mut parser = tree_sitter::Parser::new();
    parser.set_language(&adapter.tree_sitter_language()).unwrap();
    
    let provider_tree = parser.parse(provider_src, None).unwrap();
    let consumer_tree = parser.parse(consumer_src, None).unwrap();
    
    let provider_symbols = adapter.extract_symbols(&provider_tree, provider_src, "lib/provider.dart");
    let consumer_calls = adapter.extract_calls(&consumer_tree, consumer_src, "lib/consumer.dart");
    
    // Assert provider symbol exists
    let provider_sym = provider_symbols
        .iter()
        .find(|s| s.name == "authProvider")
        .expect("authProvider symbol not found");
    assert_eq!(provider_sym.kind, pi_shared::SymbolKind::Struct);
    
    // Assert consumer call edge exists pointing to authProvider
    let call_edge = consumer_calls
        .iter()
        .find(|c| c.callee.local_name.as_deref() == Some("authProvider"))
        .expect("Call edge to authProvider not found");
    assert_eq!(call_edge.caller_file, "lib/consumer.dart");
}

