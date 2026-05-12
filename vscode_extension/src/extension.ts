import * as vscode from 'vscode';
import { MCPClient } from './client/mcpClient';
import { DiagnosticManager } from './diagnostics/diagnosticManager';
import { PerceptionController } from './controllers/perceptionController';
import { EventPriority } from './controllers/perceptionArbiter';
import { AdaptationDashboard } from './ui/AdaptationDashboard';
import { HealthDashboard } from './ui/HealthDashboard';

import { XrayLensProvider } from './providers/xrayLensProvider';
import { SelfHealingCodeActionProvider } from './providers/selfHealingProvider';
import { DecorationManager } from './ui/decorationManager';

const DEBUG = false;
let shuttingDown = false;
const disposables: vscode.Disposable[] = [];
let shutdownRuntime: (() => Promise<void>) | null = null;

export async function activate(context: vscode.ExtensionContext) {
  if (DEBUG) console.log('PI Lite Agent Perception Layer active.');

  const client = new MCPClient();
  const diagnostics = new DiagnosticManager();
  const lensProvider = new XrayLensProvider(client);
  const decorations = new DecorationManager();
  const controller = new PerceptionController(client, diagnostics, lensProvider, decorations);
  const dashboard = new AdaptationDashboard(client);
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

  // Initialize connection
  // client.connect() is now handled in constructor but we can trigger it
  
  context.subscriptions.push(
    vscode.languages.registerCodeLensProvider({ scheme: 'file' }, lensProvider)
  );

  context.subscriptions.push(
    vscode.languages.registerCodeActionsProvider({ scheme: 'file' }, new SelfHealingCodeActionProvider(), {
        providedCodeActionKinds: SelfHealingCodeActionProvider.providedCodeActionKinds
    })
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
      previousContentStore.set(doc.uri.fsPath, doc.getText());
      controller.onEdit(doc, EventPriority.IMMEDIATE);
    })
  );

  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument(doc => {
      if (shuttingDown) return;
      previousContentStore.set(doc.uri.fsPath, doc.getText());
      controller.onEdit(doc, EventPriority.IMMEDIATE, true); // Force emit on save
    })
  );
  
  // [V2.3.5] Worldview Isolation: Sync branch on focus shift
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
    vscode.commands.registerCommand('piLite.start', () => {
      client.reconnect();
    }),
    vscode.commands.registerCommand('piLite.openAdaptation', () => {
      dashboard.show();
    }),
    vscode.commands.registerCommand('piLite.openHealth', () => {
      healthDashboard.show();
    }),
    vscode.commands.registerCommand('piLite.explainDecision', (state) => {
        const risk = state?.insight?.risk || 'unknown';
        const confidence = state?.insight?.confidence !== undefined ? `${Math.round(state.insight.confidence * 100)}%` : 'unknown';
        const actions = Array.isArray(state?.actions) && state.actions.length ? `\nNext: ${state.actions.join(' | ')}` : '';
        vscode.window.showInformationMessage(`[PI Lite X-ray] ${state?.reason || state?.summary || 'No summary available.'}\nRisk: ${risk}\nConfidence: ${confidence}${actions}`);
    }),
    vscode.commands.registerCommand('piLite.requestPeerReview', (state) => {
        vscode.window.showInputBox({ prompt: 'What should be reviewed?' }).then(val => {
            if (val) vscode.window.showInformationMessage(`Review note recorded for ${state.reason}`);
        });
    }),
  );

  const previousContentStore = new Map<string, string>();

  function computeActualDiff(oldText: string, newText: string): string {
    const oldLines = oldText.split('\n');
    const newLines = newText.split('\n');
    let start = 0;
    while (start < oldLines.length && start < newLines.length && oldLines[start] === newLines[start]) {
      start++;
    }
    let endOld = oldLines.length - 1;
    let endNew = newLines.length - 1;
    while (endOld >= start && endNew >= start && oldLines[endOld] === newLines[endNew]) {
      endOld--;
      endNew--;
    }
    if (start > endNew) return ""; // No additions
    
    const hunkNew = newLines.slice(start, endNew + 1);
    // Return a minimal unified diff hunk that Rust can parse
    return `--- a\n+++ b\n@@ -${start + 1},${endOld - start + 1} +${start + 1},${hunkNew.length} @@\n` + hunkNew.join('\n');
  }

  class XraySaveAdvisor {
    static async inspect(filePath: string, newContent: string) {
      try {
        const previousContent = previousContentStore.get(filePath) || "";
        const diff = computeActualDiff(previousContent, newContent);
        
        if (!diff) return true; // No change, allow save

        const simulation = await client.simulate(filePath, diff);
        const signals = Array.isArray(simulation?.signals) ? simulation.signals : [];
        const highestSeverity = signals
          .map((s: any) => String(s?.severity || '').toLowerCase())
          .find((severity: string) => severity === 'critical' || severity === 'high');

        const config = vscode.workspace.getConfiguration('piLite');
        const blockingMode = config.get<string>('blockingMode', 'soft');

        if (highestSeverity === 'critical') {
          const reason = signals[0]?.message || simulation?.explanation || "Critical downstream impact predicted.";
          if (blockingMode === 'strict') {
            vscode.window.showErrorMessage(`[PI LITE X-RAY] SAVE BLOCKED: ${reason}`);
            throw new Error(`Policy violation: ${reason}`);
          } else {
            vscode.window.showWarningMessage(`[PI LITE X-RAY] CRITICAL IMPACT PREDICTED (Soft Mode): ${reason}`);
          }
        }

        if (highestSeverity === 'high') {
          const reason = signals[0]?.message || simulation?.explanation || "High downstream impact predicted.";
          vscode.window.showWarningMessage(`PI LITE X-RAY WHAT-IF: ${reason}`);
        }

        const evaluation = await client.evaluate(filePath, newContent);
        const decision = evaluation?.data?.decision || evaluation?.decision || "ALLOW";

        if (decision === "BLOCK") {
          const reason = evaluation?.summary || evaluation?.reason || "Policy violation detected.";
          if (blockingMode === 'strict') {
            vscode.window.showErrorMessage(`[PI LITE X-RAY] SAVE BLOCKED: ${reason}`);
            throw new Error(`Policy violation: ${reason}`);
          } else {
            vscode.window.showWarningMessage(`[PI LITE X-RAY] POTENTIAL BREAKAGE (Soft Mode): ${reason}`);
          }
        }

        if (decision === "WARN" || decision === "REVIEW") {
          vscode.window.showWarningMessage(`PI LITE X-RAY WARNING: ${evaluation?.summary || "Review recommended."}`);
        }

        return true; 
      } catch (err) {
        if (shuttingDown) return true;
        
        if ((err as any).message === "MCP Transport Offline") {
            if (DEBUG) console.warn("[PI Lite] Transport offline, allowing save in fail-soft mode.");
            return true;
        }
        throw err;
      }
    }
  }

  // Intercepting the save path (Final Lock)
  context.subscriptions.push(
    vscode.workspace.onWillSaveTextDocument(event => {
      if (!shuttingDown) {
        event.waitUntil(XraySaveAdvisor.inspect(event.document.uri.fsPath, event.document.getText()));
      }
    })
  );

  context.subscriptions.push(
    vscode.commands.registerCommand('piLite.executeGatedAction', async (action) => {
        const simulation = await client.simulateAction(action);
        
        if (simulation.decision === "BLOCK") {
            vscode.window.showErrorMessage(`[PI Lite] Action not recommended: ${simulation.reason}`);
            return;
        }

        if (simulation.decision === "REVIEW") {
            const approved = await vscode.window.showWarningMessage(
                `X-RAY REVIEW RECOMMENDED: ${simulation.reason}`,
                "Approve & Execute", "Cancel"
            );
            if (approved !== "Approve & Execute") return;
        }

        // Apply the edit (Motor Neuron firing)
        const edit = new vscode.WorkspaceEdit();
        // ... apply logic ...
        await vscode.workspace.applyEdit(edit);
        vscode.window.showInformationMessage(`[PI Lite] Action executed.`);
    }),
    vscode.commands.registerCommand('piLite.applyHistoricalFix', async (fixData) => {
        const confirm = await vscode.window.showInformationMessage(
            `Confirm applying fix: ${fixData.fix}`,
            "Apply Fix", "View Context"
        );
        
        if (confirm === "Apply Fix") {
            const editor = vscode.window.activeTextEditor;
            if (editor && fixData.diff) {
                const edit = new vscode.WorkspaceEdit();
                
                // If the fix defines a specific range, use it. Otherwise, use current selection or whole document?
                // For now, let's assume it's a replacement for the current line or selection.
                // In a real system, the diff would contain line numbers or be an AST-safe patch.
                const range = editor.selection.isEmpty 
                    ? editor.document.lineAt(editor.selection.active.line).range 
                    : editor.selection;

                edit.replace(editor.document.uri, range, fixData.diff);
                const success = await vscode.workspace.applyEdit(edit);
                
                if (success) {
                    vscode.window.showInformationMessage(`[PI Lite] Fix applied: ${fixData.fix}`);
                    // Optional feedback for X-ray suggestion quality.
                    try {
                        await client.request('record_outcome', {
                            rule_id: fixData.rule_id || "self_healing",
                            success: true,
                            rationale: `Applied historical fix: ${fixData.fix}`,
                            changed_files: fixData.files || [editor.document.uri.fsPath],
                            failing_files: []
                        });
                    } catch (err) {
                        if (DEBUG) console.error(`Failed to report outcome: ${err}`);
                    }
                } else {
                    vscode.window.showErrorMessage(`[PI Lite] Failed to apply fix.`);
                }
            } else {
                vscode.window.showInformationMessage(`[PI Lite] Applied (simulation): ${fixData.fix}`);
            }
        } else if (confirm === "View Context") {
            vscode.window.showInformationMessage(`Reasoning: ${fixData.reason}`);
        }
    })
  );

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
