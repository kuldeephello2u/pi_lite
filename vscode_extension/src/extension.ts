import * as vscode from 'vscode';
import { MCPClient } from './client/mcpClient';
import { DiagnosticManager } from './diagnostics/diagnosticManager';
import { XraySignalController } from './controllers/xraySignalController';
import { SignalEventArbiter, EventPriority } from './controllers/signalEventArbiter';
import { XrayInsightDashboard } from './ui/XrayInsightDashboard';
import { HealthDashboard } from './ui/HealthDashboard';

import { XrayLensProvider } from './providers/xrayLensProvider';
import { DecorationManager } from './ui/decorationManager';

const DEBUG = false;
let shuttingDown = false;
const disposables: vscode.Disposable[] = [];
let shutdownRuntime: (() => Promise<void>) | null = null;

export async function activate(context: vscode.ExtensionContext) {
  if (DEBUG) console.log('PI Lite X-ray Signal Provider active.');

  const client = new MCPClient();
  const diagnostics = new DiagnosticManager();
  const lensProvider = new XrayLensProvider(client);
  const decorations = new DecorationManager();
  const controller = new XraySignalController(client, diagnostics, lensProvider, decorations);
  const dashboard = new XrayInsightDashboard(client);
  const healthDashboard = new HealthDashboard(client);
  const runtimeDisposable = vscode.Disposable.from(
    controller,
    client,
    lensProvider,
    decorations,
    diagnostics
  );
  shutdownRuntime = async () => {
    shuttingDown = true;
    await client.shutdownServer("ide_deactivate");
    runtimeDisposable.dispose();
  };
  disposables.push(runtimeDisposable);
  context.subscriptions.push(runtimeDisposable);

  context.subscriptions.push(
    vscode.languages.registerCodeLensProvider({ scheme: 'file' }, lensProvider)
  );

  context.subscriptions.push(
    vscode.workspace.onDidChangeTextDocument(event => {
      if (shuttingDown) return;
      controller.onEdit(event.document, EventPriority.TYPING);
    })
  );

  context.subscriptions.push(
    vscode.workspace.onDidOpenTextDocument(doc => {
      if (shuttingDown) return;
      controller.onEdit(doc, EventPriority.IMMEDIATE);
    })
  );

  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument(doc => {
      if (shuttingDown) return;
      controller.onEdit(doc, EventPriority.IMMEDIATE, true); // Force emit on save
    })
  );
  
  // Worldview Isolation: Sync branch on focus shift
  const syncBranch = async (editor?: vscode.TextEditor) => {
    if (!editor || shuttingDown) return;
    try {
        const gitExtension = vscode.extensions.getExtension<any>('vscode.git')?.exports;
        if (gitExtension) {
            const api = gitExtension.getAPI(1);
            const repo = api.repositories.find((r: any) => 
                editor.document.uri.fsPath.startsWith(r.rootUri.fsPath)
            );
            const branch = repo?.state.HEAD?.name;
            if (branch) {
                if (DEBUG) console.log(`[PI_LITE] Shifting worldview to branch: ${branch}`);
                await client.setBranch(branch);
            }
        }
    } catch (err) {
        if (DEBUG) console.error(`[PI_LITE] Branch sync failed: ${err}`);
    }
  };

  context.subscriptions.push(
    vscode.window.onDidChangeActiveTextEditor(editor => {
        syncBranch(editor);
    })
  );

  // Initial sync
  syncBranch(vscode.window.activeTextEditor);

  // Commands
  context.subscriptions.push(
    vscode.commands.registerCommand('piLite.openXrayDashboard', () => {
      dashboard.show();
    }),
    vscode.commands.registerCommand('piLite.openHealth', () => {
      healthDashboard.show();
    }),
    vscode.commands.registerCommand('piLite.explainXraySignal', (state) => {
        const risk = state?.insight?.risk || 'unknown';
        const confidence = state?.insight?.confidence !== undefined ? `${Math.round(state.insight.confidence * 100)}%` : 'unknown';
        const advisory = Array.isArray(state?.actions) && state.actions.length ? `\nAdvisory: ${state.actions.join(' | ')}` : '';
        vscode.window.showInformationMessage(`[PI Lite X-ray Signal] ${state?.reason || state?.summary || 'No summary available.'}\nRisk: ${risk}\nConfidence: ${confidence}${advisory}`);
    }),
    vscode.commands.registerCommand('piLite.requestPeerReview', (state) => {
        vscode.window.showInputBox({ prompt: 'What should be reviewed?' }).then(val => {
            if (val) vscode.window.showInformationMessage(`Review note recorded for ${state.reason}`);
        });
    }),
  );

  // Signal monitoring complete

}

export async function deactivate() {
    shuttingDown = true;
    if (shutdownRuntime) {
        await shutdownRuntime();
        shutdownRuntime = null;
    }
    for (const d of disposables) d.dispose();
    if (DEBUG) console.log("[PI Lite] Extension deactivating. Silencing all future state flushes.");
}
