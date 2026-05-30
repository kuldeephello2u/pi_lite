import * as vscode from 'vscode';
import { MCPClient } from '../client/mcpClient';

export class XrayInsightDashboard {
    public static readonly viewType = 'piLite.xrayDashboard';
    private _panel: vscode.WebviewPanel | undefined;
    private _poller: NodeJS.Timeout | undefined;

    constructor(private readonly _client: MCPClient) {}

    public show() {
        if (this._panel) {
            this._panel.reveal(vscode.ViewColumn.Two);
            return;
        }

        this._panel = vscode.window.createWebviewPanel(
            XrayInsightDashboard.viewType,
            'PI Lite: X-ray Dashboard',
            vscode.ViewColumn.Two,
            {
                enableScripts: true,
                retainContextWhenHidden: true
            }
        );

        this._panel.webview.html = this._getHtmlForWebview();
        
        this._panel.onDidDispose(() => {
            this._stopPolling();
            this._panel = undefined;
        });

        this._panel.onDidChangeViewState(e => {
            if (e.webviewPanel.visible) {
                this._startPolling();
            } else {
                this._stopPolling();
            }
        });

        this._startPolling();
    }

    private _stopPolling() {
        if (this._poller) {
            clearInterval(this._poller);
            this._poller = undefined;
        }
    }

    private _startPolling() {
        this._stopPolling();

        const refresh = async () => {
            if (!this._panel) return;
            try {
                const [status, architecture, topology] = await Promise.all([
                    this._client.request('status', {}),
                    this._client.request('check_architecture', {}),
                    this._client.request('scan_topology', {})
                ]);

                this._panel.webview.postMessage({
                    type: 'UPDATE_XRAY',
                    status,
                    architecture,
                    topology
                });
            } catch (e) {
                this._panel?.webview.postMessage({
                    type: 'UPDATE_ERROR',
                    message: String(e)
                });
            }
        };

        void refresh();
        this._poller = setInterval(refresh, 30000);
    }

