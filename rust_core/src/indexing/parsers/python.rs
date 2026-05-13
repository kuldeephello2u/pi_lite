use crate::indexing::parsers::{AdapterCapabilities, LanguageAdapter};
use crate::ast_utils::get_node_text;
use pi_shared::{
    Call, CalleeRef, Contract, InternalIRNode, Range, Symbol, SymbolKind, VerificationState,
};
use std::collections::HashMap;
use tree_sitter::{Language, Query, QueryCursor, Tree};

pub struct PythonAdapter;

fn module_path_for_file(file: &str) -> String {
    let mut module_path = file.replace("/", ".").replace(".py", "");
    if module_path.starts_with(".") {
        module_path = module_path[1..].to_string();
    }
    module_path
}

fn parse_function_aliases(src: &str) -> HashMap<String, String> {
    let mut aliases = HashMap::new();

    for raw_line in src.lines() {
        let line = raw_line.trim();
        if !line.starts_with("from ") || !line.contains(" import ") {
            continue;
        }

        let Some((_, imported)) = line.split_once(" import ") else { continue; };
        for part in imported.split(',') {
            let part = part.trim();
            if part.is_empty() || part == "*" || part.starts_with('(') {
                continue;
            }

            if let Some((original, alias)) = part.split_once(" as ") {
                let original = original.trim();
                let alias = alias.trim();
                if !original.is_empty() && !alias.is_empty() {
                    aliases.insert(alias.to_string(), original.to_string());
                }
            } else {
                let name = part.trim();
                if !name.is_empty() {
                    aliases.insert(name.to_string(), name.to_string());
                }
            }
        }
    }

    aliases
}

fn parse_module_aliases(src: &str) -> HashMap<String, String> {
    let mut aliases = HashMap::new();

    for raw_line in src.lines() {
        let line = raw_line.trim();
        if !line.starts_with("import ") || line.contains(" import ") {
            continue;
        }

        let imported = line.trim_start_matches("import ").trim();
        for part in imported.split(',') {
            let part = part.trim();
            if part.is_empty() {
                continue;
            }

            if let Some((module, alias)) = part.split_once(" as ") {
                let module = module.trim();
                let alias = alias.trim();
                if !module.is_empty() && !alias.is_empty() {
                    aliases.insert(alias.to_string(), module.to_string());
                }
            } else {
                let module = part.trim();
                if !module.is_empty() {
                    let short = module.rsplit('.').next().unwrap_or(module);
                    aliases.insert(short.to_string(), module.to_string());
                }
            }
        }
    }

    aliases
}

fn resolve_called_name(full_fn_path: &str, function_aliases: &HashMap<String, String>, module_aliases: &HashMap<String, String>) -> String {
    if let Some(mapped) = function_aliases.get(full_fn_path) {
        return mapped.clone();
    }

    let short_name = full_fn_path.split('.').last().unwrap_or(full_fn_path).to_string();
    if let Some(mapped) = function_aliases.get(&short_name) {
        return mapped.clone();
    }

    if let Some((head, tail)) = full_fn_path.split_once('.') {
        if let Some(module) = module_aliases.get(head) {
            return format!("{}.{}", module, tail);
        }
    }

    short_name
}

impl LanguageAdapter for PythonAdapter {
    fn language(&self) -> &'static str {
        "Python"
    }
    fn tree_sitter_language(&self) -> Language {
        tree_sitter_python::language()
    }
    fn extensions(&self) -> &'static [&'static str] {
        &["py"]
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
            (function_definition name: (identifier) @name body: (block) @body) @symbol
            (class_definition name: (identifier) @name body: (block) @body) @symbol
        "#;

        let module_path = module_path_for_file(file);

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
                            "function_definition" => SymbolKind::Function,
                            "class_definition" => SymbolKind::Struct,
                            _ => SymbolKind::Unknown,
                        };
                    }
                }

                if !name.is_empty() {
                    let symbol_id = format!("{}.{}", module_path, name);

                    let mut sym = Symbol::new(
                        symbol_id,
                        name,
                        "Python".to_string(),
                        kind,
                        file.to_string(),
                        range,
                        pi_shared::AuthorityState::Unverified,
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

    fn extract_chunks(&self, _tree: &Tree, _src: &str, _file: &str) -> Vec<crate::graph::SemanticChunk> {
        vec![]
    }

    fn extract_calls(&self, tree: &Tree, src: &str, file: &str) -> Vec<Call> {
        let mut calls = Vec::new();
        let function_aliases = parse_function_aliases(src);
        let module_aliases = parse_module_aliases(src);
        let query_str = r#"
            (call function: (_) @fn_node) @call
        "#;

        if let Ok(query) = Query::new(&self.tree_sitter_language(), query_str) {
            let mut cursor = QueryCursor::new();
            let matches = cursor.matches(&query, tree.root_node(), src.as_bytes());

            for m in matches {
                let mut fn_name = String::new();
                let mut range = Range { start: 0, end: 0 };

                let fn_node = m.captures.iter().find(|c| query.capture_names()[c.index as usize] == "fn_node").map(|c| c.node);
                let call_node = m.captures.iter().find(|c| query.capture_names()[c.index as usize] == "call").map(|c| c.node);

                if let (Some(f), Some(c)) = (fn_node, call_node) {
                    let full_fn_path = get_node_text(f, src).to_string();
                    fn_name = resolve_called_name(&full_fn_path, &function_aliases, &module_aliases);
                    range = Range {
                        start: c.start_byte(),
                        end: c.end_byte(),
                    };
                }

                let mut caller_name = String::new();
                if let Some(mut current) = call_node {
                    while let Some(parent) = current.parent() {
                        if parent.kind() == "function_definition" || parent.kind() == "class_definition" {
                            if let Some(name_node) = parent.child_by_field_name("name") {
                                caller_name = get_node_text(name_node, src).to_string();
                            }
                            break;
                        }
                        current = parent;
                    }
                }

                let module_path = module_path_for_file(file);
                let caller_id = if !caller_name.is_empty() {
                    format!("{}.{}", module_path, caller_name)
                } else {
                    module_path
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

    fn extract_contracts(&self, _tree: &Tree, _src: &str, _file: &str) -> Vec<Contract> {
        vec![]
    }

    fn extract_trait_implementations(&self, _tree: &Tree, _src: &str, _file: &str) -> Vec<(String, String)> {
        vec![]
    }
}
