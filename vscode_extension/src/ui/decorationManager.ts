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
        
        // 1. X-ray warnings
        if (state.decision === 'WARN' || state.decision === 'REVIEW') {
            const range = new vscode.Range(0, 0, 0, 0); // Always at top for now, or use cursor?
            const icon = state.insight?.risk === 'high' ? '⚠️' : 'ⓘ';
            const reason = state.reason || state.summary || 'Review recommended';
            decorations.push({
                range: range,
                renderOptions: {
                    after: {
                        contentText: `${icon} X-ray: ${reason.substring(0, 50)}...`
                    }
                },
                hoverMessage: `**PI Lite X-ray**\n\nRisk: ${state.insight?.risk || 'unknown'}\nSummary: ${reason}`
            });
        }

        // 2. Self-Healing Suggestions
        if (state.data?.self_healing?.path_suggestions) {
            state.data.self_healing.path_suggestions.forEach((ps: any) => {
                ps.suggestions?.forEach((s: any) => {
                    // Ideally we'd map this to a specific line, but for now we'll put it near the top
                    const range = new vscode.Range(0, 0, 0, 0);
                    decorations.push({
                        range: range,
                        renderOptions: {
                            after: {
                                contentText: `💡 Fix: ${(s.fix || '').substring(0, 30)}... (${Math.round(state.confidence * 100 || 0)}%)`
                            }
                        },
                        hoverMessage: `**Suggested Fix**\n\n${s.fix}\n\nReasoning: ${s.reason}`
                    });
                });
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