    private _getHtmlForWebview(): string {
        return `
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>PI Lite X-ray</title>
    <style>
        :root {
            --bg: #0d1117;
            --panel: #161b22;
            --border: #30363d;
            --text: #c9d1d9;
            --muted: #8b949e;
            --blue: #58a6ff;
            --green: #3fb950;
            --orange: #f0883e;
            --red: #f85149;
        }
        body {
            margin: 0;
            padding: 20px;
            background: var(--bg);
            color: var(--text);
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        }
        h1 {
            font-size: 20px;
            margin: 0 0 16px;
            letter-spacing: 0;
        }
        .grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 12px;
        }
        .card {
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 14px;
        }
        .label {
            color: var(--muted);
            font-size: 12px;
            margin-bottom: 6px;
        }
        .value {
            font-size: 24px;
            font-weight: 700;
        }
        .summary {
            margin: 16px 0;
            padding: 12px 14px;
            border-left: 3px solid var(--blue);
            background: var(--panel);
            color: var(--text);
        }
        .risk-low { color: var(--green); }
        .risk-medium { color: var(--orange); }
        .risk-high { color: var(--red); }
        .risk-unknown { color: var(--muted); }
        .service {
            display: grid;
            grid-template-columns: 1fr auto;
            gap: 12px;
            padding: 10px 0;
            border-bottom: 1px solid var(--border);
            font-size: 13px;
        }
        .service-name {
            font-weight: 700;
        }
        .deps {
            color: var(--muted);
            text-align: right;
            font-variant-numeric: tabular-nums;
        }
        .pill-row {
            display: flex;
            flex-wrap: wrap;
            gap: 6px;
            margin-top: 6px;
        }
        .pill {
            border: 1px solid var(--border);
            border-radius: 999px;
            color: var(--muted);
            padding: 2px 8px;
            font-size: 11px;
        }
        .signals {
            margin-top: 12px;
        }
        .signal {
            display: flex;
            justify-content: space-between;
            gap: 12px;
            border-top: 1px solid var(--border);
            padding: 8px 0;
            font-size: 13px;
        }
        .signal-kind {
            color: var(--blue);
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        }
        .error {
            color: var(--red);
            border-color: var(--red);
        }
    </style>
</head>
<body>
    <h1>PI Lite X-ray</h1>
    <div id="summary" class="summary">Waiting for codebase insight...</div>
    <div class="grid">
        <div class="card">
            <div class="label">Graph Nodes</div>
            <div id="nodes" class="value">--</div>
        </div>
        <div class="card">
            <div class="label">Graph Edges</div>
            <div id="edges" class="value">--</div>
        </div>
        <div class="card">
            <div class="label">Services</div>
            <div id="services-count" class="value">--</div>
        </div>
        <div class="card">
            <div class="label">Routes</div>
            <div id="routes-count" class="value">--</div>
        </div>
        <div class="card">
            <div class="label">Topics</div>
            <div id="topics-count" class="value">--</div>
        </div>
        <div class="card">
            <div class="label">Risk</div>
            <div id="risk" class="value">--</div>
        </div>
    </div>
    <div class="card" style="margin-top: 12px;">
        <div class="label">Service Topology</div>
        <div id="service-list"></div>
    </div>
    <div class="card signals">
        <div class="label">Architecture Signals</div>
        <div id="signals-list"></div>
    </div>

    <script>
        function unwrap(value) {
            return value && value.data !== undefined ? value.data : value || {};
        }

        function count(value) {
            if (Array.isArray(value)) return value.length;
            if (value && typeof value === 'object') return Object.keys(value).length;
            if (typeof value === 'number') return value;
            return 0;
        }

        function pickNumber(obj, keys) {
            for (const key of keys) {
                if (typeof obj[key] === 'number') return obj[key];
            }
            return undefined;
        }

        function escapeHtml(value) {
            return String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
        }

        function countFor(items, service, extraFields) {
            return items.filter(item => {
                const fields = [item.service, item.file, ...(extraFields || []).map(key => item[key])];
                return fields.some(field => String(field || '').toLowerCase().includes(service.toLowerCase()));
            }).length;
        }

        window.addEventListener('message', event => {
            const message = event.data;
            if (message.type === 'UPDATE_ERROR') {
                const summary = document.getElementById('summary');
                summary.className = 'summary error';
                summary.textContent = message.message;
                return;
            }
            if (message.type !== 'UPDATE_XRAY') return;

            const statusEnvelope = message.status || {};
            const architectureEnvelope = message.architecture || {};
            const topologyEnvelope = message.topology || {};

            const status = unwrap(statusEnvelope);
            const architecture = unwrap(architectureEnvelope);
            const topology = unwrap(topologyEnvelope);

            const graph = architecture.graph || status.graph || {};
            const nodes = pickNumber(graph, ['nodes', 'node_count', 'graph_nodes']) ?? pickNumber(status, ['graph_nodes', 'node_count']) ?? '--';
            const edges = pickNumber(graph, ['edges', 'edge_count', 'graph_edges']) ?? pickNumber(status, ['graph_edges', 'edge_count']) ?? '--';
            const services = topology.services || architecture.topology?.services || [];
            const routes = topology.http_routes || [];
            const rpcs = topology.proto_rpcs || [];
            const topics = topology.topics || [];
            const deployments = topology.deployments || [];
            const signals = architecture.signals || [];
            const risk = architectureEnvelope.insight?.risk || statusEnvelope.insight?.risk || 'unknown';
            const summaryText = architectureEnvelope.summary || statusEnvelope.summary || 'X-ray runtime connected.';

            document.getElementById('summary').className = 'summary';
            document.getElementById('summary').textContent = summaryText;
            document.getElementById('nodes').textContent = nodes;
            document.getElementById('edges').textContent = edges;
            document.getElementById('services-count').textContent = count(services);
            document.getElementById('routes-count').textContent = count(routes) + count(rpcs);
            document.getElementById('topics-count').textContent = count(topics);
            const riskEl = document.getElementById('risk');
            riskEl.textContent = String(risk).toUpperCase();
            riskEl.className = 'value risk-' + risk;

            const list = document.getElementById('service-list');
            const names = Array.isArray(services) ? services.slice().sort() : Object.keys(services).sort();
            if (!names.length) {
                list.innerHTML = '<div class="service"><span>No service topology detected yet.</span><span class="deps">Indexing may still be in progress.</span></div>';
            } else {
                list.innerHTML = names.map(name => {
                    const routeCount = countFor(routes, name, ['path']);
                    const rpcCount = countFor(rpcs, name, ['rpc']);
                    const topicCount = countFor(topics, name, ['topic']);
                    const deployCount = countFor(deployments, name, ['name']);
                    const total = routeCount + rpcCount + topicCount + deployCount;
                    return '<div class="service"><div><div class="service-name">' + escapeHtml(name) + '</div><div class="pill-row">'
                        + '<span class="pill">HTTP ' + routeCount + '</span>'
                        + '<span class="pill">RPC ' + rpcCount + '</span>'
                        + '<span class="pill">Topics ' + topicCount + '</span>'
                        + '<span class="pill">Deploy ' + deployCount + '</span>'
                        + '</div></div><span class="deps">' + total + ' objects</span></div>';
                }).join('');
            }

            const signalsList = document.getElementById('signals-list');
            if (!signals.length) {
                signalsList.innerHTML = '<div class="service"><span>No architecture signals detected.</span><span class="deps">Stable</span></div>';
            } else {
                signalsList.innerHTML = signals.map(signal => {
                    return '<div class="signal"><span><span class="signal-kind">' + escapeHtml(signal.kind || 'signal') + '</span> — ' + escapeHtml(signal.message || '') + '</span><span class="risk-' + escapeHtml(signal.severity || 'unknown') + '">' + escapeHtml(signal.severity || 'unknown') + '</span></div>';
                }).join('');
            }
        });
    </script>
</body>
</html>
        `;
    }
}
