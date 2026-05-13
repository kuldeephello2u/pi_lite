use pi_core_lite::indexing::parsers::python::PythonAdapter;
use pi_core_lite::indexing::parsers::LanguageAdapter;
use tree_sitter::Parser;

#[test]
fn test_python_numpy_alias_resolution() {
    let adapter = PythonAdapter;
    let src = r#"
import numpy as np

def prepare_binary_packet(buffer):
    row_count = np.uint32(buffer.shape[0])
    return row_count
"#;

    let mut parser = Parser::new();
    parser
        .set_language(&adapter.tree_sitter_language())
        .unwrap();
    let tree = parser.parse(src, None).unwrap();

    let calls = adapter.extract_calls(&tree, src, "ws_utils.py");

    assert_eq!(calls.len(), 1);
    let call = &calls[0];
    
    let callee_name = call.callee.local_name.as_ref().expect("Callee name missing");
    assert_eq!(callee_name, "numpy.uint32");
}

#[test]
fn test_python_function_alias_resolution() {
    let adapter = PythonAdapter;
    let src = r#"
from math import sqrt as s

def calc(x):
    return s(x)
"#;

    let mut parser = Parser::new();
    parser
        .set_language(&adapter.tree_sitter_language())
        .unwrap();
    let tree = parser.parse(src, None).unwrap();

    let calls = adapter.extract_calls(&tree, src, "math_utils.py");

    assert_eq!(calls.len(), 1);
    let call = &calls[0];
    
    assert_eq!(call.caller, "math_utils.calc");
    let callee_name = call.callee.local_name.as_ref().expect("Callee name missing");
    assert_eq!(callee_name, "sqrt");
}
