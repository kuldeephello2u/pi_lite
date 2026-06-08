use crate::indexing::parsers::{AdapterCapabilities, LanguageAdapter};
use pi_shared::{
    AuthorityState, Call, CalleeRef, Contract, InternalIRNode, Range, Symbol, SymbolKind,
    VerificationState,
};
use std::collections::HashMap;
use tree_sitter::{Language, Tree};

/// Conservative Dart/Flutter structural adapter.
/// It uses deterministic text scanning so Pi Lite can index Flutter projects without adding Python fallback logic.
pub struct DartAdapter;

impl LanguageAdapter for DartAdapter {
    fn language(&self) -> &'static str {
        "Dart"
    }

    fn tree_sitter_language(&self) -> Language {
        // Pi Lite does not currently depend on a Dart tree-sitter grammar.
        // The adapter intentionally extracts from source text and ignores the parse tree.
        tree_sitter_javascript::language()
    }

    fn extensions(&self) -> &'static [&'static str] {
        &["dart"]
    }

    fn base_confidence(&self) -> f32 {
        0.72
    }

    fn capabilities(&self) -> AdapterCapabilities {
        AdapterCapabilities {
            has_schema: false,
            has_contracts: false,
            has_calls: true,
        }
    }

    fn extract_symbols(&self, _tree: &Tree, src: &str, file: &str) -> Vec<Symbol> {
        extract_dart_symbols(src, file)
    }

    fn extract_chunks(
        &self,
        _tree: &Tree,
        _src: &str,
        _file: &str,
    ) -> Vec<crate::graph::SemanticChunk> {
        vec![]
    }

    fn extract_calls(&self, _tree: &Tree, src: &str, file: &str) -> Vec<Call> {
        extract_dart_calls(src, file)
    }

    fn extract_ir(&self, _tree: &Tree, src: &str, file: &str) -> Vec<InternalIRNode> {
        extract_dart_ir(src, file)
    }

    fn extract_contracts(&self, _tree: &Tree, _src: &str, _file: &str) -> Vec<Contract> {
        vec![]
    }

    fn extract_trait_implementations(
        &self,
        _tree: &Tree,
        _src: &str,
        _file: &str,
    ) -> Vec<(String, String)> {
        vec![]
    }
}

fn extract_dart_symbols(src: &str, file: &str) -> Vec<Symbol> {
    let mut symbols = Vec::new();
    let module_path = module_path(file);
    let mut current_class: Option<String> = None;
    let mut brace_depth = 0i32;

    for (line_no, line) in src.lines().enumerate() {
        let comment_stripped = strip_line_comment(line);
        let trimmed = comment_stripped.trim().to_string();
        
        let line_opens = comment_stripped.chars().filter(|&c| c == '{').count() as i32;
        let line_closes = comment_stripped.chars().filter(|&c| c == '}').count() as i32;
        
        let temp_depth = brace_depth - line_closes;
        let is_top_level = temp_depth <= 0;
        brace_depth = (brace_depth - line_closes + line_opens).max(0);
        
        if is_top_level {
            current_class = None;
        }

        if trimmed.is_empty()
            || trimmed.starts_with('@')
            || trimmed.starts_with("import ")
            || trimmed.starts_with("part ")
        {
            continue;
        }

        if is_top_level {
            if let Some(name) = provider_name(&trimmed) {
                symbols.push(make_symbol(
                    &module_path,
                    &name,
                    SymbolKind::Struct,
                    file,
                    line_no,
                    None,
                ));
                continue;
            }
        }

        if let Some(name) = class_name(&trimmed) {
            current_class = Some(name.clone());
            symbols.push(make_symbol(
                &module_path,
                &name,
                SymbolKind::Struct,
                file,
                line_no,
                None,
            ));
            continue;
        }

        if let Some(name) = top_level_function_name(&trimmed) {
            symbols.push(make_symbol(
                &module_path,
                &name,
                SymbolKind::Function,
                file,
                line_no,
                current_class.as_deref(),
            ));
        }
    }

    symbols.sort_by(|a, b| a.id.cmp(&b.id));
    symbols.dedup_by(|a, b| a.id == b.id);
    symbols
}

