import * as vscode from 'vscode';
import { mapSeverity } from './severityMap';

const MAX_DIAGNOSTICS = 200;

export class DiagnosticManager {
  private collection = vscode.languages.createDiagnosticCollection('pi-lite');
  private buffer = new Map<string, vscode.Diagnostic[]>();
  private flushTimeouts = new Map<string, NodeJS.Timeout>();

  add(uri: vscode.Uri, event: any) {
    const key = uri.toString();
    const list = this.buffer.get(key) || [];

    const diag = new vscode.Diagnostic(
      new vscode.Range(
        Math.max(0, (event.line || 1) - 1), 
        0, 
        Math.max(0, (event.line || 1) - 1), 
        100
      ),
      event.message,
      mapSeverity(event.severity)
    );
    
    diag.source = 'PI Lite';
    diag.code = event.type;
    (diag as any).data = event.data; // Store rich data for QuickFix

    list.push(diag);
    this.buffer.set(key, list);
  }

  flush(uri: vscode.Uri) {
    const key = uri.toString();
    
    // Debounce flush
    if (this.flushTimeouts.has(key)) {
      clearTimeout(this.flushTimeouts.get(key));
    }
    
    this.flushTimeouts.set(key, setTimeout(() => {
      const diagnostics = this.buffer.get(key) || [];
      const trimmed = diagnostics.slice(-MAX_DIAGNOSTICS);

      this.collection.set(uri, trimmed);
      this.buffer.delete(key);
      this.flushTimeouts.delete(key);
    }, 150));
  }

  clear(uri: vscode.Uri) {
    const key = uri.toString();
    if (this.flushTimeouts.has(key)) {
      clearTimeout(this.flushTimeouts.get(key));
      this.flushTimeouts.delete(key);
    }
    this.collection.delete(uri);
    this.buffer.delete(key);
  }

  dispose() {
    for (const timeout of this.flushTimeouts.values()) {
      clearTimeout(timeout);
    }
    this.flushTimeouts.clear();
    this.collection.dispose();
  }
}
