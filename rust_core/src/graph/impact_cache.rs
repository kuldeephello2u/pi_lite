use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, VecDeque};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct ImpactCacheKey {
    pub symbol: String,
    pub graph_version: u64,
    pub max_depth: u32,
    pub max_nodes: u32,
    pub max_expansions: u32,
    pub timeout_ms: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ImpactCacheEntry<T> {
    pub value: T,
    pub touched_symbols: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ImpactCache<T> {
    entries: BTreeMap<ImpactCacheKey, ImpactCacheEntry<T>>,
    order: VecDeque<ImpactCacheKey>,
    max_entries: usize,
    hits: u64,
    misses: u64,
    evictions: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct ImpactCacheMetrics {
    pub entries: usize,
    pub hits: u64,
    pub misses: u64,
    pub evictions: u64,
}

impl<T: Clone> ImpactCache<T> {
    pub fn new(max_entries: usize) -> Self {
        Self {
            entries: BTreeMap::new(),
            order: VecDeque::new(),
            max_entries,
            hits: 0,
            misses: 0,
            evictions: 0,
        }
    }

    pub fn get(&mut self, key: &ImpactCacheKey) -> Option<T> {
        match self.entries.get(key) {
            Some(entry) => {
                self.hits += 1;
                Some(entry.value.clone())
            }
            None => {
                self.misses += 1;
                None
            }
        }
    }

    pub fn insert(&mut self, key: ImpactCacheKey, value: T, touched_symbols: Vec<String>) {
        if !self.entries.contains_key(&key) {
            self.order.push_back(key.clone());
        }
        self.entries.insert(
            key,
            ImpactCacheEntry {
                value,
                touched_symbols,
            },
        );
        self.enforce_limit();
    }

    pub fn invalidate_symbols(&mut self, symbols: &[String]) {
        if symbols.is_empty() {
            return;
        }
        let remove: Vec<_> = self
            .entries
            .iter()
            .filter(|(_, entry)| {
                entry
                    .touched_symbols
                    .iter()
                    .any(|s| symbols.binary_search(s).is_ok() || symbols.contains(s))
            })
            .map(|(key, _)| key.clone())
            .collect();
        for key in remove {
            self.entries.remove(&key);
        }
        self.order.retain(|key| self.entries.contains_key(key));
    }

    pub fn clear(&mut self) {
        self.entries.clear();
        self.order.clear();
    }

    pub fn metrics(&self) -> ImpactCacheMetrics {
        ImpactCacheMetrics {
            entries: self.entries.len(),
            hits: self.hits,
            misses: self.misses,
            evictions: self.evictions,
        }
    }

    fn enforce_limit(&mut self) {
        while self.entries.len() > self.max_entries {
            if let Some(oldest) = self.order.pop_front() {
                if self.entries.remove(&oldest).is_some() {
                    self.evictions += 1;
                }
            } else {
                break;
            }
        }
    }
}

impl<T: Clone> Default for ImpactCache<T> {
    fn default() -> Self {
        Self::new(1024)
    }
}
