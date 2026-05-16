use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub enum SecurityNodeKind {
    Source,
    Sink,
    Boundary,
    Sanitizer,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct SecurityNode {
    pub symbol: String,
    pub kind: SecurityNodeKind,
    pub label: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct SecurityFlow {
    pub from: String,
    pub to: String,
    pub path: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct BoundaryViolation {
    pub from: String,
    pub to: String,
    pub boundary: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SecurityTopology {
    pub nodes: BTreeMap<String, SecurityNode>,
    pub edges: BTreeMap<String, BTreeSet<String>>,
    pub boundaries: BTreeMap<String, BTreeSet<String>>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct SecurityReport {
    pub flows: Vec<SecurityFlow>,
    pub boundary_violations: Vec<BoundaryViolation>,
    pub sources: Vec<String>,
    pub sinks: Vec<String>,
}

impl SecurityTopology {
    pub fn register_node(
        &mut self,
        symbol: impl Into<String>,
        kind: SecurityNodeKind,
        label: impl Into<String>,
    ) {
        let symbol = symbol.into();
        self.nodes.insert(
            symbol.clone(),
            SecurityNode {
                symbol,
                kind,
                label: label.into(),
            },
        );
    }

    pub fn register_flow_edge(&mut self, from: impl Into<String>, to: impl Into<String>) {
        self.edges.entry(from.into()).or_default().insert(to.into());
    }

    pub fn register_boundary_member(
        &mut self,
        boundary: impl Into<String>,
        symbol: impl Into<String>,
    ) {
        self.boundaries
            .entry(boundary.into())
            .or_default()
            .insert(symbol.into());
    }

    pub fn trace_flows(&self, max_depth: usize, max_paths: usize) -> SecurityReport {
        let mut report = SecurityReport::default();
        let sources: Vec<_> = self
            .nodes
            .values()
            .filter(|n| n.kind == SecurityNodeKind::Source)
            .map(|n| n.symbol.clone())
            .collect();
        let sinks: BTreeSet<_> = self
            .nodes
            .values()
            .filter(|n| n.kind == SecurityNodeKind::Sink)
            .map(|n| n.symbol.clone())
            .collect();

        report.sources = sources.clone();
        report.sinks = sinks.iter().cloned().collect();

        for source in sources {
            let mut queue = VecDeque::new();
            queue.push_back((source.clone(), vec![source.clone()], 0usize));
            let mut visited = BTreeSet::new();

            while let Some((current, path, depth)) = queue.pop_front() {
                if report.flows.len() >= max_paths || depth > max_depth {
                    break;
                }
                if !visited.insert((current.clone(), depth)) {
                    continue;
                }
                if depth > 0 && sinks.contains(&current) {
                    report.flows.push(SecurityFlow {
                        from: source.clone(),
                        to: current.clone(),
                        path: path.clone(),
                    });
                    continue;
                }
                if let Some(nexts) = self.edges.get(&current) {
                    for next in nexts {
                        let mut next_path = path.clone();
                        next_path.push(next.clone());
                        queue.push_back((next.clone(), next_path, depth + 1));
                    }
                }
            }
        }

        report.flows.sort();
        report.flows.dedup();
        report
    }

    pub fn detect_boundary_violations(&self) -> Vec<BoundaryViolation> {
        let mut ownership = BTreeMap::new();
        for (boundary, members) in &self.boundaries {
            for member in members {
                ownership.insert(member.clone(), boundary.clone());
            }
        }

        let mut violations = Vec::new();
        for (from, tos) in &self.edges {
            let from_boundary = ownership.get(from);
            for to in tos {
                let to_boundary = ownership.get(to);
                if let (Some(a), Some(b)) = (from_boundary, to_boundary) {
                    if a != b {
                        violations.push(BoundaryViolation {
                            from: from.clone(),
                            to: to.clone(),
                            boundary: format!("{} -> {}", a, b),
                        });
                    }
                }
            }
        }
        violations.sort();
        violations.dedup();
        violations
    }
}
