import * as vscode from 'vscode';

export class DecorationManager {
    private decorationType = vscode.window.createTextEditorDecorationType({
        after: {
            color: '#ffcc00',
            margin: '0 0 0 1em',
            fontWeight: 'bold',
        }
    });

    private activeDecorations = new Map<string, vscode.DecorationOptions[]>();

    public clear(editor: vscode.TextEditor) {
        editor.setDecorations(this.decorationType, []);
        this.activeDecorations.delete(editor.document.uri.fsPath);
    }

    public render(editor: vscode.TextEditor, state: any) {
        const decorations: vscode.DecorationOptions[] = [];
        
        // 1. X-ray risk signals
        if (state.insight?.risk !== 'low') {
            const range = new vscode.Range(0, 0, 0, 0); 
            const icon = state.insight?.risk === 'high' ? '⚠️' : 'ⓘ';
            const reason = state.reason || state.summary || 'Structural insight available';
            decorations.push({
                range: range,
                renderOptions: {
                    after: {
                        contentText: `${icon} X-ray Signal: ${reason.substring(0, 50)}...`
                    }
                },
                hoverMessage: `**PI Lite X-ray Signal**\n\nRisk: ${state.insight?.risk || 'unknown'}\nSummary: ${reason}`
            });
        }

        editor.setDecorations(this.decorationType, decorations);
        this.activeDecorations.set(editor.document.uri.fsPath, decorations);
    }

    dispose() {
        this.activeDecorations.clear();
        this.decorationType.dispose();
    }
}
