import os

def root_dir() -> str:
    return os.environ.get("PI_LITE_ROOT", os.getcwd())

def target_root(workspace: str | None = None) -> str:
    if workspace:
        return os.path.normpath(workspace)
    return os.path.normpath(root_dir())

def is_file_path(target: str) -> bool:
    return "/" in target or "\\" in target or target.lower().endswith(
        (".rs", ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".dart", ".md", ".txt", ".yaml", ".yml", ".json", ".sh")
    )

def is_docs_path(t: str) -> bool:
    t_norm = t.replace("\\", "/").lower()
    return "docs/" in t_norm or t_norm.endswith((".md", ".txt"))

CATEGORIES_DB = {
    "frontend_v2": {
        "recommended_profiles": ["option_chain_frontend"],
        "automated_checks": [
            {
                "command_or_profile": 'run_verification(profile="option_chain_frontend")',
                "reason": "V2 frontend widget change requires web build, frontend tests, contracts, and hygiene."
            }
        ],
        "manual_checks": [
            {
                "check": "/dashboard still works",
                "reason": "V1 must remain protected."
            },
            {
                "check": "/dashboard-v2 loads",
                "reason": "Target file belongs to V2 dashboard."
            },
            {
                "check": "Verify horizontal and vertical scrolling on V2 Option Chain grid",
                "reason": "Ensure grid scrolling does not break with new changes."
            },
            {
                "check": "Verify console and Flutter layout overflow checks",
                "reason": "Ensure layout is clean and responsive across viewports."
            },
            {
                "check": "Confirm route loaded successfully in browser",
                "reason": "Ensure target page/modal is active."
            },
            {
                "check": "Confirm Provider, WebSocket, and data readiness before semantic queries",
                "reason": "Avoid querying elements before asynchronous data loading completes."
            },
            {
                "check": "If automated browser queries cannot find Flutter elements, check fltSemanticsCount. If 0, click FLT-SEMANTICS-PLACEHOLDER once to activate Flutter Web semantics before querying.",
                "reason": "Flutter Web builds may keep the accessibility/semantics tree dormant until explicitly triggered."
            },
            {
                "check": "Confirm browser console has no errors",
                "reason": "Check console logs for exceptions or network failures."
            },
            {
                "check": "Confirm no Flutter visual overflow layout errors",
                "reason": "Ensure layout is clean and does not trigger yellow-and-black warning bars."
            },
            {
                "check": "Confirm semantic tree activation only happens when needed",
                "reason": "Avoid redundant semantic queries if standard HTML selectors suffice."
            }
        ],
        "regression_checks": [
            "V1 equivalent interaction still works",
            "V2 existing S&R modal still works",
            "V2 existing OI trend modal still works"
        ]
    },
    "frontend": {
        "recommended_profiles": ["option_chain_frontend"],
        "automated_checks": [
            {
                "command_or_profile": 'run_verification(profile="option_chain_frontend")',
                "reason": "Frontend widget change requires web build, frontend tests, contracts, and hygiene."
            }
        ],
        "manual_checks": [
            {
                "check": "Verify V1 option table and cell rendering alignment",
                "reason": "Ensure option chain grid remains perfectly aligned."
            },
            {
                "check": "Verify V2 regression if related interaction was ported",
                "reason": "Ensure consistency across dashboard versions."
            },
            {
                "check": "Confirm route loaded successfully in browser",
                "reason": "Ensure target page/modal is active."
            },
            {
                "check": "Confirm Provider, WebSocket, and data readiness before semantic queries",
                "reason": "Avoid querying elements before asynchronous data loading completes."
            },
            {
                "check": "If automated browser queries cannot find Flutter elements, check fltSemanticsCount. If 0, click FLT-SEMANTICS-PLACEHOLDER once to activate Flutter Web semantics before querying.",
                "reason": "Flutter Web builds may keep the accessibility/semantics tree dormant until explicitly triggered."
            },
            {
                "check": "Confirm browser console has no errors",
                "reason": "Check console logs for exceptions or network failures."
            },
            {
                "check": "Confirm no Flutter visual overflow layout errors",
                "reason": "Ensure layout is clean and does not trigger yellow-and-black warning bars."
            },
            {
                "check": "Confirm semantic tree activation only happens when needed",
                "reason": "Avoid redundant semantic queries if standard HTML selectors suffice."
            }
        ],
        "regression_checks": [
            "Table rendering and cell formatting are correct",
            "UI state transitions do not cause rendering jank"
        ]
    },
    "chart": {
        "recommended_profiles": ["option_chain_frontend"],
        "automated_checks": [
            {
                "command_or_profile": 'run_verification(profile="option_chain_frontend")',
                "reason": "Chart changes require frontend web build and contract checks."
            }
        ],
        "manual_checks": [
            {
                "check": "Verify TradingView lightweight chart initializes and renders correctly",
                "reason": "Chart canvas must load without errors."
            },
            {
                "check": "Verify WebSocket decode check for real-time ticks",
                "reason": "Ensure chart updates in real-time with arriving ticks."
            },
            {
                "check": "Check browser developer console for JS interop errors",
                "reason": "TradingView interop uses JavaScript channels which can drop silently."
            },
            {
                "check": "Confirm route loaded successfully in browser",
                "reason": "Ensure target page/modal is active."
            },
            {
                "check": "Confirm Provider, WebSocket, and data readiness before semantic queries",
                "reason": "Avoid querying elements before asynchronous data loading completes."
            },
            {
                "check": "If automated browser queries cannot find Flutter elements, check fltSemanticsCount. If 0, click FLT-SEMANTICS-PLACEHOLDER once to activate Flutter Web semantics before querying.",
                "reason": "Flutter Web builds may keep the accessibility/semantics tree dormant until explicitly triggered."
            },
            {
                "check": "Confirm browser console has no errors",
                "reason": "Check console logs for exceptions or network failures."
            },
            {
                "check": "Confirm no Flutter visual overflow layout errors",
                "reason": "Ensure layout is clean and does not trigger yellow-and-black warning bars."
            },
            {
                "check": "Confirm semantic tree activation only happens when needed",
                "reason": "Avoid redundant semantic queries if standard HTML selectors suffice."
            }
        ],
        "regression_checks": [
            "Chart synchronizes correctly with option chain row clicks",
            "Historical bars load successfully on tab change"
        ]
    },
    "websocket": {
        "recommended_profiles": [],
        "automated_checks": [
            {
                "command_or_profile": 'run_verification(profile="option_chain_frontend")',
                "reason": "WebSocket changes require frontend contract and routing checks."
            },
            {
                "command_or_profile": 'run_verification(profile="python_unit")',
                "reason": "WebSocket broadcasting changes require backend unit tests."
            }
        ],
        "manual_checks": [
            {
                "check": "Verify WebSocket connection handshake and reconnect behavior",
                "reason": "Clients must automatically reconnect on network drops."
            },
            {
                "check": "Verify message payload size and serialization latency",
                "reason": "WebSocket broadcast payloads must remain optimized."
            }
        ],
        "regression_checks": [
            "Ticks are received and decoded correctly in the UI",
            "Broadcaster memory footprint remains stable under load"
        ]
    },
    "backend": {
        "recommended_profiles": ["python_unit"],
        "automated_checks": [
            {
                "command_or_profile": 'run_verification(profile="python_unit")',
                "reason": "Backend core python changes require unit testing."
            }
        ],
        "manual_checks": [
            {
                "check": "Verify backend API endpoints respond correctly",
                "reason": "New/modified APIs should be verified via Swagger UI or curl."
            },
            {
                "check": "Check backend database connection and pool health",
                "reason": "Ensure no database connection leaks or locks."
            }
        ],
        "regression_checks": [
            "API schemas match the committed openapi.json",
            "Hygiene scans do not show any broken imports or orphan routes"
        ]
    },
    "auth/security": {
        "recommended_profiles": ["python_unit"],
        "automated_checks": [
            {
                "command_or_profile": 'run_verification(profile="python_unit")',
                "reason": "Authentication changes require unit tests."
            }
        ],
        "manual_checks": [
            {
                "check": "Verify authentication flow and token expiration",
                "reason": "Ensure secure access controls work."
            },
            {
                "check": "Check for accidental secret or key leakage in codebase",
                "reason": "Secrets must never be committed."
            }
        ],
        "regression_checks": [
            "Unauthorized API requests are correctly rejected with 401/403"
        ]
    },
    "mcp/pi_lite": {
        "recommended_profiles": ["pi_lite_core"],
        "automated_checks": [
            {
                "command_or_profile": 'run_verification(profile="pi_lite_core")',
                "reason": "MCP server changes require unit tests and architecture invariant checks."
            }
        ],
        "manual_checks": [
            {
                "check": "Perform manual MCP tool call verification using manual verify script",
                "reason": "Test tool outputs directly to guarantee correct response structure."
            }
        ],
        "regression_checks": [
            "validate_mcp_registry reports complete schema alignment",
            "Telemetry logs compile without errors"
        ]
    },
    "docs-only": {
        "recommended_profiles": [],
        "automated_checks": [],
        "manual_checks": [
            {
                "check": "Lightweight docs review (no full build required)",
                "reason": "Documentation updates only require visual spelling/structure checks."
            }
        ],
        "regression_checks": [
            "Links in modified markdown files are fully clickable and valid"
        ]
    },
    "generic": {
        "recommended_profiles": [],
        "automated_checks": [],
        "manual_checks": [
            {
                "check": "Verify overall application launches without crashes",
                "reason": "Ensure workspace builds and runs after change."
            }
        ],
        "regression_checks": [
            "Check that previously working core features are regression-free"
        ]
    }
}

