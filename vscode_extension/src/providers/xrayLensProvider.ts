import * as vscode from 'vscode';
import { MCPClient } from '../client/mcpClient';

/**
 * XrayLensProvider injects actionable X-ray xray directly above code.
 */
export class XrayLensProvider implements vscode.CodeLensProvider {
  private _onDidChangeCodeLenses: vscode.EventEmitter<void> = new vscode.EventEmitter<void>();
  public readonly onDidChangeCodeLenses: vscode.Event<void> = this._onDidChangeCodeLenses.event;

  private lastState: any = null;

  constructor(private client: MCPClient) {}

  public setState(state: any) {
    this.lastState = state;
    this._onDidChangeCodeLenses.fire();
  }

  provideCodeLenses(_document: vscode.TextDocument): vscode.CodeLens[] {
    if (!this.lastState || this.lastState.decision === 'ALLOW') {
      return [];
    }

    const lenses: vscode.CodeLens[] = [];
    const range = new vscode.Range(0, 0, 0, 0);
    const confidence = this.lastState.confidence ? ` [${Math.round(this.lastState.confidence * 100)}% Conf]` : '';
    const risk = this.lastState.insight?.risk || 'unknown';
    const title = `PI Lite X-ray: ${risk.toUpperCase()} - ${this.lastState.reason || 'Architectural review recommended'}${confidence}`;
    
    lenses.push(new vscode.CodeLens(range, {
      title,
      command: 'piLite.explainDecision',
      arguments: [this.lastState]
    }));

    lenses.push(new vscode.CodeLens(range, {
      title: `Explain Why${confidence}`,
      command: 'piLite.explainDecision',
      arguments: [this.lastState]
    }));

    if (this.lastState.decision === 'REVIEW') {
      lenses.push(new vscode.CodeLens(range, {
        title: 'Request Review',
        command: 'piLite.requestPeerReview',
        arguments: [this.lastState]
      }));
    }

    return lenses;
  }

  dispose() {
    this._onDidChangeCodeLenses.dispose();
  }
}
