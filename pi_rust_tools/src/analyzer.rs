// Let's create analyzer.rs
use tree_sitter::{Language, Parser, Query, QueryCursor, Node};
use std::collections::{HashSet, HashMap};

pub fn analyze_dart_file(source_code: &str) -> Vec<String> {
    let mut parser = Parser::new();
    let language = tree_sitter_dart::LANGUAGE.into();
    parser.set_language(&language).expect("Error loading Dart grammar");

    let tree = parser.parse(source_code, None).unwrap();
    let root_node = tree.root_node();
    
    // We will do this manually instead of complex queries to avoid query syntax errors
    let mut missing_fields_report = Vec::new();

    // Find all class declarations
    let mut cursor = root_node.walk();
    for child in root_node.children(&mut cursor) {
        if child.kind() == "class_definition" {
            let class_name_node = child.child_by_field_name("name");
            let class_name = if let Some(n) = class_name_node {
                n.utf8_text(source_code.as_bytes()).unwrap().to_string()
            } else {
                continue;
            };

            let body_node = child.child_by_field_name("body");
            if body_node.is_none() { continue; }
            let body = body_node.unwrap();

            // Extract fields
            let mut fields = HashSet::new();
            let mut mutator_bodies = HashMap::new();

            let mut body_cursor = body.walk();
            for item in body.children(&mut body_cursor) {
                if item.kind() == "declaration" {
                    // Try to find identifier
                    // Example: final Map<String, dynamic>? latestMpsShifts;
                    // The last child before ';' is usually the identifier, or we can just search for identifier
                    let mut id_cursor = item.walk();
                    let mut last_id = None;
                    for token in item.children(&mut id_cursor) {
                        if token.kind() == "identifier" || token.kind() == "initialized_identifier" {
                            if token.kind() == "initialized_identifier" {
                                if let Some(id_node) = token.child(0) {
                                    if id_node.kind() == "identifier" {
                                        last_id = Some(id_node.utf8_text(source_code.as_bytes()).unwrap().to_string());
                                    }
                                }
                            } else {
                                last_id = Some(token.utf8_text(source_code.as_bytes()).unwrap().to_string());
                            }
                        }
                    }
                    if let Some(id) = last_id {
                        fields.insert(id);
                    }
                } else if item.kind() == "method_declaration" {
                    let method_name_node = item.child_by_field_name("name");
                    if let Some(n) = method_name_node {
                        let method_name = n.utf8_text(source_code.as_bytes()).unwrap().to_string();
                        if method_name == "copyWith" || method_name == "mergeDeltas" || method_name == "mergeDelta" {
                            if let Some(method_body) = item.child_by_field_name("body") {
                                mutator_bodies.insert(method_name, method_body.utf8_text(source_code.as_bytes()).unwrap().to_string());
                            }
                        }
                    }
                }
            }

            // Now validate
            for (method, body_text) in mutator_bodies {
                for field in &fields {
                    // Simple heuristic: if the exact field name is not in the body text at all, flag it.
                    // To avoid substring matching like "pcr" in "pcrValue", we can use regex or simple word boundary check.
                    let target = format!("{}", field);
                    if !body_text.contains(&target) {
                        missing_fields_report.push(format!("Class '{}' method '{}' is missing field '{}'", class_name, method, field));
                    }
                }
            }
        }
    }

    missing_fields_report
}
