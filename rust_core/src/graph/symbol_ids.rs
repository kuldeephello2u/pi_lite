use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct SymbolId(pub u32);

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SymbolTable {
    values: Vec<String>,
    ids: HashMap<String, SymbolId>,
}

impl SymbolTable {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn get_or_insert(&mut self, value: &str) -> SymbolId {
        if let Some(id) = self.ids.get(value) {
            return *id;
        }
        let id = SymbolId(self.values.len() as u32);
        self.values.push(value.to_string());
        self.ids.insert(value.to_string(), id);
        id
    }

    pub fn get(&self, id: SymbolId) -> Option<&str> {
        self.values.get(id.0 as usize).map(|s| s.as_str())
    }

    pub fn forget_lookup(&mut self, value: &str) {
        self.ids.remove(value);
    }

    pub fn len(&self) -> usize {
        self.values.len()
    }
}
