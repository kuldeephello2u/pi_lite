use pi_shared::{Call, Contract, InternalIRNode, Symbol};
use tree_sitter::{Language, Tree};

pub mod dart;
pub mod go;
pub mod javascript;
pub mod python;
pub mod rust;
pub mod typescript;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AdapterCapabilities {
    pub has_schema: bool,
    pub has_contracts: bool,
    pub has_calls: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct AdapterDescriptor {
    pub language: &'static str,
    pub extensions: &'static [&'static str],
    pub capabilities: AdapterCapabilities,
    pub enabled: bool,
}

pub trait LanguageAdapter: Send + Sync {
    fn language(&self) -> &'static str;
    fn tree_sitter_language(&self) -> Language;
    fn extensions(&self) -> &'static [&'static str];
    fn base_confidence(&self) -> f32;
    fn capabilities(&self) -> AdapterCapabilities;

    fn extract_symbols(&self, tree: &Tree, src: &str, file: &str) -> Vec<Symbol>;
    fn extract_chunks(
        &self,
        tree: &Tree,
        src: &str,
        file: &str,
    ) -> Vec<crate::graph::SemanticChunk>;
    fn extract_calls(&self, tree: &Tree, src: &str, file: &str) -> Vec<Call>;
    fn extract_ir(&self, tree: &Tree, src: &str, file: &str) -> Vec<InternalIRNode>;
    fn extract_contracts(&self, tree: &Tree, src: &str, file: &str) -> Vec<Contract>;
    fn extract_trait_implementations(
        &self,
        tree: &Tree,
        src: &str,
        file: &str,
    ) -> Vec<(String, String)>;
}

pub struct AdapterManager {
    adapters: Vec<Box<dyn LanguageAdapter>>,
    planned: Vec<AdapterDescriptor>,
}

impl AdapterManager {
    pub fn new() -> Self {
        let adapters: Vec<Box<dyn LanguageAdapter>> = vec![
            Box::new(rust::RustAdapter),
            Box::new(python::PythonAdapter),
            Box::new(javascript::JavascriptAdapter),
            Box::new(typescript::TypescriptAdapter),
            Box::new(go::GoAdapter),
            Box::new(dart::DartAdapter),
        ];

        let planned = vec![
            AdapterDescriptor {
                language: "java",
                extensions: &["java"],
                capabilities: AdapterCapabilities {
                    has_schema: false,
                    has_contracts: false,
                    has_calls: false,
                },
                enabled: false,
            },
            AdapterDescriptor {
                language: "c",
                extensions: &["c", "h"],
                capabilities: AdapterCapabilities {
                    has_schema: false,
                    has_contracts: false,
                    has_calls: false,
                },
                enabled: false,
            },
            AdapterDescriptor {
                language: "cpp",
                extensions: &["cpp", "cc", "cxx", "hpp", "hh", "hxx"],
                capabilities: AdapterCapabilities {
                    has_schema: false,
                    has_contracts: false,
                    has_calls: false,
                },
                enabled: false,
            },
            AdapterDescriptor {
                language: "css",
                extensions: &["css"],
                capabilities: AdapterCapabilities {
                    has_schema: false,
                    has_contracts: false,
                    has_calls: false,
                },
                enabled: false,
            },
            AdapterDescriptor {
                language: "html",
                extensions: &["html", "htm"],
                capabilities: AdapterCapabilities {
                    has_schema: false,
                    has_contracts: false,
                    has_calls: false,
                },
                enabled: false,
            },
        ];

        Self { adapters, planned }
    }

    pub fn get_adapter(&self, file_path: &str) -> Option<&dyn LanguageAdapter> {
        let ext = std::path::Path::new(file_path).extension()?.to_str()?;
        self.get_adapter_for_extension(ext)
    }

    pub fn get_adapter_for_extension(&self, ext: &str) -> Option<&dyn LanguageAdapter> {
        self.adapters
            .iter()
            .find(|a| {
                a.extensions()
                    .iter()
                    .any(|candidate| candidate.eq_ignore_ascii_case(ext))
            })
            .map(|a| a.as_ref())
    }

    pub fn get_adapter_by_name(&self, name: &str) -> Option<&dyn LanguageAdapter> {
        self.adapters
            .iter()
            .find(|a| a.language().eq_ignore_ascii_case(name))
            .map(|a| a.as_ref())
    }

    pub fn infer_language(&self, file_path: &str) -> Option<&'static str> {
        let ext = std::path::Path::new(file_path).extension()?.to_str()?;
        if let Some(adapter) = self.get_adapter_for_extension(ext) {
            return Some(adapter.language());
        }
        self.planned
            .iter()
            .find(|d| {
                d.extensions
                    .iter()
                    .any(|candidate| candidate.eq_ignore_ascii_case(ext))
            })
            .map(|d| d.language)
    }

    pub fn enabled_descriptors(&self) -> Vec<AdapterDescriptor> {
        self.adapters
            .iter()
            .map(|adapter| AdapterDescriptor {
                language: adapter.language(),
                extensions: adapter.extensions(),
                capabilities: adapter.capabilities(),
                enabled: true,
            })
            .collect()
    }

    pub fn planned_descriptors(&self) -> &[AdapterDescriptor] {
        &self.planned
    }

    pub fn all_descriptors(&self) -> Vec<AdapterDescriptor> {
        let mut descriptors = self.enabled_descriptors();
        descriptors.extend(self.planned.iter().copied());
        descriptors.sort_by_key(|d| d.language.to_lowercase());
        descriptors
    }

    pub fn supported_extensions(&self) -> Vec<&'static str> {
        let mut extensions: Vec<&'static str> = self
            .adapters
            .iter()
            .flat_map(|adapter| adapter.extensions().iter().copied())
            .collect();
        extensions.sort_unstable();
        extensions.dedup();
        extensions
    }

    pub fn get_adapters_with_capability<F>(&self, filter: F) -> Vec<&dyn LanguageAdapter>
    where
        F: Fn(&AdapterCapabilities) -> bool,
    {
        self.adapters
            .iter()
            .filter(|a| filter(&a.capabilities()))
            .map(|a| a.as_ref())
            .collect()
    }
}

impl Default for AdapterManager {
    fn default() -> Self {
        Self::new()
    }
}
