//! Rust-native service topology scanner for production MCP and dashboard paths.
//! Python must not provide production topology fallback logic.

use once_cell::sync::Lazy;
use parking_lot::RwLock;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::UNIX_EPOCH;
use walkdir::WalkDir;

const MAX_FILE_BYTES: u64 = 1_000_000;
const MAX_FILES: usize = 10_000;

const IGNORE_DIRS: &[&str] = &[
    ".git", "target", "node_modules", ".pi_lite", "venv", ".venv", "__pycache__",
    "dist", "build", ".pytest_cache", "coverage", "logs",
];

const SOURCE_EXTS: &[&str] = &["py", "js", "jsx", "tsx", "go", "rs", "ts"];
const CONTRACT_EXTS: &[&str] = &["proto", "graphql", "gql", "json", "yaml", "yml"];

static TOPOLOGY_CACHE: Lazy<RwLock<BTreeMap<String, CachedTopology>>> = Lazy::new(|| RwLock::new(BTreeMap::new()));
static LAST_ROOT: Lazy<RwLock<Option<String>>> = Lazy::new(|| RwLock::new(None));
static LAST_CACHED: Lazy<RwLock<Option<bool>>> = Lazy::new(|| RwLock::new(None));
static CACHE_HITS: AtomicU64 = AtomicU64::new(0);
static CACHE_MISSES: AtomicU64 = AtomicU64::new(0);
static CACHE_INVALIDATIONS: AtomicU64 = AtomicU64::new(0);