async def generate_verification_plan(objective: str, targets: list[str] | None, workspace: str, rpc_call=None) -> dict:
    if not objective or not objective.strip():
        raise ValueError("Objective must be supplied and cannot be empty.")

    resolved_paths = []
    resolved_symbols = []
    
    targets_list = targets or []
    for t in targets_list:
        if is_file_path(t):
            resolved_paths.append(t)
        else:
            resolved_symbols.append(t)
            if rpc_call:
                try:
                    res = await rpc_call("analyze_impact", {"symbol": t})
                    if isinstance(res, dict) and res.get("file_path"):
                        resolved_paths.append(res["file_path"])
                except Exception:
                    pass

    detected_categories = []
    has_chart = False
    has_websocket = False

    # Path Classification
    for p in resolved_paths:
        p_norm = p.replace("\\", "/").lower()
        if "mcp_server" in p_norm or "tests/test_server.py" in p_norm or "pi_lite" in p_norm:
            detected_categories.append("mcp/pi_lite")
        elif "frontend/lib/widgets/v2" in p_norm:
            detected_categories.append("frontend_v2")
        elif "frontend/lib/widgets/table" in p_norm or p_norm.endswith(".dart"):
            detected_categories.append("frontend")
        elif "auth" in p_norm or "security" in p_norm or "token" in p_norm:
            detected_categories.append("auth/security")
        elif "backend" in p_norm or p_norm.endswith(".py"):
            detected_categories.append("backend")
        elif is_docs_path(p_norm):
            detected_categories.append("docs-only")
        else:
            detected_categories.append("generic")

        # Additive tags
        if "frontend/assets/chart" in p_norm or "chart" in p_norm or "lightweight_charts" in p_norm:
            has_chart = True
        if "ws_" in p_norm or "websocket" in p_norm or "delivery" in p_norm:
            has_websocket = True

    # Symbol Classification
    for s in resolved_symbols:
        s_norm = s.lower()
        if "inspect_file" in s_norm or "analyze_impact" in s_norm or "trace_dependencies" in s_norm or "run_verification" in s_norm or "reboot_bridge" in s_norm:
            detected_categories.append("mcp/pi_lite")
        elif "v2" in s_norm:
            detected_categories.append("frontend_v2")
        elif "auth" in s_norm or "security" in s_norm or "token" in s_norm or "jwt" in s_norm:
            detected_categories.append("auth/security")
        elif "optionrow" in s_norm or "optiontable" in s_norm or "strike" in s_norm:
            detected_categories.append("frontend")
        elif "upstox" in s_norm or "feed" in s_norm or "greek" in s_norm or "compute" in s_norm:
            detected_categories.append("backend")
        
        if "chart" in s_norm or "lightweight" in s_norm:
            has_chart = True
        if "websocket" in s_norm or "ws" in s_norm or "broadcast" in s_norm:
            has_websocket = True

    # Objective Classification
    obj_norm = objective.lower()
    obj_categories = []
    if "v2" in obj_norm or "dashboard-v2" in obj_norm or "dashboard_v2" in obj_norm:
        obj_categories.append("frontend_v2")
    if "mcp" in obj_norm or "pi-lite" in obj_norm or "pi_lite" in obj_norm or "bridge" in obj_norm or "substrate" in obj_norm or "runner" in obj_norm:
        obj_categories.append("mcp/pi_lite")
    if "auth" in obj_norm or "security" in obj_norm or "login" in obj_norm or "permission" in obj_norm or "jwt" in obj_norm or "token" in obj_norm or "key" in obj_norm:
        obj_categories.append("auth/security")
    if "backend" in obj_norm or "fastapi" in obj_norm or "api" in obj_norm or "db" in obj_norm or "persistence" in obj_norm or "greeks" in obj_norm or "compute" in obj_norm:
        obj_categories.append("backend")
    if "frontend" in obj_norm or "ui" in obj_norm or "widget" in obj_norm or "screen" in obj_norm or "flutter" in obj_norm:
        obj_categories.append("frontend")
    if "docs" in obj_norm or "documentation" in obj_norm or "readme" in obj_norm or "walkthrough" in obj_norm or "markdown" in obj_norm:
        obj_categories.append("docs-only")

    if "chart" in obj_norm or "tradingview" in obj_norm or "plot" in obj_norm or "graph" in obj_norm:
        has_chart = True
    if "websocket" in obj_norm or "ws" in obj_norm or "broadcast" in obj_norm or "stream" in obj_norm:
        has_websocket = True

    # Merge objective categories if not already represented
    for c in obj_categories:
        detected_categories.append(c)

    # Apply additive tags
    if has_chart:
        detected_categories.append("chart")
    if has_websocket:
        detected_categories.append("websocket")

    # Deduplicate categories
    detected_categories = list(dict.fromkeys(detected_categories))

    # Priority 1: docs-only override
    is_docs_only_task = False
    if targets_list:
        is_docs_only_task = all(is_docs_path(t) for t in targets_list)
    else:
        is_docs_only_task = ("docs-only" in obj_categories) and (len(obj_categories) == 1)

    if is_docs_only_task:
        detected_categories = ["docs-only"]
    else:
        detected_categories = [c for c in detected_categories if c != "docs-only"]

    # Priority 2: frontend_v2 overrides frontend
    if "frontend_v2" in detected_categories and "frontend" in detected_categories:
        detected_categories.remove("frontend")

    # Fallback to generic if no categories detected
    if not detected_categories:
        detected_categories = ["generic"]

    # Deduplicate again just in case
    detected_categories = list(dict.fromkeys(detected_categories))

    # Resolve details from CATEGORIES_DB
    recommended_profiles = []
    automated_checks = []
    manual_checks = []
    regression_checks = []
    notes = []
    warnings = []

    seen_profiles = set()
    seen_autos = set()
    seen_manuals = set()
    seen_regressions = set()

    for category in detected_categories:
        info = CATEGORIES_DB.get(category, CATEGORIES_DB["generic"])
        
        for p in info["recommended_profiles"]:
            if p not in seen_profiles:
                seen_profiles.add(p)
                recommended_profiles.append(p)
                
        for check in info["automated_checks"]:
            cmd = check["command_or_profile"]
            if cmd not in seen_autos:
                seen_autos.add(cmd)
                automated_checks.append(check)
                
        for check in info["manual_checks"]:
            chk_name = check["check"]
            if chk_name not in seen_manuals:
                seen_manuals.add(chk_name)
                manual_checks.append(check)
                
        for reg in info["regression_checks"]:
            if reg not in seen_regressions:
                seen_regressions.add(reg)
                regression_checks.append(reg)

    # Generate custom notes / warnings
    if "auth/security" in detected_categories:
        warnings.append("Security/authentication changes are high-risk. Ensure credentials or JWT secrets are not checked in.")
    if "websocket" in detected_categories and "backend" in detected_categories:
        notes.append("WebSocket broadcasting requires coordination between backend event publishing and frontend payload consumption.")
    if "generic" in detected_categories:
        warnings.append("Generic fallback plan generated due to unrecognized targets/objective. Review change impact manually.")

    return {
        "objective": objective,
        "workspace": workspace,
        "targets": targets_list,
        "detected_categories": detected_categories,
        "recommended_profiles": recommended_profiles,
        "automated_checks": automated_checks,
        "manual_checks": manual_checks,
        "regression_checks": regression_checks,
        "notes": notes,
        "warnings": warnings
    }
