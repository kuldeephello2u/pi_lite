use tree_sitter::Node;

pub fn get_node_text<'a>(node: Node, src: &'a str) -> &'a str {
    &src[node.start_byte()..node.end_byte()]
}

/// [V5.1] Recursive Identifier Extraction: Decomposes complex expressions (a + b * c) into source identifiers.
pub fn extract_identifiers(node: Node, src: &str) -> Vec<String> {
    let mut ids = vec![];

    match node.kind() {
        "identifier" | "property_identifier" | "field_identifier" => {
            ids.push(get_node_text(node, src).to_string());
        }
        "attribute" | "member_expression" => {
            // Normalize: object.field
            ids.push(get_node_text(node, src).to_string());
        }
        _ => {
            for child in node.children(&mut node.walk()) {
                ids.extend(extract_identifiers(child, src));
            }
        }
    }
    ids
}

pub fn extract_own_name(node: Node, content: &str) -> Option<String> {
    if let Some(n) = node.child_by_field_name("name") {
        return Some(content[n.start_byte()..n.end_byte()].to_string());
    }
    let mut cursor = node.walk();
    for child in node.children(&mut cursor) {
        if child.kind() == "function_definition"
            || child.kind() == "class_definition"
            || child.kind() == "declaration"
        {
            if let Some(n) = child.child_by_field_name("name") {
                return Some(content[n.start_byte()..n.end_byte()].to_string());
            }
        }
    }
    None
}

pub fn find_nearest_symbol_name(node: Node, content: &str, sym_kinds: &[&str]) -> Option<String> {
    let mut curr = node;
    while let Some(parent) = curr.parent() {
        if sym_kinds.contains(&parent.kind()) {
            if let Some(name) = extract_own_name(parent, content) {
                return Some(name);
            }
        }
        curr = parent;
    }
    None
}

pub fn normalize_code(code: &str) -> String {
    code.replace("\n", " ")
        .replace("\t", " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

pub fn hash_body(normalized: &str) -> String {
    blake3::hash(normalized.as_bytes()).to_hex().to_string()
}

/// [V5.1] Structural Fingerprinting: Recursively hashes syntax tree node kinds.
/// This creates a fingerprint that is agnostic to whitespace, comments, and literal values.
pub fn compute_ast_hash(node: Node) -> String {
    let mut hasher = blake3::Hasher::new();
    walk_ast_kinds(node, &mut hasher);
    hasher.finalize().to_hex().to_string()
}

fn walk_ast_kinds(node: Node, hasher: &mut blake3::Hasher) {
    hasher.update(node.kind().as_bytes());
    let mut cursor = node.walk();
    for child in node.children(&mut cursor) {
        walk_ast_kinds(child, hasher);
    }
}

/// [V5.1] Content Fingerprinting: Blake3 hash of the raw source bytes.
pub fn compute_content_hash(data: &[u8]) -> String {
    blake3::hash(data).to_hex().to_string()
}

/// [V5.2] Interface Fingerprinting: Recursively hashes syntax tree node kinds,
/// but explicitly skips any node identified as the 'body'.
/// This captures the signature (parameters, return types, etc.) while ignoring internal logic.
pub fn compute_interface_hash(node: Node, body_field: &str) -> String {
    let mut hasher = blake3::Hasher::new();
    walk_interface_kinds(node, body_field, &mut hasher);
    hasher.finalize().to_hex().to_string()
}

fn walk_interface_kinds(node: Node, body_field: &str, hasher: &mut blake3::Hasher) {
    hasher.update(node.kind().as_bytes());
    let mut cursor = node.walk();
    for child in node.children(&mut cursor) {
        // Skip the body field (e.g., "body" in Rust/Python/TS)
        if let Some(field_name) = node.field_name_for_child(child.id() as u32) {
            if field_name == body_field {
                continue;
            }
        }
        walk_interface_kinds(child, body_field, hasher);
    }
}
// [EXPERIMENT] Day 1: Trivial mutation for code_hash drift detection
