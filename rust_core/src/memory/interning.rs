use std::collections::HashMap;
use std::sync::Mutex;
use once_cell::sync::Lazy;

pub struct StringInterner {
    map: HashMap<String, u32>,
    reverse: Vec<String>,
}

pub static INTERNER: Lazy<Mutex<StringInterner>> = Lazy::new(|| {
    Mutex::new(StringInterner {
        map: HashMap::new(),
        reverse: Vec::new(),
    })
});

impl StringInterner {
    pub fn intern(&mut self, s: &str) -> u32 {
        if let Some(&id) = self.map.get(s) {
            id
        } else {
            let id = self.reverse.len() as u32;
            self.map.insert(s.to_string(), id);
            self.reverse.push(s.to_string());
            id
        }
    }

    pub fn lookup(&self, id: u32) -> Option<&str> {
        self.reverse.get(id as usize).map(|s| s.as_str())
    }
}