#[derive(Debug, Clone)]
struct CachedTopology {
    signature: TopologySignature,
    topology: ServiceTopology,
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct TopologySignature {
    files: usize,
    total_bytes: u64,
    latest_mtime_ns: u128,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct TopologyCacheStats {
    pub roots: usize,
    pub hits: u64,
    pub misses: u64,
    pub invalidations: u64,
    pub last_root: Option<String>,
    pub last_cached: Option<bool>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct HttpRoute {
    pub file: String,
    pub service: String,
    pub method: String,
    pub path: String,
    pub framework: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct ProtoRpc {
    pub file: String,
    pub service: String,
    pub rpc: String,
    pub request: Option<String>,
    pub response: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct MessageTopic {
    pub file: String,
    pub service: String,
    pub topic: String,
    pub role: String,
    pub protocol: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct DeploymentUnit {
    pub file: String,
    pub service: String,
    pub kind: String,
    pub name: String,
    pub image: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ServiceTopology {
    pub root: String,
    pub services: Vec<String>,
    pub http_routes: Vec<HttpRoute>,
    pub proto_rpcs: Vec<ProtoRpc>,
    pub topics: Vec<MessageTopic>,
    pub deployments: Vec<DeploymentUnit>,
    pub files_scanned: usize,
    pub truncated: bool,
    pub cached: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ServiceFlow {
    pub root: String,
    pub service: Option<String>,
    pub deployments: Vec<DeploymentUnit>,
    pub http_routes: Vec<HttpRoute>,
    pub proto_rpcs: Vec<ProtoRpc>,
    pub topics: Vec<MessageTopic>,
    pub cached: bool,
}

pub fn get_topology_cache_stats() -> TopologyCacheStats {
    TopologyCacheStats {
        roots: TOPOLOGY_CACHE.read().len(),
        hits: CACHE_HITS.load(Ordering::Relaxed),
        misses: CACHE_MISSES.load(Ordering::Relaxed),
        invalidations: CACHE_INVALIDATIONS.load(Ordering::Relaxed),
        last_root: LAST_ROOT.read().clone(),
        last_cached: *LAST_CACHED.read(),
    }
}

pub fn scan_service_topology(root_path: impl AsRef<Path>) -> ServiceTopology {
    let root = root_path.as_ref().canonicalize().unwrap_or_else(|_| root_path.as_ref().to_path_buf());
    let paths = candidate_files(&root);
    scan_service_topology_from_paths(&root, paths, false)
}

pub fn scan_service_topology_cached(root_path: impl AsRef<Path>) -> ServiceTopology {
    let root = root_path.as_ref().canonicalize().unwrap_or_else(|_| root_path.as_ref().to_path_buf());
    let root_key = root.to_string_lossy().to_string();
    let paths = candidate_files(&root);
    let signature = topology_signature(&paths);

    *LAST_ROOT.write() = Some(root_key.clone());

    if let Some(entry) = TOPOLOGY_CACHE.read().get(&root_key) {
        if entry.signature == signature {
            CACHE_HITS.fetch_add(1, Ordering::Relaxed);
            *LAST_CACHED.write() = Some(true);
            let mut topology = entry.topology.clone();
            topology.cached = true;
            return topology;
        }
        CACHE_INVALIDATIONS.fetch_add(1, Ordering::Relaxed);
    }

    CACHE_MISSES.fetch_add(1, Ordering::Relaxed);
    *LAST_CACHED.write() = Some(false);
    let topology = scan_service_topology_from_paths(&root, paths, false);
    TOPOLOGY_CACHE.write().insert(root_key, CachedTopology { signature, topology: topology.clone() });
    topology
}

pub fn trace_service_flow(root_path: impl AsRef<Path>, service: Option<&str>) -> ServiceFlow {
    flow_from_topology(scan_service_topology(root_path), service)
}

pub fn trace_service_flow_cached(root_path: impl AsRef<Path>, service: Option<&str>) -> ServiceFlow {
    flow_from_topology(scan_service_topology_cached(root_path), service)
}

fn flow_from_topology(topo: ServiceTopology, service: Option<&str>) -> ServiceFlow {
    let selected = service.map(|s| s.to_lowercase());
    let cached = topo.cached;
    let related_route = |item: &HttpRoute| related(&selected, &[&item.service, &item.file, &item.path]);
    let related_rpc = |item: &ProtoRpc| related(&selected, &[&item.service, &item.file, &item.rpc]);
    let related_topic = |item: &MessageTopic| related(&selected, &[&item.service, &item.file, &item.topic]);
    let related_deployment = |item: &DeploymentUnit| related(&selected, &[&item.service, &item.file, &item.name]);

    ServiceFlow {
        root: topo.root,
        service: service.map(|s| s.to_string()),
        deployments: topo.deployments.into_iter().filter(related_deployment).collect(),
        http_routes: topo.http_routes.into_iter().filter(related_route).collect(),
        proto_rpcs: topo.proto_rpcs.into_iter().filter(related_rpc).collect(),
        topics: topo.topics.into_iter().filter(related_topic).collect(),
        cached,
    }
}

fn scan_service_topology_from_paths(root: &Path, paths: Vec<PathBuf>, cached: bool) -> ServiceTopology {
    let mut services = BTreeSet::new();
    let mut routes = BTreeSet::new();
    let mut rpcs = BTreeSet::new();
    let mut topics = BTreeSet::new();
    let mut deployments = BTreeSet::new();
    let mut files_scanned = 0usize;

    for path in paths {
        if files_scanned >= MAX_FILES { break; }
        files_scanned += 1;
        services.insert(service_for(root, &path));
        let text = read_text(&path);
        if text.is_empty() { continue; }
        let rel = rel_path(root, &path);
        let service = service_for(root, &path);
        let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("").to_lowercase();

        if SOURCE_EXTS.contains(&ext.as_str()) {
            for item in scan_http_routes(&rel, &service, &text) { routes.insert(item); }
            for item in scan_topics(&rel, &service, &text) { topics.insert(item); }
        }
        if ext == "proto" {
            for item in scan_proto(&rel, &text) {
                services.insert(item.service.clone());
                rpcs.insert(item);
            }
        }
        if ext == "yaml" || ext == "yml" || name.starts_with("dockerfile") {
            for item in scan_deployments(&rel, &service, &name, &text) {
                services.insert(item.service.clone());
                deployments.insert(item);
            }
        }
    }

    ServiceTopology {
        root: root.to_string_lossy().to_string(),
        services: services.into_iter().collect(),
        http_routes: routes.into_iter().collect(),
        proto_rpcs: rpcs.into_iter().collect(),
        topics: topics.into_iter().collect(),
        deployments: deployments.into_iter().collect(),
        files_scanned,
        truncated: files_scanned >= MAX_FILES,
        cached,
    }
}

fn topology_signature(paths: &[PathBuf]) -> TopologySignature {
    let mut total_bytes = 0u64;
    let mut latest_mtime_ns = 0u128;
    for path in paths {
        if let Ok(meta) = fs::metadata(path) {
            total_bytes = total_bytes.saturating_add(meta.len());
            if let Ok(modified) = meta.modified() {
                if let Ok(delta) = modified.duration_since(UNIX_EPOCH) {
                    latest_mtime_ns = latest_mtime_ns.max(delta.as_nanos());
                }
            }
        }
    }
    TopologySignature { files: paths.len(), total_bytes, latest_mtime_ns }
}

fn candidate_files(root: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    for entry in WalkDir::new(root).follow_links(false).into_iter().filter_map(Result::ok) {
        let path = entry.path();
        if !path.is_file() || is_ignored(path) { continue; }
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("").to_lowercase();
        let ext = path.extension().and_then(|e| e.to_str()).unwrap_or("").to_lowercase();
        if SOURCE_EXTS.contains(&ext.as_str()) || CONTRACT_EXTS.contains(&ext.as_str()) || name.starts_with("dockerfile") {
            out.push(path.to_path_buf());
        }
        if out.len() >= MAX_FILES { break; }
    }
    out.sort_by(|a, b| a.to_string_lossy().cmp(&b.to_string_lossy()));
    out
}

fn is_ignored(path: &Path) -> bool {
    path.components().any(|c| {
        let part = c.as_os_str().to_string_lossy();
        IGNORE_DIRS.contains(&part.as_ref())
    })
}

fn read_text(path: &Path) -> String {
    match fs::metadata(path) {
        Ok(meta) if meta.len() <= MAX_FILE_BYTES => fs::read_to_string(path).unwrap_or_default(),
        _ => String::new(),
    }
}

fn rel_path(root: &Path, path: &Path) -> String {
    path.strip_prefix(root).unwrap_or(path).to_string_lossy().replace('\\', "/")
}

fn service_for(root: &Path, path: &Path) -> String {
    let rel = path.strip_prefix(root).unwrap_or(path);
    let ignored = ["src", "app", "lib", "server", "api", "internal"];
    let parts: Vec<String> = rel.components().map(|c| c.as_os_str().to_string_lossy().to_string()).filter(|p| !ignored.contains(&p.as_str())).collect();
    for marker in ["services", "service", "apps", "packages", "crates", "cmd"] {
        if let Some(idx) = parts.iter().position(|p| p == marker) {
            if let Some(next) = parts.get(idx + 1) { return next.clone(); }
        }
    }
    if parts.len() > 1 { parts[0].clone() } else { "root".to_string() }
}

fn scan_http_routes(file: &str, service: &str, text: &str) -> Vec<HttpRoute> {
    let mut out = Vec::new();
    let router_prefixes = fastapi_router_prefixes(text);

    for line in text.lines() {
        let lower = line.to_lowercase();
        for method in ["get", "post", "put", "patch", "delete", "options", "head"] {
            let dot = format!(".{method}(");
            if lower.contains(&dot) {
                if let Some(path) = first_quoted_after(line, &dot) {
                    let receiver = receiver_before_dot_call(line, method);
                    let prefix = receiver.as_ref().and_then(|r| router_prefixes.get(r)).map(String::as_str).unwrap_or("");
                    let framework = if line.trim_start().starts_with('@') { "FastAPI" } else { "Express" };
                    out.push(HttpRoute { file: file.into(), service: service.into(), method: method.to_uppercase(), path: join_paths(prefix, &path), framework: framework.into() });
                }
            }
            let decorator = format!("@{}(", capitalize(method));
            if lower.contains(&decorator.to_lowercase()) {
                if let Some(path) = first_quoted(line) {
                    out.push(HttpRoute { file: file.into(), service: service.into(), method: method.to_uppercase(), path, framework: "NestJS".into() });
                }
            }
        }

        if lower.contains(".websocket(") {
            if let Some(path) = first_quoted_after(line, ".websocket(") {
                let receiver = receiver_before_dot_call(line, "websocket");
                let prefix = receiver.as_ref().and_then(|r| router_prefixes.get(r)).map(String::as_str).unwrap_or("");
                out.push(HttpRoute { file: file.into(), service: service.into(), method: "WEBSOCKET".into(), path: join_paths(prefix, &path), framework: "FastAPI".into() });
            }
        }

        if lower.contains(".websocket_route(") {
            if let Some(path) = first_quoted_after(line, ".websocket_route(") {
                let receiver = receiver_before_dot_call(line, "websocket_route");
                let prefix = receiver.as_ref().and_then(|r| router_prefixes.get(r)).map(String::as_str).unwrap_or("");
                out.push(HttpRoute { file: file.into(), service: service.into(), method: "WEBSOCKET".into(), path: join_paths(prefix, &path), framework: "Starlette".into() });
            }
        }

        if lower.contains(".route(") {
            if let Some(path) = first_quoted_after(line, ".route(") {
                let receiver = receiver_before_dot_call(line, "route");
                let prefix = receiver.as_ref().and_then(|r| router_prefixes.get(r)).map(String::as_str).unwrap_or("");
                out.push(HttpRoute { file: file.into(), service: service.into(), method: "GET".into(), path: join_paths(prefix, &path), framework: "Flask".into() });
            }
        }
        if lower.contains("handlefunc(") || lower.contains("handle(") {
            if let Some(path) = first_quoted(line) {
                out.push(HttpRoute { file: file.into(), service: service.into(), method: "ANY".into(), path, framework: "Go".into() });
            }
        }
    }
    out
}

fn fastapi_router_prefixes(text: &str) -> BTreeMap<String, String> {
    let mut prefixes = BTreeMap::new();
    prefixes.insert("app".to_string(), String::new());
    for line in text.lines() {
        let trimmed = line.trim();
        if !trimmed.contains("APIRouter(") || !trimmed.contains('=') {
            continue;
        }
        if let Some((lhs, rhs)) = trimmed.split_once('=') {
            let name = lhs.trim().split_whitespace().last().unwrap_or("");
            if name.is_empty() {
                continue;
            }
            let prefix = keyword_string_arg(rhs, "prefix").unwrap_or_default();
            prefixes.insert(name.to_string(), normalize_path(&prefix));
        }
    }
    prefixes
}

fn keyword_string_arg(text: &str, key: &str) -> Option<String> {
    let marker = format!("{key}=");
    let idx = text.find(&marker)? + marker.len();
    first_quoted(&text[idx..])
}

fn receiver_before_dot_call(line: &str, method: &str) -> Option<String> {
    let lower = line.to_lowercase();
    let marker = format!(".{method}(");
    let idx = lower.find(&marker)?;
    let before = line[..idx].trim_end();
    let receiver = before
        .chars()
        .rev()
        .take_while(|c| c.is_ascii_alphanumeric() || *c == '_')
        .collect::<String>()
        .chars()
        .rev()
        .collect::<String>();
    if receiver.is_empty() { None } else { Some(receiver) }
}

fn join_paths(prefix: &str, path: &str) -> String {
    let prefix = normalize_path(prefix);
    let path = normalize_path(path);
    if prefix == "/" || prefix.is_empty() {
        return path;
    }
    if path == "/" || path.is_empty() {
        return prefix;
    }
    format!("{}/{}", prefix.trim_end_matches('/'), path.trim_start_matches('/'))
}

fn normalize_path(path: &str) -> String {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let normalized = format!("/{}", trimmed.trim_matches('/'));
    if normalized == "/" { "/".to_string() } else { normalized }
}

fn scan_proto(file: &str, text: &str) -> Vec<ProtoRpc> {
    let mut out = Vec::new();
    let mut current_service: Option<String> = None;
    for line in text.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed.strip_prefix("service ") {
            current_service = rest.split_whitespace().next().map(|s| s.trim_matches('{').to_string());
        }
        if let Some(rest) = trimmed.strip_prefix("rpc ") {
            if let Some(service) = current_service.clone() {
                let rpc = rest.split_whitespace().next().unwrap_or("").to_string();
                let request = between(rest, "(", ")").map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
                let response = rest.split("returns").nth(1).and_then(|s| between(s, "(", ")")).map(str::trim).filter(|s| !s.is_empty()).map(str::to_string);
                if !rpc.is_empty() { out.push(ProtoRpc { file: file.into(), service, rpc, request, response }); }
            }
        }
    }
    out
}

fn scan_topics(file: &str, service: &str, text: &str) -> Vec<MessageTopic> {
    let mut out = Vec::new();
    for line in text.lines() {
        let lower = line.to_lowercase();
        let patterns = [("publish(", "publish"), ("send(", "publish"), ("emit(", "publish"), ("subscribe(", "consume"), ("consumer(", "consume"), ("listen(", "consume"), ("receive(", "consume"), ("topic", "unknown"), ("queue", "unknown"), ("channel", "unknown")];
        for (needle, role) in patterns {
            if lower.contains(needle) {
                if let Some(topic) = first_quoted(line) {
                    out.push(MessageTopic { file: file.into(), service: service.into(), topic, role: role.into(), protocol: "message".into() });
                }
            }
        }
    }
    out
}

fn scan_deployments(file: &str, service: &str, name: &str, text: &str) -> Vec<DeploymentUnit> {
    let mut out = Vec::new();
    if name.starts_with("docker-compose") || file.contains("docker-compose") {
        let mut in_services = false;
        for line in text.lines() {
            if line.trim() == "services:" { in_services = true; continue; }
            if in_services && line.starts_with("  ") && !line.starts_with("    ") && line.trim_end().ends_with(':') {
                let svc = line.trim().trim_end_matches(':').to_string();
                out.push(DeploymentUnit { file: file.into(), service: svc.clone(), kind: "compose_service".into(), name: svc, image: None });
            }
        }
    }
    if file.ends_with(".yaml") || file.ends_with(".yml") {
        let kind = yaml_value(text, "kind");
        let meta_name = yaml_value(text, "name");
        let image = yaml_value(text, "image");
        if let (Some(kind), Some(unit_name)) = (kind, meta_name) {
            out.push(DeploymentUnit { file: file.into(), service: unit_name.clone(), kind, name: unit_name, image });
        }
    }
    if name.starts_with("dockerfile") {
        out.push(DeploymentUnit { file: file.into(), service: service.into(), kind: "dockerfile".into(), name: service.into(), image: None });
    }
    out
}

fn related(selected: &Option<String>, fields: &[&str]) -> bool {
    match selected { None => true, Some(value) => fields.iter().any(|f| f.to_lowercase().contains(value)) }
}

fn first_quoted_after(line: &str, marker: &str) -> Option<String> {
    let idx = line.to_lowercase().find(&marker.to_lowercase())?;
    first_quoted(&line[idx..])
}

fn first_quoted(line: &str) -> Option<String> {
    let bytes = line.as_bytes();
    for (idx, b) in bytes.iter().enumerate() {
        if *b == b'\'' || *b == b'\"' {
            let quote = *b;
            let rest = &bytes[idx + 1..];
            if let Some(end) = rest.iter().position(|c| *c == quote) {
                return Some(String::from_utf8_lossy(&rest[..end]).to_string());
            }
        }
    }
    None
}

fn between<'a>(text: &'a str, start: &str, end: &str) -> Option<&'a str> {
    let s = text.find(start)? + start.len();
    let e = text[s..].find(end)? + s;
    Some(&text[s..e])
}

fn yaml_value(text: &str, key: &str) -> Option<String> {
    let prefix = format!("{key}:");
    for line in text.lines() {
        let trimmed = line.trim();
        if let Some(value) = trimmed.strip_prefix(&prefix) {
            let value = value.trim().trim_matches('"').trim_matches('\'');
            if !value.is_empty() { return Some(value.to_string()); }
        }
    }
    None
}

fn capitalize(value: &str) -> String {
    let mut chars = value.chars();
    match chars.next() { Some(first) => first.to_uppercase().collect::<String>() + chars.as_str(), None => String::new() }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    fn write(path: &Path, content: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, content).unwrap();
    }

    #[test]
    fn cached_scan_exports_stats() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("services/a/app.py"), "router.get(\"/a\", handler)\n");
        let _ = scan_service_topology_cached(dir.path());
        let _ = scan_service_topology_cached(dir.path());
        let stats = get_topology_cache_stats();
        assert!(stats.roots >= 1);
        assert!(stats.hits >= 1);
        assert_eq!(stats.last_cached, Some(true));
    }

    #[test]
    fn cached_scan_invalidates_after_file_change() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("services/a/app.py");
        write(&path, "router.get(\"/a\", handler)\n");
        let _ = scan_service_topology_cached(dir.path());
        write(&path, "router.get(\"/b\", handler)\n");
        let changed = scan_service_topology_cached(dir.path());
        assert!(!changed.cached);
        assert!(changed.http_routes.iter().any(|r| r.path == "/b"));
    }

    #[test]
    fn service_flow_filters_by_service() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("services/orders/app.py"), "router.get(\"/orders\", handler)\npublish(\"orders.created\")\n");
        write(&dir.path().join("services/billing/app.py"), "router.get(\"/billing\", handler)\npublish(\"billing.created\")\n");
        let flow = trace_service_flow(dir.path(), Some("orders"));
        assert!(!flow.cached);
        assert_eq!(flow.http_routes.iter().map(|r| r.path.clone()).collect::<Vec<_>>(), vec!["/orders".to_string()]);
        assert_eq!(flow.topics.iter().map(|t| t.topic.clone()).collect::<Vec<_>>(), vec!["orders.created".to_string()]);
    }

    #[test]
    fn fastapi_prefix_and_websocket_routes_are_resolved() {
        let routes = scan_http_routes(
            "backend/api/live/ws.py",
            "backend",
            r#"
from fastapi import APIRouter
router = APIRouter(prefix="/api/live")

@router.get("/settings")
def settings():
    pass

@router.websocket("/stream")
async def stream(ws):
    pass
"#,
        );
        assert!(routes.iter().any(|r| r.method == "GET" && r.path == "/api/live/settings" && r.framework == "FastAPI"));
        assert!(routes.iter().any(|r| r.method == "WEBSOCKET" && r.path == "/api/live/stream" && r.framework == "FastAPI"));
    }

    #[test]
    fn fastapi_multiple_router_prefixes_are_deterministic() {
        let routes = scan_http_routes(
            "backend/api/admin/monitoring.py",
            "backend",
            r#"
admin_router = APIRouter(prefix="/api/admin")
live_router = APIRouter(prefix="/api/live")

@live_router.post("/ingest")
def ingest():
    pass

@admin_router.delete("/sessions/{id}")
def delete_session():
    pass
"#,
        );
        let mut paths = routes.iter().map(|r| format!("{} {}", r.method, r.path)).collect::<Vec<_>>();
        paths.sort();
        assert_eq!(paths, vec!["DELETE /api/admin/sessions/{id}".to_string(), "POST /api/live/ingest".to_string()]);
    }

    #[test]
    fn output_is_deterministic() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("services/b/app.py"), "router.get(\"/b\", handler)\n");
        write(&dir.path().join("services/a/app.py"), "router.get(\"/a\", handler)\n");
        let first = scan_service_topology(dir.path());
        let second = scan_service_topology(dir.path());
        assert_eq!(first, second);
        assert_eq!(first.http_routes.iter().map(|r| r.service.clone()).collect::<Vec<_>>(), vec!["a".to_string(), "b".to_string()]);
    }
}