fn extract_dart_calls(src: &str, file: &str) -> Vec<Call> {
    let mut calls = Vec::new();
    let caller = format!("{}.unknown", module_path(file));

    for (line_no, line) in src.lines().enumerate() {
        let trimmed = strip_line_comment(line);
        if trimmed.trim_start().starts_with("import ") {
            continue;
        }
        for name in call_names(&trimmed) {
            calls.push(Call {
                caller: caller.clone(),
                caller_file: file.to_string(),
                callee: CalleeRef::new(None, Some(name), None, None, None),
                range: line_range(line_no),
                confidence: 0.72,
                edge_confidence: 0.72,
                verification_status: VerificationState::Unresolved,
                last_verified: 0,
                reconfirmation_count: 0,
                caller_schema: None,
                response_expectation: None,
                dynamic_uncertainty: true,
                semantic_markers: vec!["dart_text_scan".to_string()],
                signal_conflict: false,
                dynamic_risk_level: 0.2,
            });
        }
        for name in find_provider_usages(&trimmed) {
            calls.push(Call {
                caller: caller.clone(),
                caller_file: file.to_string(),
                callee: CalleeRef::new(None, Some(name), None, None, None),
                range: line_range(line_no),
                confidence: 0.72,
                edge_confidence: 0.72,
                verification_status: VerificationState::Unresolved,
                last_verified: 0,
                reconfirmation_count: 0,
                caller_schema: None,
                response_expectation: None,
                dynamic_uncertainty: true,
                semantic_markers: vec!["dart_riverpod_scan".to_string()],
                signal_conflict: false,
                dynamic_risk_level: 0.2,
            });
        }
    }

    calls.sort_by(|a, b| {
        a.range
            .start
            .cmp(&b.range.start)
            .then_with(|| a.callee.local_name.cmp(&b.callee.local_name))
    });
    calls.dedup_by(|a, b| a.range == b.range && a.callee.local_name == b.callee.local_name);
    calls
}

fn extract_dart_ir(src: &str, file: &str) -> Vec<InternalIRNode> {
    let mut nodes = Vec::new();
    for (line_no, line) in src.lines().enumerate() {
        let trimmed = strip_line_comment(line).trim().to_string();
        if trimmed.starts_with("import ") {
            if let Some(target) = first_quoted(&trimmed) {
                let mut metadata = HashMap::new();
                metadata.insert("target".to_string(), target);
                metadata.insert("language".to_string(), "Dart".to_string());
                nodes.push(InternalIRNode {
                    id: format!("{}::import::{}", module_path(file), line_no),
                    kind: "import".to_string(),
                    range: line_range(line_no),
                    metadata,
                });
            }
        }
    }
    nodes
}

fn make_symbol(
    module_path: &str,
    name: &str,
    kind: SymbolKind,
    file: &str,
    line_no: usize,
    class: Option<&str>,
) -> Symbol {
    let symbol_id = match class {
        Some(class) => format!("{}::{}::{}", module_path, class, name),
        None => format!("{}::{}", module_path, name),
    };
    Symbol::new(
        symbol_id,
        name.to_string(),
        "Dart".to_string(),
        kind,
        file.to_string(),
        line_range(line_no),
        AuthorityState::Unverified,
    )
}

fn module_path(file: &str) -> String {
    file.replace('/', "::")
        .replace('\\', "::")
        .trim_end_matches(".dart")
        .trim_start_matches("::")
        .to_string()
}

fn line_range(line_no: usize) -> Range {
    Range {
        start: line_no,
        end: line_no + 1,
    }
}

