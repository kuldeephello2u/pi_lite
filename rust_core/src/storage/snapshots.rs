use crate::graph::GraphEngine;
use std::fs::File;
use std::io::{BufReader, BufWriter};

impl GraphEngine {
    pub fn save_checkpoint(&self) -> Result<(), String> {
        let path = self.data_dir.join("snapshot.bin");
        let tmp_path = self.data_dir.join("snapshot.bin.tmp");
        
        {
            let file = File::create(&tmp_path).map_err(|e| e.to_string())?;
            let mut writer = BufWriter::new(file);
            
            // Serialize both the graph and the index
            bincode::serialize_into(&mut writer, &(&self.graph, &self.index))
                .map_err(|e| e.to_string())?;
                
            writer.get_mut().sync_all().map_err(|e| e.to_string())?;
        }
        
        // Atomic rename
        std::fs::rename(tmp_path, path).map_err(|e| e.to_string())?;
            
        Ok(())
    }

    pub fn load_checkpoint(&mut self) -> Result<(), String> {
        let path = self.data_dir.join("snapshot.bin");
        if !path.exists() {
            return Err("No snapshot found".into());
        }
        
        let file = File::open(&path).map_err(|e| e.to_string())?;
        let reader = BufReader::new(file);
        
        let (graph, index): (petgraph::stable_graph::StableGraph<String, crate::graph::EdgeMetadata>, std::collections::HashMap<String, petgraph::stable_graph::NodeIndex>) = 
            bincode::deserialize_from(reader).map_err(|e| e.to_string())?;
            
        self.graph = graph;
        self.index = index;
        
        Ok(())
    }
}
