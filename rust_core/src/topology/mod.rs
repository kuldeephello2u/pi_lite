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
const MAX_CLIENT_CALL_LINES: usize = 16;
const IGNORE_DIRS: &[&str] = &[
    ".git",
    "target",
    "node_modules",
    ".pi_lite",
    "venv",
    ".venv",
    ".venv_audit",
    "__pycache__",
    "dist",
    "build",
    ".dart_tool",
    ".pytest_cache",
    "coverage",
    "logs",
    ".pub-cache",
    ".symlinks",
];
const SOURCE_EXTS: &[&str] = &["py", "js", "jsx", "tsx", "go", "rs", "ts", "dart"];
const SERVER_ROUTE_EXTS: &[&str] = &["py", "go"];
const CLIENT_EXTS: &[&str] = &["js", "jsx", "ts", "tsx", "dart"];
const CONTRACT_EXTS: &[&str] = &["proto", "graphql", "gql", "json", "yaml", "yml"];

static TOPOLOGY_CACHE: Lazy<RwLock<BTreeMap<String, CachedTopology>>> =
    Lazy::new(|| RwLock::new(BTreeMap::new()));
static FILE_FACT_CACHE: Lazy<RwLock<BTreeMap<String, BTreeMap<String, CachedFileFacts>>>> =
    Lazy::new(|| RwLock::new(BTreeMap::new()));
