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
            
            // Serialize the entire state
            bincode::serialize_into(&mut writer, &(
                &self.graph, 
                &self.index,
                &self.id_map,
                &self.reverse_index,
                &self.file_symbols
            )).map_err(|e| e.to_string())?;
                
            writer.get_mut().sync_all().map_err(|e| e.to_string())?;
        }
        
        // Atomic rename
        std::fs::rename(&tmp_path, &path).map_err(|e| e.to_string())?;
        
        // Fsync parent directory for durability
        if let Ok(dir) = File::open(&self.data_dir) {
            let _ = dir.sync_all();
        }
            
        Ok(())
    }

    pub fn load_checkpoint(&mut self) -> Result<(), String> {
        let path = self.data_dir.join("snapshot.bin");
        if !path.exists() {
            return Err("No snapshot found".into());
        }
        
        let file = File::open(&path).map_err(|e| e.to_string())?;
        let reader = BufReader::new(file);
        
        type SnapshotData = (
            petgraph::stable_graph::StableGraph<u32, crate::graph::EdgeMetadata>,
            std::collections::HashMap<u32, petgraph::stable_graph::NodeIndex>,
            Vec<String>,
            std::collections::HashMap<String, u32>,
            std::collections::HashMap<String, Vec<petgraph::stable_graph::NodeIndex>>
        );

        let (graph, index, id_map, reverse_index, file_symbols): SnapshotData = 
            bincode::deserialize_from(reader).map_err(|e| e.to_string())?;
            
        self.graph = graph;
        self.index = index;
        self.id_map = id_map;
        self.reverse_index = reverse_index;
        self.file_symbols = file_symbols;
        
        Ok(())
    }
}
