import * as vscode from 'vscode';
import { MCPClient } from '../client/mcpClient';

export class HealthDashboard {
    public static readonly viewType = 'piLite.healthDashboard';
    private _panel: vscode.WebviewPanel | undefined;
    private _poller: NodeJS.Timeout | undefined;

    constructor(private readonly _client: MCPClient) {}

    public show() {
        if (this._panel) {
            this._panel.reveal(vscode.ViewColumn.Beside);
            return;
        }

        this._panel = vscode.window.createWebviewPanel(
            HealthDashboard.viewType,
            'PI Lite: Runtime Health',
            vscode.ViewColumn.Beside,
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
                const [xray, services] = await Promise.all([
                    this._client.request('get_codebase_xray', {}),
                    this._client.request('map_service_dependencies', {})
                ]);

                this._panel.webview.postMessage({
                    type: 'UPDATE_HEALTH',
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
        this._poller = setInterval(refresh, 15000);
    }

    private _getHtmlForWebview(): string {
        return `
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>PI Lite Health</title>
    <style>
        :root {
            --bg: #0d1117;
            --panel: #161b22;
            --border: #30363d;
            --text: #c9d1d9;
            --muted: #8b949e;
            --green: #3fb950;
            --orange: #f0883e;
            --red: #f85149;
            --blue: #58a6ff;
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
        .section {
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 14px;
            margin-bottom: 12px;
        }
        .row {
            display: flex;
            justify-content: space-between;
            gap: 12px;
            padding: 6px 0;
            border-bottom: 1px solid var(--border);
            font-size: 13px;
        }
        .row:last-child { border-bottom: 0; }
        .muted { color: var(--muted); }
        .risk-low { color: var(--green); }
        .risk-medium { color: var(--orange); }
        .risk-high { color: var(--red); }
        .error { color: var(--red); }
    </style>
</head>
<body>
    <h1>PI Lite Runtime Health</h1>
    <div id="status" class="section">Waiting for runtime status...</div>
    <div class="section">
        <div class="row"><span class="muted">Graph nodes</span><strong id="nodes">--</strong></div>
        <div class="row"><span class="muted">Graph edges</span><strong id="edges">--</strong></div>
        <div class="row"><span class="muted">Service groups</span><strong id="services">--</strong></div>
        <div class="row"><span class="muted">Risk</span><strong id="risk">--</strong></div>
        <div class="row"><span class="muted">Confidence</span><strong id="confidence">--</strong></div>
        <div class="row"><span class="muted">Semantic Chunks</span><strong id="chunks">--</strong></div>
        <div class="row"><span class="muted">Surgical Deltas</span><strong id="surgical">--</strong></div>
        <div class="row"><span class="muted">Snapshots Pruned</span><strong id="pruned">--</strong></div>
    </div>
    <div class="section">
        <div class="muted" style="margin-bottom: 8px;">Suggested Checks</div>
        <div id="actions">--</div>
    </div>

    <script>
        window.addEventListener('message', event => {
            const message = event.data;
            if (message.type === 'UPDATE_ERROR') {
                const status = document.getElementById('status');
                status.className = 'section error';
                status.textContent = message.message;
                return;
            }
            if (message.type !== 'UPDATE_HEALTH') return;

            const xray = message.xray || {};
            const services = message.services || {};
            const data = xray.data || {};
            const meta = xray.meta || {};
            const serviceData = services.data || {};
            const risk = xray.insight?.risk || 'low';
            const confidence = xray.insight?.confidence ?? 0;

            const status = document.getElementById('status');
            status.className = 'section';
            status.textContent = xray.summary || 'Runtime reachable.';

            document.getElementById('nodes').textContent = data.node_count ?? '--';
            document.getElementById('edges').textContent = data.edge_count ?? '--';
            document.getElementById('services').textContent = Object.keys(serviceData.services || {}).length;
            const riskEl = document.getElementById('risk');
            riskEl.textContent = risk.toUpperCase();
            riskEl.className = 'risk-' + risk;
            document.getElementById('confidence').textContent = Math.round(confidence * 100) + '%';
            
            document.getElementById('chunks').textContent = meta.chunks_extracted ?? '--';
            document.getElementById('surgical').textContent = meta.surgical_invalidations ?? '--';
            document.getElementById('pruned').textContent = meta.snapshots_pruned ?? '--';

            document.getElementById('actions').textContent = (xray.actions || []).join(' | ') || 'No action required.';
        });
    </script>
</body>
</html>
        `;
    }
}