fn strip_line_comment(line: &str) -> &str {
    line.split_once("//").map(|(head, _)| head).unwrap_or(line)
}

fn class_name(line: &str) -> Option<String> {
    for keyword in ["class ", "mixin ", "enum ", "extension "] {
        if let Some(rest) = line.strip_prefix(keyword) {
            return identifier_prefix(rest);
        }
    }
    None
}

fn top_level_function_name(line: &str) -> Option<String> {
    if !line.contains('(')
        || line.starts_with("if ")
        || line.starts_with("for ")
        || line.starts_with("while ")
        || line.starts_with("switch ")
    {
        return None;
    }
    let before_paren = line.split_once('(')?.0.trim_end();
    let candidate = before_paren.split_whitespace().last()?;
    if is_keyword(candidate)
        || candidate.is_empty()
        || candidate.contains('.')
        || candidate.contains('=')
    {
        return None;
    }
    Some(candidate.trim_start_matches('_').to_string()).filter(|s| !s.is_empty())
}

fn call_names(line: &str) -> Vec<String> {
    let mut names = Vec::new();
    let bytes = line.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'(' {
            let mut j = i;
            while j > 0 && bytes[j - 1].is_ascii_whitespace() {
                j -= 1;
            }
            let end = j;
            while j > 0
                && (bytes[j - 1].is_ascii_alphanumeric()
                    || bytes[j - 1] == b'_'
                    || bytes[j - 1] == b'.')
            {
                j -= 1;
            }
            if end > j {
                let raw = &line[j..end];
                let name = raw.split('.').last().unwrap_or(raw).trim();
                if !name.is_empty() && !is_keyword(name) && !is_declaration_context(line, name) {
                    names.push(name.to_string());
                }
            }
        }
        i += 1;
    }
    names.sort();
    names.dedup();
    names
}

fn is_declaration_context(line: &str, name: &str) -> bool {
    let before = line.split_once('(').map(|(head, _)| head).unwrap_or(line);
    let tokens = before.split_whitespace().collect::<Vec<_>>();
    tokens.last().map(|last| *last == name).unwrap_or(false)
        && tokens.len() > 1
        && !before.contains('.')
        && (line.trim_end().ends_with('{') || line.contains(") async") || line.contains(") =>"))
}

fn identifier_prefix(text: &str) -> Option<String> {
    let id = text
        .chars()
        .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
        .collect::<String>();
    if id.is_empty() {
        None
    } else {
        Some(id)
    }
}

fn first_quoted(line: &str) -> Option<String> {
    let bytes = line.as_bytes();
    for (idx, b) in bytes.iter().enumerate() {
        if *b == b'\'' || *b == b'\"' {
            let quote = *b;
            let rest = &bytes[idx + 1..];
            if let Some(end) = rest.iter().position(|c| *c == quote) {
                return Some(String::from_utf8_lossy(&rest[..end]).to_string());
            }
        }
    }
    None
}

fn is_keyword(value: &str) -> bool {
    matches!(
        value,
        "if" | "for"
            | "while"
            | "switch"
            | "catch"
            | "return"
            | "new"
            | "const"
            | "final"
            | "var"
            | "await"
            | "throw"
            | "assert"
            | "super"
            | "this"
    )
}

fn provider_name(line: &str) -> Option<String> {
    let trimmed = line.trim();
    if !trimmed.starts_with("final ") {
        return None;
    }
    let (left, right) = trimmed.split_once('=')?;
    let right_trimmed = right.trim();
    let constructors = [
        "Provider",
        "StateProvider",
        "NotifierProvider",
        "FutureProvider",
        "StreamProvider",
        "StateNotifierProvider",
        "ChangeNotifierProvider",
        "AsyncNotifierProvider",
    ];
    let is_provider_init = constructors.iter().any(|&c| {
        right_trimmed.starts_with(c) && 
        (right_trimmed.as_bytes().get(c.len()) == Some(&b'(') || 
         right_trimmed.as_bytes().get(c.len()) == Some(&b'<'))
    });
    if !is_provider_init {
        return None;
    }
    let left_clean = left.trim();
    let name_candidate = left_clean.split_whitespace().last()?;
    if is_valid_identifier(name_candidate) {
        Some(name_candidate.to_string())
    } else {
        None
    }
}

