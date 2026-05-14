import * as vscode from 'vscode';
import { MCPClient } from '../client/mcpClient';

/**
 * XrayLensProvider displays advisory X-ray signals above code.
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
    if (!this.lastState) {
      return [];
    }

    const risk = String(this.lastState.insight?.risk || this.lastState.risk || '').toLowerCase();
    const severity = String(this.lastState.severity || this.lastState.insight?.severity || '').toLowerCase();
    const hasSignals = Array.isArray(this.lastState.signals) && this.lastState.signals.length > 0;

    if (!hasSignals && (risk === '' || risk === 'low') && (severity === '' || severity === 'low')) {
      return [];
    }

    const range = new vscode.Range(0, 0, 0, 0);
    const confidenceValue = this.lastState.insight?.confidence ?? this.lastState.confidence;
    const confidence = confidenceValue !== undefined ? ` [${Math.round(confidenceValue * 100)}% Conf]` : '';
    const label = risk || severity || 'signal';
    const title = `PI Lite X-ray signal: ${label.toUpperCase()} - ${this.lastState.reason || this.lastState.summary || 'Structural review suggested'}${confidence}`;

    return [
      new vscode.CodeLens(range, {
        title,
        command: 'piLite.explainSignal',
        arguments: [this.lastState]
      })
    ];
  }

  dispose() {
    this._onDidChangeCodeLenses.dispose();
  }
}
