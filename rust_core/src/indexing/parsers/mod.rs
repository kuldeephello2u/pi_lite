use tree_sitter::{Language, Tree};
use pi_shared::{Symbol, Call, Contract, InternalIRNode};

pub mod rust;
pub mod python;
pub mod javascript;
pub mod typescript;
pub mod go;

pub struct AdapterCapabilities {
    pub has_schema: bool,
    pub has_contracts: bool,
    pub has_calls: bool,
}

pub trait LanguageAdapter: Send + Sync {
    fn language(&self) -> &'static str;
    fn tree_sitter_language(&self) -> Language;
    fn extensions(&self) -> &[&'static str];
    fn base_confidence(&self) -> f32;
    fn capabilities(&self) -> AdapterCapabilities;

    fn extract_symbols(&self, tree: &Tree, src: &str, file: &str) -> Vec<Symbol>;
    fn extract_chunks(&self, tree: &Tree, src: &str, file: &str) -> Vec<crate::graph::SemanticChunk>;
    fn extract_calls(&self, tree: &Tree, src: &str, file: &str) -> Vec<Call>;
    fn extract_ir(&self, tree: &Tree, src: &str, file: &str) -> Vec<InternalIRNode>;
    fn extract_contracts(&self, tree: &Tree, src: &str, file: &str) -> Vec<Contract>;
    fn extract_trait_implementations(&self, tree: &Tree, src: &str, file: &str) -> Vec<(String, String)>;
}

pub struct AdapterManager {
    adapters: Vec<Box<dyn LanguageAdapter>>,
}

impl AdapterManager {
    pub fn new() -> Self {
        Self {
            adapters: vec![
                Box::new(rust::RustAdapter),
                Box::new(python::PythonAdapter),
                Box::new(javascript::JavascriptAdapter),
                Box::new(typescript::TypescriptAdapter),
                Box::new(go::GoAdapter),
            ],
        }
    }

    pub fn get_adapter(&self, file_path: &str) -> Option<&dyn LanguageAdapter> {
        let ext = std::path::Path::new(file_path).extension()?.to_str()?;
        self.adapters.iter().find(|a| a.extensions().contains(&ext)).map(|a| a.as_ref())
    }

    pub fn get_adapter_by_name(&self, name: &str) -> Option<&dyn LanguageAdapter> {
        self.adapters.iter().find(|a| a.language().to_lowercase() == name.to_lowercase()).map(|a| a.as_ref())
    }

    pub fn get_adapters_with_capability<F>(&self, filter: F) -> Vec<&dyn LanguageAdapter> 
    where F: Fn(&AdapterCapabilities) -> bool {
        self.adapters.iter()
            .filter(|a| filter(&a.capabilities()))
            .map(|a| a.as_ref())
            .collect()
    }
}
