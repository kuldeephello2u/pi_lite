import * as vscode from 'vscode';

export class SelfHealingCodeActionProvider implements vscode.CodeActionProvider {
    public static readonly providedCodeActionKinds = [
        vscode.CodeActionKind.QuickFix
    ];

    public provideCodeActions(document: vscode.TextDocument, range: vscode.Range, context: vscode.CodeActionContext): vscode.CodeAction[] {
        return context.diagnostics
            .filter(diagnostic => diagnostic.code === 'self_healing_fix')
            .map(diagnostic => this.createFixAction(diagnostic));
    }

    private createFixAction(diagnostic: vscode.Diagnostic): vscode.CodeAction {
        const fix = new vscode.CodeAction(`Apply Pi Lite Suggestion: ${diagnostic.message.split(': ')[1]}`, vscode.CodeActionKind.QuickFix);
        fix.diagnostics = [diagnostic];
        fix.isPreferred = true;
        
        // Command to apply the fix or explain it
        fix.command = {
            command: 'piLite.applyHistoricalFix',
            title: 'Apply Fix',
            arguments: [(diagnostic as any).data]
        };
        
        return fix;
    }
}
