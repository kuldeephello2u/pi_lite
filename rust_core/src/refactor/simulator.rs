use crate::graph::runtime_topology::{RuntimeEdge, RuntimeNodeKind, RuntimeTopology};
use crate::refactor::refactor_engine::RefactorAction;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExpectedImpactReport {
    pub simulated_action: RefactorAction,
    pub fanout_delta: i32,
    pub edges_removed: usize,
    pub updates_reduced: u32,
    pub boundaries_resolved: bool,
}

pub fn simulate_refactor(graph: &RuntimeTopology, action: &RefactorAction) -> RuntimeTopology {
    let mut sim_graph = graph.clone();

    match action {
        RefactorAction::SplitProvider { target } => {
            // Simulate adding a derived node
            let derived_id = format!("{}_derived", target);
            let derived_idx = sim_graph.get_or_add_node(derived_id.clone(), RuntimeNodeKind::Provider);
            
            // Reroute outgoing edges from target to derived_idx
            if let Some(&target_idx) = sim_graph.index.get(target) {
                let mut edges_to_add = Vec::new();
                let mut edges_to_remove = Vec::new();
                
                let mut walker = sim_graph.graph.neighbors_directed(target_idx, petgraph::Direction::Outgoing).detach();
                while let Some((edge_idx, dest_idx)) = walker.next(&sim_graph.graph) {
                    if let Some(edge) = sim_graph.graph.edge_weight(edge_idx) {
                        edges_to_add.push((dest_idx, edge.clone()));
                        edges_to_remove.push(edge_idx);
                    }
                }
                
                for edge_idx in edges_to_remove {
                    sim_graph.graph.remove_edge(edge_idx);
                }
                
                for (dest_idx, mut edge) in edges_to_add {
                    edge.source = derived_id.clone();
                    sim_graph.graph.add_edge(derived_idx, dest_idx, edge);
                }
                
                // Add an edge from raw to derived
                sim_graph.add_edge(target.clone(), derived_id.clone(), 100, 1.0);
            }
        }
        RefactorAction::IntroduceMemoization { target } => {
            // Reduce updates leaving target by 50%
            if let Some(&target_idx) = sim_graph.index.get(target) {
                let mut walker = sim_graph.graph.neighbors_directed(target_idx, petgraph::Direction::Outgoing).detach();
                while let Some((edge_idx, _)) = walker.next(&sim_graph.graph) {
                    if let Some(edge) = sim_graph.graph.edge_weight_mut(edge_idx) {
                        edge.update_count = edge.update_count / 2;
                    }
                }
            }
        }
        RefactorAction::IsolateSelector { target } => {
            // Similar to memoization, but let's assume 80% reduction
            if let Some(&target_idx) = sim_graph.index.get(target) {
                let mut walker = sim_graph.graph.neighbors_directed(target_idx, petgraph::Direction::Outgoing).detach();
                while let Some((edge_idx, _)) = walker.next(&sim_graph.graph) {
                    if let Some(edge) = sim_graph.graph.edge_weight_mut(edge_idx) {
                        edge.update_count = edge.update_count / 5;
                    }
                }
            }
        }
        RefactorAction::AddCachingLayer { target } => {
            // Reduce latency by 50% on outgoing edges
            if let Some(&target_idx) = sim_graph.index.get(target) {
                let mut walker = sim_graph.graph.neighbors_directed(target_idx, petgraph::Direction::Outgoing).detach();
                while let Some((edge_idx, _)) = walker.next(&sim_graph.graph) {
                    if let Some(edge) = sim_graph.graph.edge_weight_mut(edge_idx) {
                        edge.latency_ms = edge.latency_ms * 0.5;
                    }
                }
            }
        }
        RefactorAction::ReduceFanout { source } => {
            // Cut update count by 60%
            if let Some(&source_idx) = sim_graph.index.get(source) {
                let mut walker = sim_graph.graph.neighbors_directed(source_idx, petgraph::Direction::Outgoing).detach();
                while let Some((edge_idx, _)) = walker.next(&sim_graph.graph) {
                    if let Some(edge) = sim_graph.graph.edge_weight_mut(edge_idx) {
                        edge.update_count = (edge.update_count as f32 * 0.4) as u32;
                    }
                }
            }
        }
        RefactorAction::DecoupleLayerBoundary { source, dest } => {
            if let (Some(&src_idx), Some(&dest_idx)) = (sim_graph.index.get(source), sim_graph.index.get(dest)) {
                let edge_idx_opt = sim_graph.graph.find_edge(src_idx, dest_idx);
                if let Some(edge_idx) = edge_idx_opt {
                    sim_graph.graph.remove_edge(edge_idx);
                }
                // Introduce intermediary
                let inter_id = format!("{}_to_{}_bridge", source, dest);
                sim_graph.add_edge(source.clone(), inter_id.clone(), 50, 1.0);
                sim_graph.add_edge(inter_id, dest.clone(), 10, 2.0); // reduced updates
            }
        }
        RefactorAction::ThrottleUpdateChain { source, dest } => {
            if let (Some(&src_idx), Some(&dest_idx)) = (sim_graph.index.get(source), sim_graph.index.get(dest)) {
                if let Some(edge_idx) = sim_graph.graph.find_edge(src_idx, dest_idx) {
                    if let Some(edge) = sim_graph.graph.edge_weight_mut(edge_idx) {
                        edge.update_count = (edge.update_count as f32 * 0.2) as u32; // 80% drop
                    }
                }
            }
        }
        RefactorAction::EnforceBoundaryIsolation { from, to } => {
            // Remove direct mutation edges
            if let (Some(&from_idx), Some(&to_idx)) = (sim_graph.index.get(from), sim_graph.index.get(to)) {
                if let Some(edge_idx) = sim_graph.graph.find_edge(from_idx, to_idx) {
                    sim_graph.graph.remove_edge(edge_idx);
                }
            }
        }
        RefactorAction::ExtractSubgraph { nodes } => {
            let cluster_id = format!("{}_cluster", nodes.first().unwrap_or(&"subgraph".to_string()));
            let cluster_idx = sim_graph.get_or_add_node(cluster_id.clone(), RuntimeNodeKind::Provider);
            
            // Re-route external incoming edges to cluster, external outgoing from cluster
            let mut edges_to_add = Vec::new();
            let mut edges_to_remove = Vec::new();
            
            for node in nodes {
                if let Some(&node_idx) = sim_graph.index.get(node) {
                    // Incoming
                    let mut walker = sim_graph.graph.neighbors_directed(node_idx, petgraph::Direction::Incoming).detach();
                    while let Some((edge_idx, src_idx)) = walker.next(&sim_graph.graph) {
                        if let Some(src_node) = sim_graph.graph.node_weight(src_idx) {
                            if !nodes.contains(&src_node.id) {
                                if let Some(edge) = sim_graph.graph.edge_weight(edge_idx) {
                                    edges_to_add.push((src_idx, cluster_idx, edge.clone()));
                                    edges_to_remove.push(edge_idx);
                                }
                            }
                        }
                    }
                    // Outgoing
                    let mut walker_out = sim_graph.graph.neighbors_directed(node_idx, petgraph::Direction::Outgoing).detach();
                    while let Some((edge_idx, dest_idx)) = walker_out.next(&sim_graph.graph) {
                        if let Some(dest_node) = sim_graph.graph.node_weight(dest_idx) {
                            if !nodes.contains(&dest_node.id) {
                                if let Some(edge) = sim_graph.graph.edge_weight(edge_idx) {
                                    edges_to_add.push((cluster_idx, dest_idx, edge.clone()));
                                    edges_to_remove.push(edge_idx);
                                }
                            }
                        }
                    }
                }
            }
            
            for edge_idx in edges_to_remove {
                sim_graph.graph.remove_edge(edge_idx);
            }
            
            for (src_idx, dest_idx, mut edge) in edges_to_add {
                if src_idx == cluster_idx {
                    edge.source = cluster_id.clone();
                } else if dest_idx == cluster_idx {
                    edge.destination = cluster_id.clone();
                }
                sim_graph.graph.add_edge(src_idx, dest_idx, edge);
            }
        }
        RefactorAction::InvertDependency { source, target } => {
            if let (Some(&src_idx), Some(&dest_idx)) = (sim_graph.index.get(source), sim_graph.index.get(target)) {
                if let Some(edge_idx) = sim_graph.graph.find_edge(src_idx, dest_idx) {
                    let mut cloned_edge = sim_graph.graph.edge_weight(edge_idx).unwrap().clone();
                    sim_graph.graph.remove_edge(edge_idx);
                    
                    // Invert
                    cloned_edge.source = target.clone();
                    cloned_edge.destination = source.clone();
                    sim_graph.graph.add_edge(dest_idx, src_idx, cloned_edge);
                }
            }
        }
    }

    sim_graph
}

pub fn calculate_impact(before: &RuntimeTopology, after: &RuntimeTopology, action: &RefactorAction) -> ExpectedImpactReport {
    let before_edges: Vec<_> = before.graph.edge_indices().collect();
    let after_edges: Vec<_> = after.graph.edge_indices().collect();
    
    let edges_removed = if before_edges.len() > after_edges.len() {
        before_edges.len() - after_edges.len()
    } else {
        0
    };
    
    let before_updates: u32 = before.graph.edge_weights().map(|e| e.update_count).sum();
    let after_updates: u32 = after.graph.edge_weights().map(|e| e.update_count).sum();
    let updates_reduced = if before_updates > after_updates {
        before_updates - after_updates
    } else {
        0
    };

    let fanout_delta = after_edges.len() as i32 - before_edges.len() as i32;
    
    let boundaries_resolved = match action {
        RefactorAction::EnforceBoundaryIsolation { .. } => true,
        RefactorAction::DecoupleLayerBoundary { .. } => true,
        _ => false,
    };

    ExpectedImpactReport {
        simulated_action: action.clone(),
        fanout_delta,
        edges_removed,
        updates_reduced,
        boundaries_resolved,
    }
}