fn find_provider_usages(line: &str) -> Vec<String> {
    let mut usages = Vec::new();
    
    for method in ["ref.watch(", "ref.read(", "ref.listen("] {
        let mut rest = line;
        while let Some(idx) = rest.find(method) {
            let start = idx + method.len();
            let sub = &rest[start..];
            let name = sub.chars().take_while(|c| c.is_ascii_alphanumeric() || *c == '_').collect::<String>();
            if is_valid_identifier(&name) {
                usages.push(name);
            }
            rest = sub;
        }
    }
    
    for method in [".overrideWithValue(", ".overrideWith("] {
        let mut rest = line;
        while let Some(idx) = rest.find(method) {
            let bytes = rest.as_bytes();
            let mut j = idx;
            while j > 0 && (bytes[j - 1].is_ascii_alphanumeric() || bytes[j - 1] == b'_') {
                j -= 1;
            }
            if idx > j {
                let name = &rest[j..idx];
                if is_valid_identifier(name) {
                    usages.push(name.to_string());
                }
            }
            rest = &rest[idx + method.len()..];
        }
    }
    
    usages.sort();
    usages.dedup();
    usages
}

fn is_valid_identifier(s: &str) -> bool {
    if s.is_empty() || is_keyword(s) {
        return false;
    }
    let mut chars = s.chars();
    if let Some(first) = chars.next() {
        if !first.is_ascii_alphabetic() && first != '_' {
            return false;
        }
    } else {
        return false;
    }
    chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
}



#[cfg(test)]
mod tests {
    use super::*;

    fn dummy_tree() -> Tree {
        let mut parser = tree_sitter::Parser::new();
        parser
            .set_language(&tree_sitter_javascript::language())
            .unwrap();
        parser.parse("class Placeholder {}", None).unwrap()
    }

    #[test]
    fn extracts_flutter_classes_and_methods() {
        let adapter = DartAdapter;
        let tree = dummy_tree();
        let src = r#"
import 'package:flutter/material.dart';

class OptionChainScreen extends StatefulWidget {
  const OptionChainScreen({super.key});

  @override
  State<OptionChainScreen> createState() => _OptionChainScreenState();
}

class _OptionChainScreenState extends State<OptionChainScreen> {
  Future<void> loadChain() async {
    await apiClient.fetchOptionChain();
  }
}
"#;
        let symbols = adapter.extract_symbols(
            &tree,
            src,
            "flutter_app/lib/screens/option_chain_screen.dart",
        );
        assert!(symbols
            .iter()
            .any(|s| s.name == "OptionChainScreen" && s.kind == SymbolKind::Struct));
        assert!(symbols
            .iter()
            .any(|s| s.name == "loadChain" && s.kind == SymbolKind::Function));
    }

    #[test]
    fn extracts_dart_calls_and_import_ir() {
        let adapter = DartAdapter;
        let tree = dummy_tree();
        let src = r#"
import 'package:http/http.dart' as http;

Future<void> refresh() async {
  final response = await http.get(Uri.parse('/api/live/chain'));
  notifyListeners();
}
"#;
        let calls = adapter.extract_calls(&tree, src, "flutter_app/lib/services/option_api.dart");
        assert!(calls
            .iter()
            .any(|c| c.callee.local_name.as_deref() == Some("get")));
        assert!(calls
            .iter()
            .any(|c| c.callee.local_name.as_deref() == Some("parse")));
        assert!(calls
            .iter()
            .any(|c| c.callee.local_name.as_deref() == Some("notifyListeners")));

        let ir = adapter.extract_ir(&tree, src, "flutter_app/lib/services/option_api.dart");
        assert!(ir.iter().any(|n| n.kind == "import"
            && n.metadata.get("target").map(String::as_str) == Some("package:http/http.dart")));
    }

