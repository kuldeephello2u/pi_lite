use crate::ast_utils::get_node_text;
use crate::indexing::parsers::{AdapterCapabilities, LanguageAdapter};
use pi_shared::{
    AuthorityState, Call, CalleeRef, Cardinality, Channel, Contract, ContractId, ContractScope,
    Direction, InternalIRNode, Protocol, Range, SchemaSource, Symbol, SymbolKind,
    VerificationState,
};
use tree_sitter::{Language, Query, QueryCursor, Tree};

pub struct RustAdapter;

impl LanguageAdapter for RustAdapter {
    fn language(&self) -> &'static str {
        "Rust"
    }
    fn tree_sitter_language(&self) -> Language {
        tree_sitter_rust::language()
    }
    fn extensions(&self) -> &'static [&'static str] {
        &["rs"]
    }
    fn base_confidence(&self) -> f32 {
        1.0
    }
    fn capabilities(&self) -> AdapterCapabilities {
        AdapterCapabilities {
            has_schema: true,
            has_contracts: true,
            has_calls: true,
        }
    }

    fn extract_symbols(&self, tree: &Tree, src: &str, file: &str) -> Vec<Symbol> {
        let mut symbols = Vec::new();
        let query_str = r#"
            (function_item name: (identifier) @name body: (block) @body) @symbol
            (struct_item name: (type_identifier) @name) @symbol
            (enum_item name: (type_identifier) @name) @symbol
            (impl_item type: (type_identifier) @name) @symbol
        "#;

        let mut module_path = file.replace("/", "::").replace(".rs", "");
        if module_path.starts_with("::") {
            module_path = module_path[2..].to_string();
        }

        if let Ok(query) = Query::new(&self.tree_sitter_language(), query_str) {
            let mut cursor = QueryCursor::new();
            let matches = cursor.matches(&query, tree.root_node(), src.as_bytes());

            for m in matches {
                let mut name = String::new();
                let mut kind = SymbolKind::Unknown;
                let mut range = Range { start: 0, end: 0 };
                let mut body_range = None;

                for capture in m.captures {
                    let c_name = query.capture_names()[capture.index as usize];
                    if c_name == "name" {
                        name = get_node_text(capture.node, src).to_string();
                    } else if c_name == "body" {
                        body_range = Some(Range {
                            start: capture.node.start_byte(),
                            end: capture.node.end_byte(),
                        });
                    } else if c_name == "symbol" {
                        range = Range {
                            start: capture.node.start_byte(),
                            end: capture.node.end_byte(),
                        };
                        kind = match capture.node.kind() {
                            "function_item" => SymbolKind::Function,
                            "struct_item" => SymbolKind::Struct,
                            "enum_item" => SymbolKind::Struct,
                            "impl_item" => SymbolKind::Struct,
                            _ => SymbolKind::Unknown,
                        };
                    }
                }

                if !name.is_empty() {
                    let symbol_id = format!("{}::{}", module_path, name);

                    let mut sym = Symbol::new(
                        symbol_id,
                        name,
                        "Rust".to_string(),
                        kind,
                        file.to_string(),
                        range,
                        AuthorityState::Unverified,
                    );

                    if let Some(br) = body_range {
                        sym.body_range = Some(br.clone());
                    }

                    symbols.push(sym);
                }
            }
        }

        symbols
    }

    fn extract_chunks(
        &self,
        _tree: &Tree,
        _src: &str,
        _file: &str,
    ) -> Vec<crate::graph::SemanticChunk> {
        vec![]
    }

    fn extract_calls(&self, tree: &Tree, src: &str, file: &str) -> Vec<Call> {
        let mut calls = Vec::new();
        let query_str = r#"
            (call_expression function: (_) @fn_node) @call
        "#;

        if let Ok(query) = Query::new(&self.tree_sitter_language(), query_str) {
            let mut cursor = QueryCursor::new();
            let matches = cursor.matches(&query, tree.root_node(), src.as_bytes());

            for m in matches {
                let mut fn_name = String::new();
                let mut range = Range { start: 0, end: 0 };

                let fn_node = m
                    .captures
                    .iter()
                    .find(|c| query.capture_names()[c.index as usize] == "fn_node")
                    .map(|c| c.node);
                let call_node = m
                    .captures
                    .iter()
                    .find(|c| query.capture_names()[c.index as usize] == "call")
                    .map(|c| c.node);

                if let (Some(f), Some(c)) = (fn_node, call_node) {
                    let full_fn_path = get_node_text(f, src).to_string();
                    fn_name = full_fn_path
                        .split("::")
                        .last()
                        .unwrap_or(&full_fn_path)
                        .to_string();
                    range = Range {
                        start: c.start_byte(),
                        end: c.end_byte(),
                    };
                }

                let mut caller_name = String::new();
                if let Some(mut current) = call_node {
                    while let Some(parent) = current.parent() {
                        if parent.kind() == "function_item" || parent.kind() == "impl_item" {
                            // Find the name node or type node
                            let mut tc = parent.walk();
                            for child in parent.children(&mut tc) {
                                if child.kind() == "identifier" || child.kind() == "type_identifier"
                                {
                                    caller_name = get_node_text(child, src).to_string();
                                    break;
                                }
                            }
                            break;
                        }
                        current = parent;
                    }
                }

                let mut module_path = file.replace("/", "::").replace(".rs", "");
                if module_path.starts_with("::") {
                    module_path = module_path[2..].to_string();
                }

                let caller_id = if !caller_name.is_empty() {
                    format!("{}::{}", module_path, caller_name)
                } else {
                    module_path // Module level call
                };

                if !fn_name.is_empty() {
                    calls.push(Call {
                        caller: caller_id,
                        caller_file: file.to_string(),
                        callee: CalleeRef::new(None, Some(fn_name), None, None, None),
                        range,
                        confidence: 1.0,
                        edge_confidence: 1.0,
                        verification_status: VerificationState::Unresolved,
                        last_verified: 0,
                        reconfirmation_count: 0,
                        caller_schema: None,
                        response_expectation: None,
                        dynamic_uncertainty: false,
                        semantic_markers: vec![],
                        signal_conflict: false,
                        dynamic_risk_level: 0.0,
                    });
                }
            }
        }
        calls
    }

    fn extract_ir(&self, _tree: &Tree, _src: &str, _file: &str) -> Vec<InternalIRNode> {
        vec![]
    }

    fn extract_contracts(&self, tree: &Tree, src: &str, file: &str) -> Vec<Contract> {
        let mut contracts = Vec::new();
        // Extract trait-based contracts
        let query_str = r#"
            (trait_item name: (identifier) @name) @trait
        "#;

        if let Ok(query) = Query::new(&self.tree_sitter_language(), query_str) {
            let mut cursor = QueryCursor::new();
            let matches = cursor.matches(&query, tree.root_node(), src.as_bytes());

            for m in matches {
                for capture in m.captures {
                    if query.capture_names()[capture.index as usize] == "name" {
                        let name = get_node_text(capture.node, src).to_string();
                        contracts.push(Contract {
                            id: ContractId {
                                repo_id: "local".to_string(),
                                symbol_id: format!("{}::{}", file, name),
                            },
                            protocol: Protocol::Internal,
                            direction: Direction::Producer,
                            cardinality: Cardinality::Unknown,
                            scope: ContractScope::Internal,
                            channel: Channel::Internal(),
                            schema: None,
                            schema_source: SchemaSource::Inferred,
                            extraction_confidence: 1.0,
                            match_confidence: 1.0,
                            version: None,
                        });
                    }
                }
            }
        }
        contracts
    }

    fn extract_trait_implementations(
        &self,
        tree: &Tree,
        src: &str,
        _file: &str,
    ) -> Vec<(String, String)> {
        let mut impls = Vec::new();
        let query_str = r#"
            (impl_item 
                trait: (type_identifier) @trait_name
                type: (type_identifier) @type_name)
        "#;

        if let Ok(query) = Query::new(&self.tree_sitter_language(), query_str) {
            let mut cursor = QueryCursor::new();
            let matches = cursor.matches(&query, tree.root_node(), src.as_bytes());

            for m in matches {
                let mut trait_name = String::new();
                let mut type_name = String::new();

                for capture in m.captures {
                    let c_name = query.capture_names()[capture.index as usize];
                    if c_name == "trait_name" {
                        trait_name = get_node_text(capture.node, src).to_string();
                    } else if c_name == "type_name" {
                        type_name = get_node_text(capture.node, src).to_string();
                    }
                }

                if !trait_name.is_empty() && !type_name.is_empty() {
                    impls.push((trait_name, type_name));
                }
            }
        }
        impls
    }
}