static PROJECT_CONSTANT_SIGNATURES: Lazy<RwLock<BTreeMap<String, String>>> =
    Lazy::new(|| RwLock::new(BTreeMap::new()));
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
#[derive(Debug, Clone)]
struct CachedFileFacts {
    signature: FileSignature,
    facts: FileTopologyFacts,
}
#[derive(Debug, Clone, PartialEq, Eq)]
struct TopologySignature {
    files: usize,
    total_bytes: u64,
    latest_mtime_ns: u128,
}
#[derive(Debug, Clone, PartialEq, Eq)]
struct FileSignature {
    size_bytes: u64,
    mtime_ns: u128,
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
pub struct SchemaField {
    pub name: String,
    pub type_name: String,
    pub required: bool,
    pub default: Option<String>,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct ApiSchema {
    pub file: String,
    pub service: String,
    pub name: String,
    pub fields: Vec<SchemaField>,
    pub source: String,
    pub confidence: u8,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct RouteSchema {
    pub file: String,
    pub service: String,
    pub method: String,
    pub path: String,
    pub request_schema: Option<String>,
    pub response_schema: Option<String>,
    pub source: String,
    pub confidence: u8,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct WebSocketMessage {
    pub file: String,
    pub service: String,
    pub route_path: String,
    pub role: String,
    pub message_type: String,
    pub source: String,
    pub confidence: u8,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct ClientApiCall {
    pub file: String,
    pub service: String,
    pub method: String,
    pub path: String,
    pub framework: String,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct RouteLink {
    pub client_file: String,
    pub client_service: String,
    pub client_method: String,
    pub client_path: String,
    pub server_file: String,
    pub server_service: String,
    pub server_method: String,
    pub server_path: String,
    pub confidence: u8,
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
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct FileTopologyFacts {
    pub file: String,
    pub service: String,
    pub size_bytes: u64,
    pub mtime_ns: u128,
    pub http_routes: Vec<HttpRoute>,
    pub api_schemas: Vec<ApiSchema>,
    pub route_schemas: Vec<RouteSchema>,
    pub websocket_messages: Vec<WebSocketMessage>,
    pub client_calls: Vec<ClientApiCall>,
    pub proto_rpcs: Vec<ProtoRpc>,
    pub topics: Vec<MessageTopic>,
    pub deployments: Vec<DeploymentUnit>,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ServiceTopology {
    pub root: String,
    pub services: Vec<String>,
    pub http_routes: Vec<HttpRoute>,
    pub api_schemas: Vec<ApiSchema>,
    pub route_schemas: Vec<RouteSchema>,
    pub websocket_messages: Vec<WebSocketMessage>,
    pub client_calls: Vec<ClientApiCall>,
    pub route_links: Vec<RouteLink>,
    pub proto_rpcs: Vec<ProtoRpc>,
    pub topics: Vec<MessageTopic>,
    pub deployments: Vec<DeploymentUnit>,
    pub file_facts: Vec<FileTopologyFacts>,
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
    pub api_schemas: Vec<ApiSchema>,
    pub route_schemas: Vec<RouteSchema>,
    pub websocket_messages: Vec<WebSocketMessage>,
    pub client_calls: Vec<ClientApiCall>,
    pub route_links: Vec<RouteLink>,
    pub proto_rpcs: Vec<ProtoRpc>,
    pub topics: Vec<MessageTopic>,
    pub file_facts: Vec<FileTopologyFacts>,
    pub cached: bool,
}

pub fn get_topology_cache_stats() -> TopologyCacheStats {
    TopologyCacheStats {
        roots: FILE_FACT_CACHE
            .read()
            .len()
            .max(TOPOLOGY_CACHE.read().len()),
        hits: CACHE_HITS.load(Ordering::Relaxed),
        misses: CACHE_MISSES.load(Ordering::Relaxed),
        invalidations: CACHE_INVALIDATIONS.load(Ordering::Relaxed),
        last_root: LAST_ROOT.read().clone(),
        last_cached: *LAST_CACHED.read(),
    }
}

pub fn scan_service_topology(root_path: impl AsRef<Path>) -> ServiceTopology {
    let root = root_path
        .as_ref()
        .canonicalize()
        .unwrap_or_else(|_| root_path.as_ref().to_path_buf());
    scan_service_topology_from_paths(&root, candidate_files(&root), false)
}
pub fn scan_service_topology_cached(root_path: impl AsRef<Path>) -> ServiceTopology {
    let root = root_path
        .as_ref()
        .canonicalize()
        .unwrap_or_else(|_| root_path.as_ref().to_path_buf());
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
    let topology = scan_service_topology_incremental(&root, &root_key, paths);
    TOPOLOGY_CACHE.write().insert(
        root_key,
        CachedTopology {
            signature,
            topology: topology.clone(),
        },
    );
    topology
}
pub fn trace_service_flow(root_path: impl AsRef<Path>, service: Option<&str>) -> ServiceFlow {
    flow_from_topology(scan_service_topology(root_path), service)
}
pub fn trace_service_flow_cached(
    root_path: impl AsRef<Path>,
    service: Option<&str>,
) -> ServiceFlow {
    flow_from_topology(scan_service_topology_cached(root_path), service)
}

fn flow_from_topology(topo: ServiceTopology, service: Option<&str>) -> ServiceFlow {
    let selected = service.map(|s| s.to_lowercase());
    let cached = topo.cached;
    let related_route =
        |item: &HttpRoute| related(&selected, &[&item.service, &item.file, &item.path]);
    let related_schema =
        |item: &ApiSchema| related(&selected, &[&item.service, &item.file, &item.name]);
    let related_route_schema = |item: &RouteSchema| {
        related(
            &selected,
            &[
                &item.service,
                &item.file,
                &item.path,
                item.request_schema.as_deref().unwrap_or(""),
                item.response_schema.as_deref().unwrap_or(""),
            ],
        )
    };
    let related_ws = |item: &WebSocketMessage| {
        related(
            &selected,
            &[
                &item.service,
                &item.file,
                &item.route_path,
                &item.message_type,
            ],
        )
    };
    let related_client =
        |item: &ClientApiCall| related(&selected, &[&item.service, &item.file, &item.path]);
    let related_link = |item: &RouteLink| {
        related(
            &selected,
            &[
                &item.client_service,
                &item.client_file,
                &item.client_path,
                &item.server_service,
                &item.server_file,
                &item.server_path,
            ],
        )
    };
    let related_rpc = |item: &ProtoRpc| related(&selected, &[&item.service, &item.file, &item.rpc]);
    let related_topic =
        |item: &MessageTopic| related(&selected, &[&item.service, &item.file, &item.topic]);
    let related_deployment =
        |item: &DeploymentUnit| related(&selected, &[&item.service, &item.file, &item.name]);
    let related_file = |item: &FileTopologyFacts| related(&selected, &[&item.service, &item.file]);
    ServiceFlow {
        root: topo.root,
        service: service.map(|s| s.to_string()),
        deployments: topo
            .deployments
            .into_iter()
            .filter(related_deployment)
            .collect(),
        http_routes: topo.http_routes.into_iter().filter(related_route).collect(),
        api_schemas: topo
            .api_schemas
            .into_iter()
            .filter(related_schema)
            .collect(),
        route_schemas: topo
            .route_schemas
            .into_iter()
            .filter(related_route_schema)
            .collect(),
        websocket_messages: topo
            .websocket_messages
            .into_iter()
            .filter(related_ws)
            .collect(),
        client_calls: topo
            .client_calls
            .into_iter()
            .filter(related_client)
            .collect(),
        route_links: topo.route_links.into_iter().filter(related_link).collect(),
        proto_rpcs: topo.proto_rpcs.into_iter().filter(related_rpc).collect(),
        topics: topo.topics.into_iter().filter(related_topic).collect(),
        file_facts: topo.file_facts.into_iter().filter(related_file).collect(),
        cached,
    }
}

fn scan_service_topology_from_paths(
    root: &Path,
    paths: Vec<PathBuf>,
    cached: bool,
) -> ServiceTopology {
    let project_constants = collect_project_constants(&paths);
    let mut facts = Vec::new();
    for path in paths.into_iter().take(MAX_FILES) {
        facts.push(scan_file_fact(root, &path, &project_constants));
    }
    topology_from_file_facts(root, facts, cached)
}
fn scan_service_topology_incremental(
    root: &Path,
    root_key: &str,
    paths: Vec<PathBuf>,
) -> ServiceTopology {
    println!("DEBUG_TOPO: Starting scan_service_topology_incremental for {}", paths.len());
    let project_constants = collect_project_constants(&paths);
    println!("DEBUG_TOPO: Done collect_project_constants");
    let constants_signature = project_constant_signature(&project_constants);
    let project_constants_changed = {
        let mut signatures = PROJECT_CONSTANT_SIGNATURES.write();
        let changed = signatures
            .get(root_key)
            .map(|existing| existing != &constants_signature)
            .unwrap_or(true);
        signatures.insert(root_key.to_string(), constants_signature);
        changed
    };
    let mut file_cache_by_root = FILE_FACT_CACHE.write();
    let file_cache = file_cache_by_root.entry(root_key.to_string()).or_default();
    let mut current_files = BTreeSet::new();
    for path in paths.into_iter().take(MAX_FILES) {
        println!("DEBUG_TOPO: Checking path: {}", path.display());
        let rel = rel_path(root, &path);
        current_files.insert(rel.clone());
        let signature = file_signature(&path);
        let ext = path
            .extension()
            .and_then(|e| e.to_str())
            .unwrap_or("")
            .to_lowercase();
        let must_rescan_for_constants =
            project_constants_changed && CLIENT_EXTS.contains(&ext.as_str());
        let unchanged = !must_rescan_for_constants
            && file_cache
                .get(&rel)
                .map(|entry| entry.signature == signature)
                .unwrap_or(false);
        if unchanged {
            continue;
        }
        let facts = scan_file_fact(root, &path, &project_constants);
        file_cache.insert(rel, CachedFileFacts { signature, facts });
    }
    file_cache.retain(|file, _| current_files.contains(file));
    let facts = file_cache
        .values()
        .map(|entry| entry.facts.clone())
        .collect::<Vec<_>>();
    topology_from_file_facts(root, facts, false)
}

fn scan_file_fact(
    root: &Path,
    path: &Path,
    project_constants: &BTreeMap<String, String>,
) -> FileTopologyFacts {
    println!("DEBUG_SCAN: {}", path.display());
    let text = read_text(path);
    let rel = rel_path(root, path);
    let service = service_for(root, path);
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .unwrap_or("")
        .to_lowercase();
    let name = path
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("")
        .to_lowercase();
    let mut file_routes = Vec::new();
    let mut file_api_schemas = Vec::new();
    let mut file_route_schemas = Vec::new();
    let mut file_ws_messages = Vec::new();
    let mut file_client_calls = Vec::new();
    let mut file_rpcs = Vec::new();
    let mut file_topics = Vec::new();
    let mut file_deployments = Vec::new();
    if !text.is_empty() {
        if SOURCE_EXTS.contains(&ext.as_str()) {
            if SERVER_ROUTE_EXTS.contains(&ext.as_str()) {
                file_routes = scan_http_routes(&rel, &service, &text);
            }
            if ext == "py" {
                file_api_schemas = scan_pydantic_schemas(&rel, &service, &text);
                file_route_schemas = scan_route_schemas(&rel, &service, &text);
                file_ws_messages = scan_websocket_messages(&rel, &service, &text, &file_routes);
            }
            file_client_calls =
                scan_client_api_calls(&rel, &service, &ext, &text, project_constants);
            file_topics = scan_topics(&rel, &service, &text);
        }
        if ext == "proto" {
            file_rpcs = scan_proto(&rel, &text);
        }
        if ext == "yaml" || ext == "yml" || name.starts_with("dockerfile") {
            file_deployments = scan_deployments(&rel, &service, &name, &text);
        }
    }
    let (size_bytes, mtime_ns) = file_metadata(path);
    FileTopologyFacts {
        file: rel,
        service,
        size_bytes,
        mtime_ns,
        http_routes: sorted_vec(file_routes),
        api_schemas: sorted_vec(file_api_schemas),
        route_schemas: sorted_vec(file_route_schemas),
        websocket_messages: sorted_vec(file_ws_messages),
        client_calls: sorted_vec(file_client_calls),
        proto_rpcs: sorted_vec(file_rpcs),
        topics: sorted_vec(file_topics),
        deployments: sorted_vec(file_deployments),
    }
}

fn topology_from_file_facts(
    root: &Path,
    facts: Vec<FileTopologyFacts>,
    cached: bool,
) -> ServiceTopology {
    let mut services = BTreeSet::new();
    let mut routes = BTreeSet::new();
    let mut api_schemas = BTreeSet::new();
    let mut route_schemas = BTreeSet::new();
    let mut websocket_messages = BTreeSet::new();
    let mut client_calls = BTreeSet::new();
    let mut rpcs = BTreeSet::new();
    let mut topics = BTreeSet::new();
    let mut deployments = BTreeSet::new();
    let mut sorted_facts = BTreeSet::new();
    for fact in facts {
        services.insert(fact.service.clone());
        for item in &fact.http_routes {
            routes.insert(item.clone());
        }
        for item in &fact.api_schemas {
            api_schemas.insert(item.clone());
        }
        for item in &fact.route_schemas {
            route_schemas.insert(item.clone());
        }
        for item in &fact.websocket_messages {
            websocket_messages.insert(item.clone());
        }
        for item in &fact.client_calls {
            client_calls.insert(item.clone());
        }
        for item in &fact.proto_rpcs {
            services.insert(item.service.clone());
            rpcs.insert(item.clone());
        }
        for item in &fact.topics {
            topics.insert(item.clone());
        }
        for item in &fact.deployments {
            services.insert(item.service.clone());
            deployments.insert(item.clone());
        }
        sorted_facts.insert(fact);
    }
    let files_scanned = sorted_facts.len();
    let route_links = link_client_calls(&client_calls, &routes);
    ServiceTopology {
        root: root.to_string_lossy().to_string(),
        services: services.into_iter().collect(),
        http_routes: routes.into_iter().collect(),
        api_schemas: api_schemas.into_iter().collect(),
        route_schemas: route_schemas.into_iter().collect(),
        websocket_messages: websocket_messages.into_iter().collect(),
        client_calls: client_calls.into_iter().collect(),
        route_links: route_links.into_iter().collect(),
        proto_rpcs: rpcs.into_iter().collect(),
        topics: topics.into_iter().collect(),
        deployments: deployments.into_iter().collect(),
        file_facts: sorted_facts.into_iter().collect(),
        files_scanned,
        truncated: files_scanned >= MAX_FILES,
        cached,
    }
}

fn sorted_vec<T: Ord>(mut values: Vec<T>) -> Vec<T> {
    values.sort();
    values.dedup();
    values
}
fn file_signature(path: &Path) -> FileSignature {
    let (size_bytes, mtime_ns) = file_metadata(path);
    FileSignature {
        size_bytes,
        mtime_ns,
    }
}
fn file_metadata(path: &Path) -> (u64, u128) {
    match fs::metadata(path) {
        Ok(meta) => {
            let mtime = meta
                .modified()
                .ok()
                .and_then(|m| m.duration_since(UNIX_EPOCH).ok())
                .map(|d| d.as_nanos())
                .unwrap_or(0);
            (meta.len(), mtime)
        }
        Err(_) => (0, 0),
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
    TopologySignature {
        files: paths.len(),
        total_bytes,
        latest_mtime_ns,
    }
}
fn project_constant_signature(constants: &BTreeMap<String, String>) -> String {
    constants
        .iter()
        .map(|(k, v)| format!("{k}={v}"))
        .collect::<Vec<_>>()
        .join("\n")
}
fn candidate_files(root: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    for entry in WalkDir::new(root)
        .follow_links(false)
        .into_iter()
        .filter_map(Result::ok)
    {
        let path = entry.path();
        if !path.is_file() || is_ignored(path) {
            continue;
        }
        let name = path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("")
            .to_lowercase();
        let ext = path
            .extension()
            .and_then(|e| e.to_str())
            .unwrap_or("")
            .to_lowercase();
        if SOURCE_EXTS.contains(&ext.as_str())
            || CONTRACT_EXTS.contains(&ext.as_str())
            || name.starts_with("dockerfile")
        {
            out.push(path.to_path_buf());
        }
        if out.len() >= MAX_FILES {
            break;
        }
    }
    out.sort_by(|a, b| a.to_string_lossy().cmp(&b.to_string_lossy()));
    out
}
fn is_ignored(path: &Path) -> bool {
    path.components()
        .any(|c| IGNORE_DIRS.contains(&c.as_os_str().to_string_lossy().as_ref()))
}
fn read_text(path: &Path) -> String {
    match fs::metadata(path) {
        Ok(meta) if meta.len() <= MAX_FILE_BYTES => fs::read_to_string(path).unwrap_or_default(),
        _ => String::new(),
    }
}
fn rel_path(root: &Path, path: &Path) -> String {
    path.strip_prefix(root)
        .unwrap_or(path)
        .to_string_lossy()
        .replace('\\', "/")
}

fn strip_comments(line: &str) -> String {
    let mut out = String::new();
    let mut in_quote: Option<char> = None;
    let chars: Vec<char> = line.chars().collect();
    let mut i = 0;
    while i < chars.len() {
        let c = chars[i];
        if let Some(q) = in_quote {
            if c == q {
                in_quote = None;
            }
            out.push(c);
        } else if c == '\'' || c == '"' || c == '`' {
            in_quote = Some(c);
            out.push(c);
        } else if c == '/' && i + 1 < chars.len() && chars[i + 1] == '/' {
            break;
        } else {
            out.push(c);
        }
        i += 1;
    }
    out
}
fn service_for(root: &Path, path: &Path) -> String {
    let rel = path.strip_prefix(root).unwrap_or(path);
    let ignored = ["src", "app", "lib", "server", "api", "internal"];
    let parts: Vec<String> = rel
        .components()
        .map(|c| c.as_os_str().to_string_lossy().to_string())
        .filter(|p| !ignored.contains(&p.as_str()))
        .collect();
    for marker in ["services", "service", "apps", "packages", "crates", "cmd"] {
        if let Some(idx) = parts.iter().position(|p| p == marker) {
            if let Some(next) = parts.get(idx + 1) {
                return next.clone();
            }
        }
    }
    if parts.len() > 1 {
        parts[0].clone()
    } else {
        "root".to_string()
    }
}

fn scan_http_routes(file: &str, service: &str, text: &str) -> Vec<HttpRoute> {
    let mut out = Vec::new();
    let is_python = file.ends_with(".py");
    let router_prefixes = fastapi_router_prefixes(text);
    let mut in_docstring = false;
    for line in text.lines() {
        let clean = strip_comments(line);
        let trimmed = clean.trim_start();
        let lower = clean.to_lowercase();

        if is_python {
            let delta = line.matches("\"\"\"").count() + line.matches("'''").count();
            let starts_inside_docstring = in_docstring;
            if delta % 2 != 0 {
                in_docstring = !in_docstring;
            }
            let starts_docstring_line = !starts_inside_docstring && delta > 0;
            if starts_inside_docstring || starts_docstring_line {
                continue;
            }

            if !trimmed.starts_with('@') {
                continue;
            }
        }

        for method in [
            "get",
            "post",
            "put",
            "patch",
            "delete",
            "options",
            "head",
            "websocket",
        ] {
            let dot = format!(".{method}(");
            if lower.contains(&dot) {
                if let Some(path) = first_quoted_after(&clean, &dot) {
                    let receiver = receiver_before_dot_call(&clean, method);
                    let prefix = receiver
                        .as_ref()
                        .and_then(|r| router_prefixes.get(r))
                        .map(String::as_str)
                        .unwrap_or("");
                    let framework = if trimmed.starts_with('@') {
                        "FastAPI"
                    } else {
                        "Express"
                    };
                    let m = if method == "websocket" {
                        "WEBSOCKET".to_string()
                    } else {
                        method.to_uppercase()
                    };
                    out.push(HttpRoute {
                        file: file.into(),
                        service: service.into(),
                        method: m,
                        path: join_paths(prefix, &path),
                        framework: framework.into(),
                    });
                }
            }
        }
        if lower.contains(".websocket_route(") {
            if let Some(path) = first_quoted_after(&clean, ".websocket_route(") {
                let receiver = receiver_before_dot_call(&clean, "websocket_route");
                let prefix = receiver
                    .as_ref()
                    .and_then(|r| router_prefixes.get(r))
                    .map(String::as_str)
                    .unwrap_or("");
                out.push(HttpRoute {
                    file: file.into(),
                    service: service.into(),
                    method: "WEBSOCKET".into(),
                    path: join_paths(prefix, &path),
                    framework: "Starlette".into(),
                });
            }
        }
        if lower.contains(".route(") {
            if let Some(path) = first_quoted_after(&clean, ".route(") {
                let receiver = receiver_before_dot_call(&clean, "route");
                let prefix = receiver
                    .as_ref()
                    .and_then(|r| router_prefixes.get(r))
                    .map(String::as_str)
                    .unwrap_or("");
                out.push(HttpRoute {
                    file: file.into(),
                    service: service.into(),
                    method: "GET".into(),
                    path: join_paths(prefix, &path),
                    framework: "Flask".into(),
                });
            }
        }
        if lower.contains("handlefunc(") || lower.contains("handle(") {
            if let Some(path) = first_quoted(&clean) {
                out.push(HttpRoute {
                    file: file.into(),
                    service: service.into(),
                    method: "ANY".into(),
                    path,
                    framework: "Go".into(),
                });
            }
        }
    }
    out
}

fn scan_pydantic_schemas(file: &str, service: &str, text: &str) -> Vec<ApiSchema> {
    let mut schemas = Vec::new();
    let lines = text.lines().collect::<Vec<_>>();
    let mut idx = 0usize;
    while idx < lines.len() {
        let clean = strip_comments(lines[idx]);
        let trimmed = clean.trim();
        if let Some(rest) = trimmed.strip_prefix("class ") {
            let name = rest
                .split(['(', ':'])
                .next()
                .unwrap_or("")
                .trim()
                .to_string();
            let bases = between(trimmed, "(", ")").unwrap_or("");
            if !name.is_empty() && is_pydantic_base(bases) {
                let mut fields = Vec::new();
                idx += 1;
                while idx < lines.len() {
                    let raw = lines[idx];
                    let field_clean = strip_comments(raw);
                    let field = field_clean.trim();
                    if field.starts_with("class ")
                        || (field.starts_with("def ")
                            && !raw.starts_with(' ')
                            && !raw.starts_with('\t'))
                    {
                        idx = idx.saturating_sub(1);
                        break;
                    }
                    if let Some(parsed) = parse_schema_field(field) {
                        fields.push(parsed);
                    }
                    idx += 1;
                }
                fields.sort_by(|a, b| a.name.cmp(&b.name));
                schemas.push(ApiSchema {
                    file: file.into(),
                    service: service.into(),
                    name,
                    fields,
                    source: "pydantic_basemodel".into(),
                    confidence: 94,
                });
            }
        }
        idx += 1;
    }
    schemas.sort();
    schemas.dedup();
    schemas
}
fn is_pydantic_base(bases: &str) -> bool {
    bases.split(',').any(|base| {
        let b = base.trim();
        b == "BaseModel" || b.ends_with(".BaseModel") || b.contains("BaseModel")
    })
}
fn parse_schema_field(line: &str) -> Option<SchemaField> {
    if line.is_empty()
        || line.starts_with('@')
        || line.starts_with('#')
        || line.starts_with("def ")
        || line.starts_with("class ")
    {
        return None;
    }
    let (name, rest) = line.split_once(':')?;
    let name = name.trim();
    if name.is_empty() || name.starts_with('_') || name.contains(' ') || name.contains('(') {
        return None;
    }
    let (type_name, default) = match rest.split_once('=') {
        Some((ty, default)) => (
            ty.trim(),
            Some(default.trim().trim_end_matches(',').to_string()),
        ),
        None => (rest.trim().trim_end_matches(','), None),
    };
    if type_name.is_empty() {
        return None;
    }
    let required =
        default.is_none() && !type_name.contains("Optional[") && !type_name.contains("None");
    Some(SchemaField {
        name: name.to_string(),
        type_name: type_name.to_string(),
        required,
        default,
    })
}
fn scan_route_schemas(file: &str, service: &str, text: &str) -> Vec<RouteSchema> {
    let router_prefixes = fastapi_router_prefixes(text);
    let mut out = Vec::new();
    struct PendingRoute {
        route: HttpRoute,
        decorator_response_schema: Option<String>,
    }
    let mut pending: Vec<PendingRoute> = Vec::new();
    for line in text.lines() {
        let clean = strip_comments(line);
        let trimmed = clean.trim();
        let lower = clean.to_lowercase();
        if trimmed.starts_with('@') {
            for method in [
                "get",
                "post",
                "put",
                "patch",
                "delete",
                "options",
                "head",
                "websocket",
            ] {
                let dot = format!(".{method}(");
                if lower.contains(&dot) {
                    if let Some(path) = first_quoted_after(&clean, &dot) {
                        let receiver = receiver_before_dot_call(&clean, method);
                        let prefix = receiver
                            .as_ref()
                            .and_then(|r| router_prefixes.get(r))
                            .map(String::as_str)
                            .unwrap_or("");
                        let m = if method == "websocket" {
                            "WEBSOCKET".to_string()
                        } else {
                            method.to_uppercase()
                        };
                        let decorator_response_schema = response_model_from_decorator(&clean);
                        pending.push(PendingRoute {
                            route: HttpRoute {
                                file: file.into(),
                                service: service.into(),
                                method: m,
                                path: join_paths(prefix, &path),
                                framework: "FastAPI".into(),
                            },
                            decorator_response_schema,
                        });
                    }
                }
            }
            continue;
        }
        if is_python_function_def(trimmed) && !pending.is_empty() {
            let request_schema = request_schema_from_signature(trimmed);
            let response_schema_hint = response_schema_from_signature(trimmed);
            for p in pending.drain(..) {
                let response_schema = response_schema_hint
                    .clone()
                    .or(p.decorator_response_schema.clone());

                if request_schema.is_some() || response_schema.is_some() {
                    let source = if response_schema_hint.is_some() && request_schema.is_some() {
                        "fastapi_type_hint"
                    } else if p.decorator_response_schema.is_some() && request_schema.is_some() {
                        "fastapi_contract"
                    } else if p.decorator_response_schema.is_some() {
                        "fastapi_response_model"
                    } else {
                        "fastapi_type_hint"
                    };

                    out.push(RouteSchema {
                        file: file.into(),
                        service: service.into(),
                        method: p.route.method,
                        path: p.route.path,
                        request_schema: request_schema.clone(),
                        response_schema,
                        source: source.into(),
                        confidence: 90,
                    });
                }
            }
        }
    }
    out.sort();
    out.dedup();
    out
}

fn scan_websocket_messages(
    file: &str,
    service: &str,
    text: &str,
    routes: &[HttpRoute],
) -> Vec<WebSocketMessage> {
    let route_path = routes
        .iter()
        .find(|r| r.method == "WEBSOCKET")
        .map(|r| r.path.clone())
        .unwrap_or_else(|| "unknown".to_string());
    if route_path == "unknown" && !text.to_lowercase().contains("websocket") {
        return Vec::new();
    }
    let mut out = BTreeSet::new();
    for line in text.lines() {
        let clean = strip_comments(line);
        let lower = clean.to_lowercase();
        if lower.contains("receive_json")
            || lower.contains("receive_text")
            || lower.contains("receive_bytes")
        {
            out.insert(WebSocketMessage {
                file: file.into(),
                service: service.into(),
                route_path: route_path.clone(),
                role: "receive".into(),
                message_type: "client_message".into(),
                source: "websocket_receive".into(),
                confidence: 70,
            });
        }
        if lower.contains("send_json")
            || lower.contains("send_text")
            || lower.contains("send_bytes")
        {
            let message_type =
                extract_json_type_literal(&clean).unwrap_or_else(|| "server_message".to_string());
            out.insert(WebSocketMessage {
                file: file.into(),
                service: service.into(),
                route_path: route_path.clone(),
                role: "send".into(),
                message_type,
                source: "websocket_send".into(),
                confidence: 80,
            });
        }
        if let Some(kind) = extract_type_comparison_literal(&clean) {
            out.insert(WebSocketMessage {
                file: file.into(),
                service: service.into(),
                route_path: route_path.clone(),
                role: "receive".into(),
                message_type: kind,
                source: "websocket_type_branch".into(),
                confidence: 86,
            });
        }
    }
    out.into_iter().collect()
}
fn extract_json_type_literal(line: &str) -> Option<String> {
    for marker in ["\"type\"", "'type'", "type"] {
        if let Some(idx) = line.find(marker) {
            let rest = &line[idx + marker.len()..];
            return first_quoted(rest);
        }
    }
    None
}
fn extract_type_comparison_literal(line: &str) -> Option<String> {
    for marker in [".get(\"type\")", ".get('type')", "[\"type\"]", "['type']"] {
        if let Some(idx) = line.find(marker) {
            let rest = &line[idx + marker.len()..];
            if rest.contains("==") || rest.contains("in") {
                return first_quoted(rest);
            }
        }
    }
    None
}
fn is_python_function_def(trimmed: &str) -> bool {
    trimmed.starts_with("def ") || trimmed.starts_with("async def ")
}
fn request_schema_from_signature(line: &str) -> Option<String> {
    let params = between(line, "(", ")")?;
    for param in params.split(',') {
        let p = param.trim();
        if p.is_empty()
            || p.starts_with("self")
            || p.starts_with("request")
            || p.starts_with("websocket")
            || p.starts_with("ws")
        {
            continue;
        }
        let (_, ty) = p.split_once(':')?;
        let type_name = ty.split('=').next().unwrap_or(ty).trim();
        if is_schema_type(type_name) {
            return Some(clean_type_name(type_name));
        }
    }
    None
}
fn response_schema_from_signature(line: &str) -> Option<String> {
    let after_arrow = line.split_once("->")?.1;
    let type_name = after_arrow.split(':').next().unwrap_or(after_arrow).trim();
    if is_schema_type(type_name) {
        Some(clean_type_name(type_name))
    } else {
        None
    }
}

fn response_model_from_decorator(line: &str) -> Option<String> {
    if let Some(pos) = line.find("response_model=") {
        let after = &line[pos + "response_model=".len()..];
        let type_name = after
            .split(|c: char| !c.is_alphanumeric() && c != '_' && c != '[' && c != ']')
            .next()
            .unwrap_or("")
            .trim();

        // Handle List[UserResponse] -> UserResponse
        if (type_name.starts_with("list[") || type_name.starts_with("List["))
            && type_name.ends_with(']')
        {
            let inner = &type_name[5..type_name.len() - 1];
            if is_schema_type(inner) {
                return Some(inner.to_string());
            }
        }

        if is_schema_type(type_name) {
            return Some(type_name.to_string());
        }
    }
    None
}
fn is_schema_type(type_name: &str) -> bool {
    let ty = clean_type_name(type_name);
    !ty.is_empty()
        && !is_builtin_type(&ty)
        && ty
            .chars()
            .next()
            .map(|c| c.is_ascii_uppercase())
            .unwrap_or(false)
}
fn clean_type_name(type_name: &str) -> String {
    type_name
        .trim()
        .trim_matches('"')
        .trim_matches('\'')
        .trim_start_matches("Optional[")
        .trim_start_matches("List[")
        .trim_start_matches("list[")
        .trim_start_matches("Sequence[")
        .trim_end_matches(']')
        .trim()
        .to_string()
}
fn is_builtin_type(type_name: &str) -> bool {
    matches!(
        type_name,
        "str"
            | "int"
            | "float"
            | "bool"
            | "dict"
            | "list"
            | "None"
            | "Any"
            | "Response"
            | "Request"
            | "WebSocket"
            | "Dict"
    )
}
fn collect_uri_variables(
    text: &str,
    constants: &BTreeMap<String, String>,
) -> BTreeMap<String, String> {
    let mut vars = BTreeMap::new();
    for clean in logical_client_call_segments(text) {
        if let Some((name, expr, _)) = constant_assignment(&clean) {
            if let Some(uri_arg) = uri_parse_arg(expr) {
                if let Some(path) =
                    resolve_client_expr(&uri_arg, constants).and_then(|p| api_path_from_literal(&p))
                {
                    vars.insert(name.to_string(), path);
                }
            }
        }
    }
    vars
}

fn scan_client_api_calls(
    file: &str,
    service: &str,
    ext: &str,
    text: &str,
    project_constants: &BTreeMap<String, String>,
) -> Vec<ClientApiCall> {
    if !CLIENT_EXTS.contains(&ext) {
        return Vec::new();
    }
    let constants = collect_client_constants_with_project(text, project_constants);
    let uri_vars = collect_uri_variables(text, &constants);
    let mut out = BTreeSet::new();
    let framework = match ext {
        "dart" => "Dart/Flutter",
        "tsx" | "jsx" => "React",
        "ts" => "TypeScript",
        "js" => "JavaScript",
        _ => "Client",
    };
    for clean in logical_client_call_segments(text) {
        let lower = clean.to_lowercase();
        if lower.contains("fetch(") {
            if let Some(path) = client_path_after_marker(&clean, "fetch(", &constants, &uri_vars) {
                let method = client_method_from_line(&lower).unwrap_or("GET");
                out.insert(ClientApiCall {
                    file: file.into(),
                    service: service.into(),
                    method: method.into(),
                    path,
                    framework: framework.into(),
                });
            }
        }
        for method in ["get", "post", "put", "patch", "delete", "head", "options"] {
            let marker = format!(".{method}(");
            if lower.contains(&marker) {
                if let Some(path) = client_path_after_marker(&clean, &marker, &constants, &uri_vars)
                {
                    out.insert(ClientApiCall {
                        file: file.into(),
                        service: service.into(),
                        method: method.to_uppercase(),
                        path,
                        framework: framework.into(),
                    });
                }
            }
        }
        if lower.contains("websocketchannel.connect(")
            || lower.contains("websocket.connect(")
            || lower.contains("new websocket(")
        {
            if let Some(path) = client_path_after_marker(&clean, "(", &constants, &uri_vars) {
                out.insert(ClientApiCall {
                    file: file.into(),
                    service: service.into(),
                    method: "WEBSOCKET".into(),
                    path,
                    framework: framework.into(),
                });
            }
        }
    }
    out.into_iter().collect()
}

fn logical_client_call_segments(text: &str) -> Vec<String> {
    let mut segments = Vec::new();
    let mut buffer = String::new();
    let mut depth = 0i32;
    let mut count = 0usize;
    for line in text.lines() {
        let clean = strip_comments(line);
        let trimmed = clean.trim();
        if trimmed.is_empty() {
            continue;
        }
        if buffer.is_empty() {
            if !starts_client_call_segment(trimmed) {
                continue;
            }
            buffer.push_str(trimmed);
            depth = paren_delta(trimmed);
            count = 1;
        } else {
            buffer.push(' ');
            buffer.push_str(trimmed);
            depth += paren_delta(trimmed);
            count += 1;
        }
        if depth <= 0 || count >= MAX_CLIENT_CALL_LINES {
            segments.push(buffer.clone());
            buffer.clear();
            depth = 0;
            count = 0;
        }
    }
    if !buffer.is_empty() {
        segments.push(buffer);
    }
    segments
}
fn starts_client_call_segment(line: &str) -> bool {
    let lower = line.to_lowercase();
    lower.contains("fetch(")
        || lower.contains("websocketchannel.connect(")
        || lower.contains("websocket.connect(")
        || lower.contains("new websocket(")
        || ["get", "post", "put", "patch", "delete", "head", "options"]
            .iter()
            .any(|m| lower.contains(&format!(".{m}(")))
}
fn paren_delta(text: &str) -> i32 {
    let mut delta = 0i32;
    let mut in_quote: Option<char> = None;
    let mut escaped = false;
    for c in text.chars() {
        if let Some(q) = in_quote {
            if escaped {
                escaped = false;
                continue;
            }
            if c == '\\' {
                escaped = true;
                continue;
            }
            if c == q {
                in_quote = None;
            }
            continue;
        }
        if c == '\'' || c == '"' || c == '`' {
            in_quote = Some(c);
        } else if c == '(' {
            delta += 1;
        } else if c == ')' {
            delta -= 1;
        }
    }
    delta
}

fn collect_project_constants(paths: &[PathBuf]) -> BTreeMap<String, String> {
    let mut constants = BTreeMap::new();
    for _ in 0..1 {
        let mut changed = false;
        for path in paths {
            let ext = path
                .extension()
                .and_then(|e| e.to_str())
                .unwrap_or("")
                .to_lowercase();
            if !CLIENT_EXTS.contains(&ext.as_str()) {
                continue;
            }
            let text = read_text(path);
            if text.is_empty() {
                continue;
            }
            let found = collect_client_constants_with_project(&text, &constants);
            for (name, value) in found {
                if constants.get(&name) != Some(&value) {
                    constants.insert(name, value);
                    changed = true;
                }
            }
        }
        if !changed {
            break;
        }
    }
    constants
}
fn collect_client_constants(text: &str) -> BTreeMap<String, String> {
    collect_client_constants_with_project(text, &BTreeMap::new())
}
fn collect_client_constants_with_project(
    text: &str,
    project_constants: &BTreeMap<String, String>,
) -> BTreeMap<String, String> {
    let mut constants = project_constants.clone();
    for _ in 0..1 {
        let mut changed = false;
        let mut current_class: Option<String> = None;
        for line in text.lines() {
            let clean = strip_comments(line);
            let trimmed = clean.trim();
            if let Some(class_name) = class_name_from_line(trimmed) {
                current_class = Some(class_name);
            }
            if let Some((name, expr, lhs)) = constant_assignment(&clean) {
                if let Some(value) = resolve_client_expr(expr, &constants) {
                    if constants.get(name) != Some(&value) {
                        constants.insert(name.to_string(), value.clone());
                        changed = true;
                    }
                    if lhs.contains("static") {
                        if let Some(class_name) = current_class.as_deref() {
                            let qualified = format!("{class_name}.{name}");
                            if constants.get(&qualified) != Some(&value) {
                                constants.insert(qualified, value);
                                changed = true;
                            }
                        }
                    }
                }
            }
        }
        if !changed {
            break;
        }
    }
    constants
}
fn class_name_from_line(trimmed: &str) -> Option<String> {
    let rest = trimmed.strip_prefix("class ")?;
    let name = rest.split([' ', '{', '(', '<']).next().unwrap_or("").trim();
    if is_identifier(name) {
        Some(name.to_string())
    } else {
        None
    }
}
fn constant_assignment(line: &str) -> Option<(&str, &str, &str)> {
    let trimmed = line.trim();
    let (lhs, rhs) = trimmed.split_once('=')?;
    let lhs = lhs.trim();
    let rhs = rhs
        .trim()
        .trim_end_matches(';')
        .trim_end_matches(',')
        .trim();
    let name = lhs.split_whitespace().last()?;
    if !is_identifier(name) {
        return None;
    }
    let allowed = lhs.contains("const")
        || lhs.contains("final")
        || lhs.contains("static")
        || lhs.contains("var")
        || lhs.contains("String")
        || lhs.contains("let");
    if allowed {
        Some((name, rhs, lhs))
    } else {
        None
    }
}
fn resolve_client_expr(expr: &str, constants: &BTreeMap<String, String>) -> Option<String> {
    let expr = expr.trim();
    if expr.contains('+') {
        let mut out = String::new();
        for part in expr.split('+') {
            let value = resolve_client_expr(part.trim(), constants)?;
            out.push_str(&value);
        }
        return Some(out);
    }
    if let Some(lit) = first_quoted_any(expr) {
        return Some(resolve_template_vars(&lit, constants));
    }
    let id = expr.trim_matches(|c: char| c == ';' || c == ',' || c.is_whitespace());
    if is_constant_ref(id) {
        return constants.get(id).cloned();
    }
    None
}
fn resolve_template_vars(value: &str, constants: &BTreeMap<String, String>) -> String {
    let mut out = value.to_string();
    for (name, val) in constants.iter().rev() {
        out = out.replace(&format!("${{{name}}}"), val);
        out = out.replace(&format!("${name}"), val);
    }
    out
}
fn client_path_after_marker(
    line: &str,
    marker: &str,
    constants: &BTreeMap<String, String>,
    uri_vars: &BTreeMap<String, String>,
) -> Option<String> {
    let lower_line = line.to_lowercase();
    let lower_marker = marker.to_lowercase();
    let idx = lower_line.find(&lower_marker)?;
    let tail = &line[idx..];

    if let Some(uri_arg) = uri_parse_arg(tail) {
        if let Some(path) =
            resolve_client_expr(&uri_arg, constants).and_then(|p| api_path_from_literal(&p))
        {
            return Some(path);
        }
    }
    if let Some(lit) = first_quoted_any(tail) {
        let resolved = resolve_template_vars(&lit, constants);
        if let Some(path) = api_path_from_literal(&resolved) {
            return Some(path);
        }
    }
    if let Some(arg) = first_call_arg(tail) {
        if let Some(path) = uri_vars.get(arg) {
            return Some(path.clone());
        }
        if let Some(path) =
            resolve_client_expr(arg, constants).and_then(|p| api_path_from_literal(&p))
        {
            return Some(path);
        }
    }
    None
}
fn uri_parse_arg(text: &str) -> Option<String> {
    let marker = "Uri.parse(";
    let idx = text.find(marker)? + marker.len();
    let rest = &text[idx..];
    let end = rest.find(')')?;
    Some(rest[..end].trim().to_string())
}
fn first_call_arg(text: &str) -> Option<&str> {
    let start = text.find('(')? + 1;
    let rest = &text[start..];
    let mut depth = 0i32;
    let mut in_quote: Option<char> = None;
    let mut escaped = false;
    for (idx, ch) in rest.char_indices() {
        if let Some(q) = in_quote {
            if escaped {
                escaped = false;
                continue;
            }
            if ch == '\\' {
                escaped = true;
                continue;
            }
            if ch == q {
                in_quote = None;
            }
            continue;
        }
        match ch {
            '\'' | '"' | '`' => in_quote = Some(ch),
            '(' => depth += 1,
            ')' if depth == 0 => return Some(rest[..idx].trim()),
            ')' => depth -= 1,
            ',' if depth == 0 => return Some(rest[..idx].trim()),
            _ => {}
        }
    }
    None
}
fn is_identifier(value: &str) -> bool {
    let mut chars = value.chars();
    match chars.next() {
        Some(c) if c.is_ascii_alphabetic() || c == '_' => {
            chars.all(|c| c.is_ascii_alphanumeric() || c == '_')
        }
        _ => false,
    }
}
fn is_constant_ref(value: &str) -> bool {
    !value.is_empty() && value.split('.').all(is_identifier)
}

fn link_client_calls(
    client_calls: &BTreeSet<ClientApiCall>,
    routes: &BTreeSet<HttpRoute>,
) -> BTreeSet<RouteLink> {
    let mut links = BTreeSet::new();
    for client in client_calls {
        for route in routes {
            if !methods_compatible(&client.method, &route.method) {
                continue;
            }
            if let Some(confidence) = route_match_confidence(&client.path, &route.path) {
                links.insert(RouteLink {
                    client_file: client.file.clone(),
                    client_service: client.service.clone(),
                    client_method: client.method.clone(),
                    client_path: client.path.clone(),
                    server_file: route.file.clone(),
                    server_service: route.service.clone(),
                    server_method: route.method.clone(),
                    server_path: route.path.clone(),
                    confidence,
                });
            }
        }
    }
    links
}
fn methods_compatible(client: &str, server: &str) -> bool {
    client.eq_ignore_ascii_case(server) || server == "ANY" || client == "ANY"
}
fn route_match_confidence(client_path: &str, server_path: &str) -> Option<u8> {
    let client = strip_query(client_path).trim_end_matches('/');
    let server = strip_query(server_path).trim_end_matches('/');
    if client == server {
        return Some(100);
    }
    let client_parts = client.trim_matches('/').split('/').collect::<Vec<_>>();
    let server_parts = server.trim_matches('/').split('/').collect::<Vec<_>>();
    if client_parts.len() != server_parts.len() {
        return None;
    }
    let mut dynamic_segments = 0u8;
    for (c, s) in client_parts.iter().zip(server_parts.iter()) {
        let server_dynamic = (s.starts_with('{') && s.ends_with('}')) || s.starts_with(':');
        if c == s {
            continue;
        }
        if server_dynamic {
            dynamic_segments += 1;
            continue;
        }
        return None;
    }
    Some(92u8.saturating_sub(dynamic_segments.saturating_mul(5)))
}
fn strip_query(path: &str) -> &str {
    path.split(['?', '#']).next().unwrap_or(path)
}
fn client_method_from_line(lower: &str) -> Option<&'static str> {
    if lower.contains("method") {
        for method in ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] {
            if lower.contains(&method.to_lowercase()) {
                return Some(method);
            }
        }
    }
    None
}
fn api_path_from_literal(value: &str) -> Option<String> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        return None;
    }
    let raw_path = if trimmed.starts_with("http://")
        || trimmed.starts_with("https://")
        || trimmed.starts_with("ws://")
        || trimmed.starts_with("wss://")
    {
        let after_scheme = trimmed.split_once("://")?.1;
        let slash = after_scheme.find('/')?;
        &after_scheme[slash..]
    } else if trimmed.starts_with('/') {
        trimmed
    } else if let Some(idx) = trimmed.find("/api/") {
        &trimmed[idx..]
    } else if let Some(idx) = trimmed.find("/ws/") {
        &trimmed[idx..]
    } else {
        return None;
    };
    let path = normalize_path(strip_query(raw_path));
    if path.is_empty() {
        None
    } else {
        Some(path)
    }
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
            if !name.is_empty() {
                prefixes.insert(
                    name.to_string(),
                    normalize_path(&keyword_string_arg(rhs, "prefix").unwrap_or_default()),
                );
            }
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
    if receiver.is_empty() {
        None
    } else {
        Some(receiver)
    }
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
    format!(
        "{}/{}",
        prefix.trim_end_matches('/'),
        path.trim_start_matches('/')
    )
}
fn normalize_path(path: &str) -> String {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    let normalized = format!("/{}", trimmed.trim_matches('/'));
    if normalized == "/" {
        "/".to_string()
    } else {
        normalized
    }
}
fn scan_proto(file: &str, text: &str) -> Vec<ProtoRpc> {
    let mut out = Vec::new();
    let mut current_service: Option<String> = None;
    for line in text.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed.strip_prefix("service ") {
            current_service = rest
                .split_whitespace()
                .next()
                .map(|s| s.trim_matches('{').to_string());
        }
        if let Some(rest) = trimmed.strip_prefix("rpc ") {
            if let Some(service) = current_service.clone() {
                let rpc = rest.split_whitespace().next().unwrap_or("").to_string();
                let request = between(rest, "(", ")")
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(str::to_string);
                let response = rest
                    .split("returns")
                    .nth(1)
                    .and_then(|s| between(s, "(", ")"))
                    .map(str::trim)
                    .filter(|s| !s.is_empty())
                    .map(str::to_string);
                if !rpc.is_empty() {
                    out.push(ProtoRpc {
                        file: file.into(),
                        service,
                        rpc,
                        request,
                        response,
                    });
                }
            }
        }
    }
    out
}
fn scan_topics(file: &str, service: &str, text: &str) -> Vec<MessageTopic> {
    let mut out = Vec::new();
    for line in text.lines() {
        let lower = line.to_lowercase();
        let patterns = [
            ("publish(", "publish"),
            ("send(", "publish"),
            ("emit(", "publish"),
            ("subscribe(", "consume"),
            ("consumer(", "consume"),
            ("listen(", "consume"),
            ("receive(", "consume"),
            ("topic", "unknown"),
            ("queue", "unknown"),
            ("channel", "unknown"),
        ];
        for (needle, role) in patterns {
            if lower.contains(needle) {
                if let Some(topic) = first_quoted(line) {
                    out.push(MessageTopic {
                        file: file.into(),
                        service: service.into(),
                        topic,
                        role: role.into(),
                        protocol: "message".into(),
                    });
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
            if line.trim() == "services:" {
                in_services = true;
                continue;
            }
            if in_services
                && line.starts_with("  ")
                && !line.starts_with("    ")
                && line.trim_end().ends_with(':')
            {
                let svc = line.trim().trim_end_matches(':').to_string();
                out.push(DeploymentUnit {
                    file: file.into(),
                    service: svc.clone(),
                    kind: "compose_service".into(),
                    name: svc,
                    image: None,
                });
            }
        }
    }
    if file.ends_with(".yaml") || file.ends_with(".yml") {
        let kind = yaml_value(text, "kind");
        let meta_name = yaml_value(text, "name");
        let image = yaml_value(text, "image");
        if let (Some(kind), Some(unit_name)) = (kind, meta_name) {
            out.push(DeploymentUnit {
                file: file.into(),
                service: unit_name.clone(),
                kind,
                name: unit_name,
                image,
            });
        }
    }
    if name.starts_with("dockerfile") {
        out.push(DeploymentUnit {
            file: file.into(),
            service: service.into(),
            kind: "dockerfile".into(),
            name: service.into(),
            image: None,
        });
    }
    out
}
fn related(selected: &Option<String>, fields: &[&str]) -> bool {
    match selected {
        None => true,
        Some(value) => fields.iter().any(|f| f.to_lowercase().contains(value)),
    }
}
fn first_quoted_after(line: &str, marker: &str) -> Option<String> {
    let idx = line.to_lowercase().find(&marker.to_lowercase())?;
    first_quoted(&line[idx..])
}
fn first_quoted(line: &str) -> Option<String> {
    first_quoted_with_quotes(line, &[b'\'', b'\"'])
}
fn first_quoted_any(line: &str) -> Option<String> {
    first_quoted_with_quotes(line, &[b'\'', b'\"', b'`'])
}
fn first_quoted_with_quotes(line: &str, quotes: &[u8]) -> Option<String> {
    let bytes = line.as_bytes();
    for (idx, b) in bytes.iter().enumerate() {
        if quotes.contains(b) {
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
            if !value.is_empty() {
                return Some(value.to_string());
            }
        }
    }
    None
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
        write(
            &dir.path().join("services/a/app.py"),
            "@router.get(\"/a\", handler)\n",
        );
        let _ = scan_service_topology_cached(dir.path());
        let topo = scan_service_topology_cached(dir.path());
        assert!(topo.cached);
        let stats = get_topology_cache_stats();
        assert!(stats.roots >= 1);
        assert!(stats.hits >= 1);
    }
    #[test]
    fn cached_scan_invalidates_after_file_change() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("services/a/app.py");
        write(&path, "@router.get(\"/a\", handler)\n");
        let _ = scan_service_topology_cached(dir.path());
        write(&path, "@router.get(\"/b\", handler)\n");
        let changed = scan_service_topology_cached(dir.path());
        assert!(!changed.cached);
        assert!(changed.http_routes.iter().any(|r| r.path == "/b"));
    }
    #[test]
    fn incremental_cache_removes_deleted_file_facts() {
        let dir = tempdir().unwrap();
        let a = dir.path().join("services/a/app.py");
        let b = dir.path().join("services/b/app.py");
        write(&a, "@router.get(\"/a\", handler)\n");
        write(&b, "@router.get(\"/b\", handler)\n");
        let first = scan_service_topology_cached(dir.path());
        assert_eq!(first.file_facts.len(), 2);
        fs::remove_file(&b).unwrap();
        let second = scan_service_topology_cached(dir.path());
        assert_eq!(second.file_facts.len(), 1);
        assert!(second.http_routes.iter().any(|r| r.path == "/a"));
        assert!(!second.http_routes.iter().any(|r| r.path == "/b"));
    }
    #[test]
    fn incremental_cache_updates_only_changed_file_facts_semantically() {
        let dir = tempdir().unwrap();
        let a = dir.path().join("services/a/app.py");
        let b = dir.path().join("services/b/app.py");
        write(&a, "@router.get(\"/a\", handler)\n");
        write(&b, "@router.get(\"/b\", handler)\n");
        let _ = scan_service_topology_cached(dir.path());
        write(&b, "@router.get(\"/b2\", handler)\n");
        let changed = scan_service_topology_cached(dir.path());
        assert!(changed.http_routes.iter().any(|r| r.path == "/a"));
        assert!(changed.http_routes.iter().any(|r| r.path == "/b2"));
        assert!(!changed.http_routes.iter().any(|r| r.path == "/b"));
    }
    #[test]
    fn cross_file_dart_config_constants_link_to_backend_routes() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/admin.py"), "from fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/admin\")\n@router.get(\"/activity\")\ndef activity(): pass\n");
        write(
            &dir.path().join("frontend/lib/config/api_config.dart"),
            "class ApiConfig {\n  static const adminBase = \"/api/admin\";\n}\n",
        );
        write(&dir.path().join("frontend/lib/services/admin_service.dart"), "Future<void> load() async {\n  await http.get(Uri.parse('${ApiConfig.adminBase}/activity'));\n}\n");
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.path == "/api/admin/activity"));
        assert!(topo
            .route_links
            .iter()
            .any(|l| l.client_path == "/api/admin/activity"
                && l.server_path == "/api/admin/activity"));
    }
    #[test]
    fn cross_file_constant_change_invalidates_dependent_client_facts() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/admin.py"), "from fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/admin\")\n@router.get(\"/activity\")\ndef activity(): pass\n");
        let config = dir.path().join("frontend/lib/config/api_config.dart");
        write(
            &config,
            "class ApiConfig {\n  static const adminBase = \"/api/admin\";\n}\n",
        );
        write(&dir.path().join("frontend/lib/services/admin_service.dart"), "Future<void> load() async {\n  await http.get(Uri.parse('${ApiConfig.adminBase}/activity'));\n}\n");
        let first = scan_service_topology_cached(dir.path());
        assert!(first
            .route_links
            .iter()
            .any(|l| l.client_path == "/api/admin/activity"));
        write(
            &config,
            "class ApiConfig {\n  static const adminBase = \"/api/other\";\n}\n",
        );
        let second = scan_service_topology_cached(dir.path());
        assert!(second
            .client_calls
            .iter()
            .any(|c| c.path == "/api/other/activity"));
        assert!(!second
            .route_links
            .iter()
            .any(|l| l.client_path == "/api/admin/activity"));
    }
    #[test]
    fn multiline_dart_client_calls_are_extracted() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/lot.py"), "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get(\"/api/lot-sizes\")\ndef lots(): pass\n");
        write(
            &dir.path().join("frontend/lib/core/constants_web.dart"),
            "class ApiConfig {\n  static const lotSizesEndpoint = \"/api/lot-sizes\";\n}\n",
        );
        write(&dir.path().join("frontend/lib/services/settings_service.dart"), "Future<void> load() async {\n  await dio.get(\n    ApiConfig.lotSizesEndpoint,\n    queryParameters: {'symbol': symbol},\n  );\n}\n");
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.method == "GET" && c.path == "/api/lot-sizes"));
        assert!(topo
            .route_links
            .iter()
            .any(|l| l.client_path == "/api/lot-sizes" && l.server_path == "/api/lot-sizes"));
    }
    #[test]
    fn multiline_fetch_template_calls_are_extracted() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/admin.py"), "from fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/admin\")\n@router.post(\"/logs\")\ndef logs(): pass\n");
        write(
            &dir.path().join("web/src/admin.ts"),
            "const ADMIN = '/api/admin';\nfetch(\n  `${ADMIN}/logs`,\n  { method: 'POST' }\n);\n",
        );
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.method == "POST" && c.path == "/api/admin/logs"));
        assert!(topo
            .route_links
            .iter()
            .any(|l| l.client_path == "/api/admin/logs" && l.server_path == "/api/admin/logs"));
    }
    #[test]
    fn service_flow_filters_by_service() {
        let dir = tempdir().unwrap();
        write(
            &dir.path().join("services/orders/app.py"),
            "@router.get(\"/orders\", handler)\npublish(\"orders.created\")\n",
        );
        write(
            &dir.path().join("services/billing/app.py"),
            "@router.get(\"/billing\", handler)\npublish(\"billing.created\")\n",
        );
        let flow = trace_service_flow(dir.path(), Some("orders"));
        assert!(!flow.cached);
        assert_eq!(
            flow.http_routes
                .iter()
                .map(|r| r.path.clone())
                .collect::<Vec<_>>(),
            vec!["/orders".to_string()]
        );
        assert_eq!(
            flow.topics
                .iter()
                .map(|t| t.topic.clone())
                .collect::<Vec<_>>(),
            vec!["orders.created".to_string()]
        );
    }
    #[test]
    fn file_facts_group_per_file_outputs() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/orders.py"), "from fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/orders\")\n@router.get(\"/\")\ndef list_orders(): pass\npublish(\"orders.updated\")\n");
        let topo = scan_service_topology(dir.path());
        let fact = topo
            .file_facts
            .iter()
            .find(|f| f.file == "backend/api/orders.py")
            .unwrap();
        assert_eq!(fact.http_routes.len(), 1);
        assert_eq!(fact.topics.len(), 1);
        assert!(fact.size_bytes > 0);
        assert!(topo.http_routes.iter().any(|r| r.path == "/api/orders"));
    }
    #[test]
    fn client_files_do_not_emit_server_routes() {
        let dir = tempdir().unwrap();
        write(
            &dir.path().join("frontend/lib/services/admin_service.dart"),
            "Future<void> load() async { await dio.get('/api/admin/activity'); }\n",
        );
        write(
            &dir.path().join("web/src/admin.ts"),
            "fetch('/api/admin/activity');\napi.get('/api/admin/activity');\n",
        );
        let topo = scan_service_topology(dir.path());
        assert!(topo.http_routes.is_empty());
        assert!(topo
            .file_facts
            .iter()
            .filter(|f| f.file.ends_with("admin_service.dart") || f.file.ends_with("admin.ts"))
            .all(|f| f.http_routes.is_empty()));
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.path == "/api/admin/activity"));
    }
    #[test]
    fn fastapi_prefix_and_websocket_routes_are_resolved() {
        let routes = scan_http_routes("backend/api/live/ws.py", "backend", "from fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/live\")\n@router.get(\"/settings\")\ndef settings(): pass\n@router.websocket(\"/stream\")\nasync def stream(ws): pass\n");
        assert!(routes
            .iter()
            .any(|r| r.method == "GET" && r.path == "/api/live/settings"));
        assert!(routes
            .iter()
            .any(|r| r.method == "WEBSOCKET" && r.path == "/api/live/stream"));
    }
    #[test]
    fn extracts_pydantic_models_and_route_schemas() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/orders.py"), "from pydantic import BaseModel\nfrom fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/orders\")\nclass CreateOrderRequest(BaseModel):\n    symbol: str\n    quantity: int = 1\nclass OrderResponse(BaseModel):\n    id: str\n@router.post(\"/\")\ndef create_order(payload: CreateOrderRequest) -> OrderResponse:\n    pass\n");
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .api_schemas
            .iter()
            .any(|s| s.name == "CreateOrderRequest"));
        assert!(topo
            .route_schemas
            .iter()
            .any(
                |r| r.request_schema.as_deref() == Some("CreateOrderRequest")
                    && r.response_schema.as_deref() == Some("OrderResponse")
            ));
    }
    #[test]
    fn extracts_websocket_message_protocol() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/ws_routes.py"), "from fastapi import APIRouter\nrouter = APIRouter()\n@router.websocket(\"/ws/chain\")\nasync def chain(ws):\n    message = await ws.receive_json()\n    if message.get(\"type\") == \"subscribe\":\n        await ws.send_json({\"type\": \"chain_update\"})\n");
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .websocket_messages
            .iter()
            .any(|m| m.message_type == "subscribe"));
        assert!(topo
            .websocket_messages
            .iter()
            .any(|m| m.message_type == "chain_update"));
    }
    #[test]
    fn links_client_constants_to_backend_routes() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/admin.py"), "from fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/admin\")\n@router.get(\"/activity\")\ndef activity(): pass\n@router.delete(\"/users/{user_id}\")\ndef delete_user(user_id: str): pass\n");
        write(&dir.path().join("flutter_app/lib/services/admin_service.dart"), "const adminBase = \"/api/admin\";\nfinal activityPath = \"$adminBase/activity\";\nfinal userPath = adminBase + \"/users/123\";\nFuture<void> load() async {\n  await http.get(Uri.parse(activityPath));\n  await http.delete(Uri.parse(userPath));\n}\n");
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.method == "GET" && c.path == "/api/admin/activity"));
        assert!(topo
            .route_links
            .iter()
            .any(|l| l.client_path == "/api/admin/users/123"
                && l.server_path == "/api/admin/users/{user_id}"));
    }
    #[test]
    fn links_typescript_template_constants_to_backend_routes() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/api/admin.py"), "from fastapi import APIRouter\nrouter = APIRouter(prefix=\"/api/admin\")\n@router.get(\"/activity\")\ndef activity(): pass\n");
        write(&dir.path().join("web/src/admin.ts"), "const API_BASE = \"/api/admin\";\nconst activityPath = `${API_BASE}/activity`;\nfetch(activityPath);\n");
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.method == "GET" && c.path == "/api/admin/activity"));
        assert!(topo
            .route_links
            .iter()
            .any(|l| l.client_path == "/api/admin/activity"
                && l.server_path == "/api/admin/activity"));
    }
    #[test]
    fn links_websocket_client_call_to_backend_route() {
        let dir = tempdir().unwrap();
        write(&dir.path().join("backend/ws_routes.py"), "from fastapi import APIRouter\nrouter = APIRouter()\n@router.websocket(\"/ws/chain\")\nasync def chain(ws): pass\n");
        write(&dir.path().join("flutter_app/lib/services/ws_client.dart"), "void connect() { WebSocketChannel.connect(Uri.parse('ws://localhost:8000/ws/chain')); }\n");
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.method == "WEBSOCKET" && c.path == "/ws/chain"));
        assert!(topo
            .route_links
            .iter()
            .any(|l| l.client_method == "WEBSOCKET"
                && l.server_method == "WEBSOCKET"
                && l.client_path == "/ws/chain"));
    }
    #[test]
    fn websocket_channel_variable_uri_calls_are_extracted() {
        let dir = tempdir().unwrap();
        write(
            &dir.path().join("backend/ws_routes.py"),
            r#"
from fastapi import APIRouter
router = APIRouter()
@router.websocket("/ws/chain")
async def chain(ws): pass
"#,
        );
        write(
            &dir.path().join("frontend/lib/core/constants_web.dart"),
            r#"
class ApiConfig {
  static const wsBaseUrl = "ws://localhost:8001";
  static const wsChainEndpoint = "/ws/chain";
}
"#,
        );
        write(
            &dir.path()
                .join("frontend/lib/services/websocket_service.dart"),
            r#"
void connect() {
  final uri = Uri.parse('${ApiConfig.wsBaseUrl}${ApiConfig.wsChainEndpoint}?symbol=NIFTY');
  _channel = WebSocketChannel.connect(uri);
}
"#,
        );

        let topo = scan_service_topology(dir.path());
        assert!(topo
            .client_calls
            .iter()
            .any(|c| c.method == "WEBSOCKET" && c.path == "/ws/chain"));

        assert!(topo
            .route_links
            .iter()
            .any(|l| l.client_method == "WEBSOCKET"
                && l.server_method == "WEBSOCKET"
                && l.client_path == "/ws/chain"));
    }
    #[test]
    fn output_is_deterministic() {
        let dir = tempdir().unwrap();
        write(
            &dir.path().join("services/b/app.py"),
            "@router.get(\"/b\", handler)\n",
        );
        write(
            &dir.path().join("services/a/app.py"),
            "@router.get(\"/a\", handler)\n",
        );
        let first = scan_service_topology(dir.path());
        let second = scan_service_topology(dir.path());
        assert_eq!(first, second);
        assert_eq!(
            first
                .http_routes
                .iter()
                .map(|r| r.service.clone())
                .collect::<Vec<_>>(),
            vec!["a".to_string(), "b".to_string()]
        );
    }
    #[test]
    fn extracts_fastapi_response_model_route_schemas() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("backend/api/settings.py");
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(
            &path,
            r#"
from fastapi import APIRouter, Body
from pydantic import BaseModel

router = APIRouter(prefix="/api")

class Settings(BaseModel):
    version: str

class SettingsUpdateRequest(BaseModel):
    app: dict | None = None

class StatusMessage(BaseModel):
    status: str
    message: str

@router.get("/settings", response_model=Settings)
async def get_settings():
    pass

@router.post("/settings", response_model=StatusMessage)
async def update_settings(data: SettingsUpdateRequest = Body(...)):
    pass
"#,
        )
        .unwrap();

        let topo = scan_service_topology(dir.path());
        assert!(topo.route_schemas.iter().any(|r| r.method == "GET"
            && r.path == "/api/settings"
            && r.response_schema.as_deref() == Some("Settings")));

        assert!(topo.route_schemas.iter().any(|r| r.method == "POST"
            && r.path == "/api/settings"
            && r.request_schema.as_deref() == Some("SettingsUpdateRequest")
            && r.response_schema.as_deref() == Some("StatusMessage")));
    }

    #[test]
    fn python_settings_file_does_not_emit_routes_from_url_strings_or_dict_gets() {
        let dir = tempdir().unwrap();
        write(
            &dir.path().join("backend/planes/state/settings.py"),
            r#"
from pydantic import BaseModel

class UpstoxSettings(BaseModel):
    redirect_uri: str = "http://localhost:8001/api/upstox/callback"

class Settings(BaseModel):
    allowed_origins = [
        "http://localhost:8000",
        "https://easyoptionchain-v1.onrender.com",
    ]

async def load_from_db(db_data):
    api_method = db_data.get("api_method")
    token = db_data.get("upstox_access_token")
    return api_method, token
"#,
        );
        let topo = scan_service_topology(dir.path());
        assert!(topo.http_routes.is_empty());
    }

    #[test]
    fn python_fastapi_decorators_still_emit_routes() {
        let dir = tempdir().unwrap();
        write(
            &dir.path().join("backend/api/example.py"),
            r#"
from fastapi import APIRouter
router = APIRouter(prefix="/api")
@router.get("/health")
async def health(): pass
@router.websocket("/ws")
async def ws(websocket): pass
"#,
        );
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .http_routes
            .iter()
            .any(|r| r.method == "GET" && r.path == "/api/health"));
        assert!(topo
            .http_routes
            .iter()
            .any(|r| r.method == "WEBSOCKET" && r.path == "/api/ws"));
    }

    #[test]
    fn python_docstrings_do_not_emit_routes() {
        let dir = tempfile::tempdir().unwrap();
        write(
            &dir.path().join("backend/rbac.py"),
            r#"
"""
Module docstring
@router.get("/fake-module")
"""

@router.get("/real-1")
async def real1():
    """
    Function docstring
    @router.post("/fake-function")
    """
    pass
"#,
        );
        let topo = scan_service_topology(dir.path());
        assert!(topo
            .http_routes
            .iter()
            .any(|r| r.path == "/real-1"));
        assert!(!topo
            .http_routes
            .iter()
            .any(|r| r.path == "/fake-module"));
        assert!(!topo
            .http_routes
            .iter()
            .any(|r| r.path == "/fake-function"));
    }
}