    #[test]
    fn extracts_riverpod_provider_declarations_and_usages() {
        let adapter = DartAdapter;
        let tree = dummy_tree();
        let src = r#"
final myProvider = Provider((ref) => "hello");
final StateProvider<int> counterProvider = StateProvider((ref) => 0);
final myNotifierProvider = NotifierProvider<MyNotifier, MyState>(MyNotifier.new);
final futureProvider = FutureProvider<String>((ref) async => "async");
final myStreamProvider = StreamProvider((ref) => Stream.value(1));

class ConsumerWidgetPlaceholder {
  void build(WidgetRef ref) {
    ref.watch(myProvider);
    ref.read(counterProvider);
    ref.listen(myNotifierProvider, (prev, next) {});
  }
}

final overrideTest = ProviderScope(
  overrides: [
    futureProvider.overrideWithValue("mock"),
    myStreamProvider.overrideWith((ref) => Stream.value(2)),
  ]
);
"#;

        let symbols = adapter.extract_symbols(&tree, src, "lib/main.dart");
        // Struct is compatibility fallback for Riverpod providers
        assert!(symbols.iter().any(|s| s.name == "myProvider" && s.kind == SymbolKind::Struct));
        assert!(symbols.iter().any(|s| s.name == "counterProvider" && s.kind == SymbolKind::Struct));
        assert!(symbols.iter().any(|s| s.name == "myNotifierProvider" && s.kind == SymbolKind::Struct));
        assert!(symbols.iter().any(|s| s.name == "futureProvider" && s.kind == SymbolKind::Struct));
        assert!(symbols.iter().any(|s| s.name == "myStreamProvider" && s.kind == SymbolKind::Struct));

        let calls = adapter.extract_calls(&tree, src, "lib/main.dart");
        assert!(calls.iter().any(|c| c.callee.local_name.as_deref() == Some("myProvider")));
        assert!(calls.iter().any(|c| c.callee.local_name.as_deref() == Some("counterProvider")));
        assert!(calls.iter().any(|c| c.callee.local_name.as_deref() == Some("myNotifierProvider")));
        assert!(calls.iter().any(|c| c.callee.local_name.as_deref() == Some("futureProvider")));
        assert!(calls.iter().any(|c| c.callee.local_name.as_deref() == Some("myStreamProvider")));
        
        // Assert determinism
        let mut sorted_calls = calls.clone();
        sorted_calls.sort_by(|a, b| {
            a.range.start.cmp(&b.range.start)
                .then_with(|| a.callee.local_name.cmp(&b.callee.local_name))
        });
        for (c, sc) in calls.iter().zip(sorted_calls.iter()) {
            assert_eq!(c.range.start, sc.range.start);
            assert_eq!(c.callee.local_name, sc.callee.local_name);
        }
    }

    #[test]
    fn ignores_local_provider_declarations_inside_functions() {
        let adapter = DartAdapter;
        let tree = dummy_tree();
        let src = r#"
void build() {
  final localProvider = Provider((ref) => 1);
}
"#;

        let symbols = adapter.extract_symbols(&tree, src, "lib/main.dart");
        assert!(!symbols.iter().any(|s| s.name == "localProvider"));
    }

    #[test]
    fn ignores_invalid_provider_identifier_starting_with_digit() {
        let adapter = DartAdapter;
        let tree = dummy_tree();
        let src = r#"
final 1badProvider = Provider((ref) => 1);
"#;

        let symbols = adapter.extract_symbols(&tree, src, "lib/main.dart");
        assert!(!symbols.iter().any(|s| s.name == "1badProvider"));
    }
}


