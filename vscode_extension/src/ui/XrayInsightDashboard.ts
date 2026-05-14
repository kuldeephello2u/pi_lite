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
            if (this._poller) clearInterval(this._poller);
            this._poller = undefined;
            this._panel = undefined;
        });

        this._startPolling();
    }

    private _startPolling() {
        const refresh = async () => {
            if (!this._panel) return;
            try {
                const [xray, services] = await Promise.all([
                    this._client.request('get_codebase_xray', {}),
                    this._client.request('map_service_dependencies', {})
                ]);

                this._panel.webview.postMessage({
                    type: 'UPDATE_XRAY',
                    xray,
                    services
                });
            } catch (e) {
                this._panel?.webview.postMessage({
                    type: 'UPDATE_ERROR',
                    message: String(e)
                });
            }
        };

        void refresh();
        this._poller = setInterval(refresh, 5000);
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
            grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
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
        .service {
            display: flex;
            justify-content: space-between;
            gap: 12px;
            padding: 8px 0;
            border-bottom: 1px solid var(--border);
            font-size: 13px;
        }
        .deps {
            color: var(--muted);
            text-align: right;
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
            <div class="label">Service Groups</div>
            <div id="services-count" class="value">--</div>
        </div>
        <div class="card">
            <div class="label">Risk</div>
            <div id="risk" class="value">--</div>
        </div>
    </div>
    <div class="card" style="margin-top: 12px;">
        <div class="label">Service Dependencies</div>
        <div id="service-list"></div>
    </div>

    <script>
        window.addEventListener('message', event => {
            const message = event.data;
            if (message.type === 'UPDATE_ERROR') {
                const summary = document.getElementById('summary');
                summary.className = 'summary error';
                summary.textContent = message.message;
                return;
            }
            if (message.type !== 'UPDATE_XRAY') return;

            const xray = message.xray || {};
            const services = message.services || {};
            const graphData = xray.data || {};
            const serviceData = services.data || {};
            const risk = xray.insight?.risk || 'low';

            document.getElementById('summary').className = 'summary';
            document.getElementById('summary').textContent = xray.summary || 'No summary available.';
            document.getElementById('nodes').textContent = graphData.node_count ?? '--';
            document.getElementById('edges').textContent = graphData.edge_count ?? '--';
            document.getElementById('services-count').textContent = Object.keys(serviceData.services || {}).length;
            const riskEl = document.getElementById('risk');
            riskEl.textContent = risk.toUpperCase();
            riskEl.className = 'value risk-' + risk;

            const graph = serviceData.graph || {};
            const list = document.getElementById('service-list');
            const names = Object.keys(graph).sort();
            if (!names.length) {
                list.innerHTML = '<div class="service"><span>No service edges detected yet.</span><span class="deps">Indexing may still be in progress.</span></div>';
                return;
            }
            list.innerHTML = names.map(name => {
                const deps = graph[name] || [];
                return '<div class="service"><span>' + name + '</span><span class="deps">' + (deps.length ? deps.join(', ') : 'no outgoing deps') + '</span></div>';
            }).join('');
        });
    </script>
</body>
</html>
        `;
    }
}
