import * as vscode from 'vscode';

export function mapSeverity(sev: string): vscode.DiagnosticSeverity {
  switch (sev) {
    case 'Critical': return vscode.DiagnosticSeverity.Error;
    case 'High': return vscode.DiagnosticSeverity.Error;
    case 'Medium': return vscode.DiagnosticSeverity.Warning;
    case 'Low': return vscode.DiagnosticSeverity.Information;
    default: return vscode.DiagnosticSeverity.Hint;
  }
}
